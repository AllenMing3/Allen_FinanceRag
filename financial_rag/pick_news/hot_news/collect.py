"""热门四条采集：直连快讯主池 + LLM 联网搜索补充 + mock 池。

- 主池（collect_live）：新浪 7x24 / 新浪财经滚动（两者波次并发分页翻到今日 0 点，保证上午/中午/凌晨覆盖）/ 金十 / 财联社 / 华尔街见闻 / 东财搜索时间序 / AI 垂媒 RSS；
- 补充（collect_web，可选能力）：模型客户端提供 web_search 时生效（DeepSeek 无此能力直接返回 []），
  4 条 site: 限定权威财经站 query → 黑名单 / UGC / 聚合页 / 首页 / 畸形链接 / 重复链接过滤 → 抓原文页 meta；
- collect_all(llm)：两路并发采集合并（总等待上限 _COLLECT_TOTAL_TIMEOUT 秒），mock 模式走 mock 池。

URL / 域名 / 聚合页 / 时间等结构性过滤保留在确定性层（不是语义判断）；
「盘面表现类」等语义过滤由 LLM 分类 schema 字段 is_market_action 负责（见 schema.py）。
"""
from __future__ import annotations

import html
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from typing import Dict, List, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from .text import collapse_ws, norm, parse_time

logger = logging.getLogger(__name__)

_WEB_SEARCH_MAX_ITEMS = 16  # 联网搜索候选上限（够覆盖 4 槽 + 灰区，控制分类 / 抓页成本）
_WEB_SEARCH_TOTAL_TIMEOUT = 10.0  # 4 条 query 并发搜索总等待上限（秒）
_PAGE_FETCH_TIMEOUT = 4.0         # 单原文页 meta 抓取超时（秒），失败不影响候选
_WEB_PAGE_MAX_WORKERS = 8
_LIVE_TOTAL_TIMEOUT = 10.0        # 主池多源并发采样总等待上限（秒；含新浪两源全天翻页实测 ~4s）
_COLLECT_TOTAL_TIMEOUT = 14.0      # 混合采集（主池 + 联网补充）总等待上限（秒）
_PAGE_WAVE = 6                     # 单源每波并发翻页数
_PAGE_BUDGET = 8.0                 # 单源翻页总预算（秒），用尽保留已取页
_SINA_ZHIBO_PAGE_MAX = 30          # 新浪 7x24 翻页上限（100 条/页，覆盖今日全天约 20 页 + 余量）
_SINA_FINANCE_PAGE_MAX = 15        # 新浪财经滚动翻页上限（50 条/页）
_WEB_SEARCH_QUERIES = (
    "{date} site:cls.cn 芯片 半导体 算力 订单 政策",
    "{date} site:wallstreetcn.com 芯片 半导体 AI 算力",
    "{date} site:stcn.com 半导体 芯片 算力 大模型",
    "{date} site:21jingji.com AI 芯片 半导体 算力 大模型",
)
# 社交 / 视频 / 示例站与首页聚合：不是产业新闻原文页，丢弃
_WEB_BLOCKED_HOSTS = (
    "weibo.com", "weibo.cn", "bilibili.com", "haokan.baidu.com", "douyin.com",
    "xiaohongshu.com", "example.com", "example.org", "zhihu.com",
)
# 自媒体 / UGC / 聚合域名：泛 query 联网搜索几乎全是这些号的文章，丢弃（host, path 前缀；"/" = 整站）
_UGC_HOST_PATHS = (
    ("sohu.com", "/a/"),             # 搜狐号自媒体
    ("163.com", "/dy/"),             # 网易号
    ("baijiahao.baidu.com", "/"),    # 百家号
    ("mbd.baidu.com", "/"),          # 百度移动聚合页
    ("caifuhao.eastmoney.com", "/"), # 东财财富号
    ("user.guancha.cn", "/"),        # 观察者网风闻 UGC
    ("toutiao.com", "/"),            # 今日头条自媒体
    ("kuaishou.com", "/"),
    ("xueqiu.com", "/"),             # 雪球用户贴
)
# 聚合 / 滚动 / 早报类页面标题：不是单一事件，丢弃
_AGG_TITLE_RE = re.compile(r"热点小时报|小时报|日报|早报|晚报|周报|汇总|一览|速递|播报|滚动|实时更新")
# 主池快讯里的聚合 / 盘点标题（晚报 / 日报 / 汇总 / 一览 / 报纸头版）：上面的泛匹配会误杀
# 「经济日报金观平：…」「交易日报8.5亿美元」等正常正文；主池用收紧版：日报类词只认标题
# 结尾或括号 / 竖线前的聚合刊头
_AGG_TITLE_RE_MAIN = re.compile(
    r"热点小时报|Plus日报|汇总|一览|速递|头版"
    r"|(?:早报|晚报|午报|日报|周报)(?:\s*[（(｜|]|\s*$)"
)
# 长串 0 的畸形链接（搜索结果里出现的伪造 / 占位 URL）
_ZERO_RUN_RE = re.compile(r"0{8,}")
_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"([a-zA-Z:_-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))")
_DESC_KEYS = ("description", "og:description", "twitter:description")
_TIME_KEYS = ("article:published_time", "og:release_date", "publishdate", "pubdate", "publish_time")
_PAGE_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FinRAG/1.0)"}


def canonical_url(url: str) -> str:
    """规范化链接用于去重：小写 host、去 fragment、去 utm_/spm 跟踪参数、去尾斜杠"""
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    host = (p.hostname or "").lower()
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith(("utm_", "spm"))]
    path = p.path.rstrip("/") or "/"
    return urlunsplit((p.scheme.lower(), host, path, urlencode(query), ""))


def clean_title(title: str, site: str) -> str:
    """剥离搜索标题末尾的站点名后缀（“标题 _ 东方财富网”“标题-虎嗅网”），已带 site 时直接用"""
    if site:
        stripped = re.sub(rf"\s*[_\-|—]\s*{re.escape(site)}\s*$", "", title).strip()
        if len(stripped) >= 6 and stripped != title:
            return stripped
    return title


def is_ugc_url(url: str) -> bool:
    """自媒体 / UGC / 聚合页链接（按域名 + 路径判定，不查 _WEB_BLOCKED_HOSTS）"""
    try:
        p = urlsplit(str(url or "").strip())
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if not host:
        return False
    path = p.path or "/"
    for h, prefix in _UGC_HOST_PATHS:
        if host == h or host.endswith("." + h):
            if prefix == "/" or path.startswith(prefix):
                return True
    return False


def is_agg_title(title: str) -> bool:
    """主池快讯标题是否聚合 / 盘点类（晚报、日报、汇总、一览、报纸头版等），不是单一事件"""
    return bool(_AGG_TITLE_RE_MAIN.search(title or ""))


def web_result_usable(url: str, title: str) -> bool:
    """搜索命中是否可用作候选：真实 http(s) 原文页、非黑名单站点、非 UGC、非首页、非聚合标题"""
    if not title or len(title) < 6:
        return False
    if not url.startswith(("http://", "https://")) or _ZERO_RUN_RE.search(url):
        return False
    try:
        p = urlsplit(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if not host or host in _WEB_BLOCKED_HOSTS or any(host.endswith("." + h) for h in _WEB_BLOCKED_HOSTS):
        return False
    if p.path in ("", "/"):
        return False  # 站点首页 / 栏目页不是单一新闻
    if is_ugc_url(url):
        return False
    if _AGG_TITLE_RE.search(title):
        return False
    return True


def parse_meta_tags(html_text: str):
    """从 HTML 提取 meta description 与发布时间（兼容 name/property 与属性顺序任意）"""
    desc, pub = "", ""
    for tag in _META_TAG_RE.findall(html_text):
        attrs: Dict[str, str] = {}
        for m in _ATTR_RE.finditer(tag):
            v = m.group(2) if m.group(2) is not None else (
                m.group(3) if m.group(3) is not None else m.group(4))
            attrs[m.group(1).lower()] = html.unescape(v or "")
        key = (attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or "").lower()
        content = (attrs.get("content") or "").strip()
        if not content:
            continue
        if not desc and key in _DESC_KEYS:
            desc = content
        elif not pub and key in _TIME_KEYS:
            pub = content
        if desc and pub:
            break
    return desc, pub


def fetch_web_page(url: str):
    """抓原文页 meta description 与发布时间；网络异常 / 反爬（403 等）返回空串，不抛异常"""
    try:
        r = httpx.get(url, headers=_PAGE_HEADERS, timeout=_PAGE_FETCH_TIMEOUT,
                      follow_redirects=True)
        if r.status_code != 200:
            return "", ""
        return parse_meta_tags(r.text[:200_000])
    except Exception:
        return "", ""


def collect_web(llm) -> List[Dict]:
    """联网搜索采集（可选能力）：模型客户端提供 web_search 时才生效（DeepSeek 无此能力直接返回 []）。

    流程：4 条定向 query 并发 llm.web_search（每条 query 结果带真实 url/title/site_name）→
    黑名单 / 聚合页 / 首页 / 畸形链接 / 重复链接过滤 → 并发抓原文页 meta description 与发布时间。
    返回与 RSS 采集同构的原始项（title/content/source/publish_time/url）；
    无 LLM / 无 web_search 能力 / 全部搜索失败 / 无有效条目返回 []（本路仅作补充源）。
    """
    if not llm or not callable(getattr(llm, "web_search", None)):
        return []
    now = datetime.now()
    date_label = f"{now.year}年{now.month}月{now.day}日"
    queries = [q.format(date=date_label) for q in _WEB_SEARCH_QUERIES]
    results: List[Dict] = []
    ex = ThreadPoolExecutor(max_workers=len(queries))
    try:
        futs = [ex.submit(llm.web_search, q) for q in queries]
        done, not_done = wait(futs, timeout=_WEB_SEARCH_TOTAL_TIMEOUT)
        if not_done:
            logger.warning(f"[hot-news] 联网搜索 {len(not_done)}/{len(futs)} 条 query 超时"
                           f"（>{_WEB_SEARCH_TOTAL_TIMEOUT:.0f}s），丢弃超时结果")
        for fut in done:
            try:
                results.extend(fut.result() or [])
            except Exception as e:
                logger.warning(f"[hot-news] 联网搜索 query 失败: {e}")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    if not results:
        logger.warning("[hot-news] 联网搜索无结果，跳过联网补充")
        return []
    candidates: List[tuple] = []
    seen_urls, seen_titles = set(), set()
    for r in results:
        if not isinstance(r, dict):
            continue
        title = collapse_ws(html.unescape(str(r.get("title") or "")))
        url = str(r.get("url") or "").strip()
        site = collapse_ws(str(r.get("site_name") or "")) or "联网搜索"
        title = clean_title(title, site if site != "联网搜索" else "")
        if not web_result_usable(url, title):
            continue
        cu = canonical_url(url)
        nt = norm(title)
        if cu in seen_urls or nt in seen_titles:
            continue
        seen_urls.add(cu)
        seen_titles.add(nt)
        candidates.append((title, url, site))
        if len(candidates) >= _WEB_SEARCH_MAX_ITEMS:
            break
    if not candidates:
        logger.warning("[hot-news] 联网搜索结果全部被过滤，跳过联网补充")
        return []

    now_ts = now.timestamp()

    def _build(cand):
        title, url, site = cand
        desc, pub = fetch_web_page(url)
        desc = collapse_ws(html.unescape(desc))
        dt = parse_time(pub) if pub else None
        if dt is None or dt.timestamp() > now_ts + 6 * 3600:
            # 拿不到发布时间 / 时间异常：用抓取时刻占位但标未验证（不冒充刚发布）
            pub_str = now.strftime("%Y-%m-%d %H:%M:%S")
            verified = False
        elif (now_ts - dt.timestamp()) > 36 * 3600:
            # 旧文（>36h）：保留真实发布时间，不再压成 now 冒充新文（排序固定半档时效，旧文自然落选）
            pub_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            verified = False
        else:
            pub_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            verified = True
        return {
            "title": title,
            "content": (desc if len(desc) >= 20 else title)[:500],
            "source": site,
            "publish_time": pub_str,
            "url": url,
            "time_verified": verified,
        }

    with ThreadPoolExecutor(max_workers=min(_WEB_PAGE_MAX_WORKERS, len(candidates))) as ex2:
        out = list(ex2.map(_build, candidates))
    logger.info(f"[hot-news] 联网搜索: {len(out)}/{len(results)} 条候选")
    return out


def _oldest_time(items: List[Dict]):
    """一批条目里最早的发布时间（无合法时间为 None）"""
    dts = [dt for dt in (parse_time(x.get("publish_time")) for x in items) if dt is not None]
    return min(dts) if dts else None


def _fetch_today_pages(fetch_page, max_pages: int, cutoff: datetime,
                       wave: int = _PAGE_WAVE, budget: float = _PAGE_BUDGET) -> List[Dict]:
    """波次并发翻页（最新页→旧页）翻到跨过今日 0 点（cutoff）为止，返回各页合并条目。

    fetch_page(page) -> 该页条目（按时间倒序）。停止条件：本波全空 / 本波任一非空页最旧时间 < cutoff /
    达到 max_pages / 总预算 budget 用尽（保留已取页不清空，清空只在第一波就没拿到任何页）。
    cutoff 之前的条目原样返回，由上层时间过滤丢弃。
    """
    deadline = time.monotonic() + budget
    out: List[Dict] = []
    page = 1
    ex = ThreadPoolExecutor(max_workers=wave)
    try:
        while page <= max_pages:
            batch = list(range(page, min(page + wave, max_pages + 1)))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning(f"[hot-news] 翻页预算 {budget:.0f}s 用尽（已取到第 {page - 1} 页）")
                break
            fut_map = {ex.submit(fetch_page, p): p for p in batch}
            done, not_done = wait(list(fut_map), timeout=remaining)
            got: Dict[int, List[Dict]] = {}
            for fut in done:
                p = fut_map[fut]
                try:
                    got[p] = fut.result() or []
                except Exception as e:
                    logger.warning(f"[hot-news] 翻页第 {p} 页失败: {e}")
            for p in sorted(got):
                out.extend(got[p])
            if not_done:
                logger.warning(f"[hot-news] 翻页预算 {budget:.0f}s 用尽（第 {batch[0]}~ 页未完成丢弃）")
                break
            page = batch[-1] + 1
            if not any(got.values()):
                break  # 本波全空：数据源到底
            oldest = _oldest_time([x for p in sorted(got) for x in got[p]])
            if oldest is not None and oldest < cutoff:
                break  # 本波已跨过今日 0 点
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def collect_live() -> List[Dict]:
    """直连快讯主池并发采集：权威快讯（新浪7x24 / 金十 / 财联社 / 华尔街见闻）+ AI 垂媒 RSS + 东财时间序

    新浪 7x24 与新浪财经滚动波次并发翻页到今日 0 点（补全上午/中午/凌晨稿）；
    总等待上限 _LIVE_TOTAL_TIMEOUT 秒：慢源超时丢弃，不再被单个 TLS 卡死源拖到 10s+；
    未完成线程交给 executor 自行结束（shutdown(wait=False)），不阻塞请求。
    """
    from financial_rag.pick_news.rss_fetcher import (
        AI_FEEDS,
        NEWSNOW_SOURCES,
        fetch_ai_feed,
        fetch_eastmoney_search,
        fetch_jin10_flash,
        fetch_newsnow,
        fetch_sina_finance,
        fetch_sina_zhibo,
    )
    cutoff = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    tasks = [(name, (lambda n=name, u=url: fetch_ai_feed(n, u, 30))) for name, url in AI_FEEDS]
    tasks.append(("新浪7x24", lambda: _fetch_today_pages(
        lambda p: fetch_sina_zhibo(100, page=p), _SINA_ZHIBO_PAGE_MAX, cutoff)))
    tasks.append(("新浪财经", lambda: _fetch_today_pages(
        lambda p: fetch_sina_finance(50, page=p), _SINA_FINANCE_PAGE_MAX, cutoff)))
    tasks.append(("金十数据", lambda: fetch_jin10_flash(30)))
    for name, sid in NEWSNOW_SOURCES:
        tasks.append((name, (lambda n=name, s=sid: fetch_newsnow(n, s, 30))))
    for kw in ("AI 芯片", "半导体 大模型 算力"):
        tasks.append((f"东方财富搜索:{kw}", (lambda k=kw: fetch_eastmoney_search(k, 20, sort="time"))))
    out: List[Dict] = []
    ex = ThreadPoolExecutor(max_workers=min(12, len(tasks)))
    try:
        futs = [(name, ex.submit(fn)) for name, fn in tasks]
        done, not_done = wait([f for _, f in futs], timeout=_LIVE_TOTAL_TIMEOUT)
        for name, fut in futs:
            if fut not in done:
                logger.warning(f"[hot-news] 新闻源 {name} 超时（>{_LIVE_TOTAL_TIMEOUT:.0f}s），丢弃")
                continue
            try:
                out.extend(fut.result() or [])
            except Exception as e:
                logger.warning(f"[hot-news] 新闻源 {name} 抓取失败: {e}")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def collect_mock() -> List[Dict]:
    from financial_rag.datasources.mock_data import mock_search_news
    res = mock_search_news("", max_news=40)
    return list(res.get("items", []))


def _future_result(fut, done, label: str, default):
    if fut not in done:
        logger.warning(f"[hot-news] {label}采集超时（>{_COLLECT_TOTAL_TIMEOUT:.0f}s），丢弃")
        return default
    try:
        return fut.result() or default
    except Exception as e:
        logger.warning(f"[hot-news] {label}采集失败: {e}")
        return default


def collect_all(llm) -> Tuple[List[Dict], str]:
    """采集入口：返回 (raw_items, source)，source 为 "mock" | "live"。

    mock 模式走 mock 池；否则主池（直连快讯）与联网补充（需 llm 提供 web_search）两路并发，
    只把联网补充里 time_verified=True 的当天稿追加在主池后；主池为空才整体回退联网稿件。
    """
    from financial_rag.config import is_mock_enabled
    if is_mock_enabled():
        return collect_mock(), "mock"
    web: List[Dict] = []
    if llm:
        ex = ThreadPoolExecutor(max_workers=2)
        try:
            f_live = ex.submit(collect_live)
            f_web = ex.submit(collect_web, llm)
            done, not_done = wait([f_live, f_web], timeout=_COLLECT_TOTAL_TIMEOUT)
            raw = _future_result(f_live, done, "直连快讯主池", [])
            web = _future_result(f_web, done, "联网搜索补充", [])
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    else:
        raw = collect_live()
    fresh_web = [w for w in web if w.get("time_verified")]
    raw = (raw + fresh_web) if raw else web
    return raw, "live"
