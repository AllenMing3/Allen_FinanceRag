"""
RSS 新闻获取模块

功能:
- 第一手权威快讯（2026-12-24 加入热门主池）：新浪财经 7×24 直播快讯（直连 Sina zhibo API，
  时间到秒）/ 财联社电报 + 华尔街见闻快讯（newsnow 公共聚合 API，带原文 url）/ 金十快讯
  （直连 flash-api，带 important 标记）
- AI/科技媒体 RSS（热门池保底）：量子位 / IT之家 / TechCrunch AI / The Verge AI /
  OpenAI News / Hacker News（已实测可达）
- 新浪财经: 国内财经新闻（直连 Sina Roll API，2026-12-24 回热门主池；带真实 ctime）
- 同花顺: 实时财经资讯（直连 10jqka API，原热门源，接口 403 已下线出热门池）
- 东方财富: 按关键词搜索新闻（直连 Eastmoney Search API，供事件检索工具与热门主池用）
"""
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 可选依赖
try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False
    httpx = None  # type: ignore


# ===================== 通用 HTTP 配置 =====================

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
}
_TIMEOUT = 10  # 秒


# ===================== 同花顺 (10jqka) 直连 API =====================

def fetch_ths_news(max_news: int = 30) -> List[Dict]:
    """
    同花顺财经资讯 API — 实时财经新闻

    API: https://news.10jqka.com.cn/tapp/news/push/stock/
    """
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []

    try:
        url = "https://news.10jqka.com.cn/tapp/news/push/stock/"
        params = {
            "page": "1",
            "tag": "",
            "track": "website",
            "pagesize": str(max_news),
        }
        headers = {
            **_HEADERS,
            "Referer": "https://news.10jqka.com.cn/",
        }

        resp = httpx.get(url, params=params, headers=headers, timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning(f"同花顺 API 返回 {resp.status_code}")
            return []

        data = resp.json()
        news_list = data.get("data", {}).get("list", [])

        items = []
        for item in news_list[:max_news]:
            title = item.get("title", "")
            content = item.get("digest", "") or title
            content = _strip_html(content)

            pub_time = item.get("ctime", "")
            # 同花顺返回格式: "2026-06-14 15:30:00"

            items.append({
                "title": title,
                "content": content,
                "source": "同花顺",
                "publish_time": pub_time,
                "url": f"https://news.10jqka.com.cn/{item.get('id', '')}.shtml",
                "sentiment": _guess_sentiment(title),
            })

        logger.info(f"同花顺: {len(items)} 条")
        return items

    except Exception as e:
        logger.error(f"同花顺获取失败: {e}")
        return []


# ===================== 新浪财经直连 API =====================

def fetch_sina_finance(max_news: int = 30, page: int = 1) -> List[Dict]:
    """
    新浪财经滚动新闻 API — 国内财经新闻

    API: https://feed.mix.sina.com.cn/api/roll/get
    频道: pageid=153 (财经), lid=2516 (全部)；page 从 1 起往旧翻
    """
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []

    try:
        url = "https://feed.mix.sina.com.cn/api/roll/get"
        params = {
            "pageid": "153",
            "lid": "2516",
            "k": "",
            "num": max_news,
            "page": int(page),
        }

        resp = httpx.get(url, params=params, headers=_HEADERS, timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning(f"新浪财经 API 返回 {resp.status_code}")
            return []

        data = resp.json()
        result_data = data.get("result", {}).get("data", [])

        items = []
        for item in result_data[:max_news]:
            title = item.get("title", "")
            content = item.get("intro", "") or item.get("summary", "")
            content = _strip_html(content)

            # 新浪返回 ctime 为 Unix 时间戳字符串
            pub_time = ""
            ctime = item.get("ctime", "")
            if ctime:
                try:
                    pub_time = time.strftime(
                        "%Y-%m-%d %H:%M:%S", time.localtime(int(ctime))
                    )
                except Exception:
                    pass

            items.append({
                "title": title,
                "content": content,
                "source": "新浪财经",
                "publish_time": pub_time,
                "url": item.get("url", ""),
                "sentiment": _guess_sentiment(title),
            })

        logger.info(f"新浪财经: {len(items)} 条")
        return items

    except Exception as e:
        logger.error(f"新浪财经获取失败: {e}")
        return []


# ===================== 新浪财经 7×24 直播快讯直连 API =====================

def fetch_sina_zhibo(max_news: int = 80, page: int = 1) -> List[Dict]:
    """新浪财经 7×24 直播快讯 — 实时财经电报（政策 / 公司公告 / 行业快讯，时间到秒）

    API: https://zhibo.sina.com.cn/api/zhibo/feed?zhibo_id=152；page 从 1 起往旧翻（page_size 最大 100）
    """
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []

    try:
        url = "https://zhibo.sina.com.cn/api/zhibo/feed"
        params = {
            "page": int(page),
            "page_size": min(100, max_news),
            "zhibo_id": 152,
            "tag_id": 0,
            "dire": "f",
            "dpc": 1,
        }
        resp = httpx.get(url, params=params, headers=_HEADERS, timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning(f"新浪7x24 API 返回 {resp.status_code}")
            return []

        data = resp.json()
        raw_list = ((data.get("result", {}).get("data", {}) or {})
                    .get("feed", {}) or {}).get("list", []) or []
        items = []
        for x in raw_list[:max_news]:
            if not isinstance(x, dict):
                continue
            text = _strip_html(str(x.get("rich_text") or x.get("content") or ""))
            if not text:
                continue
            m = re.match(r"^【([^】]{4,80})】", text)
            title = m.group(1).strip() if m else text.split("。")[0][:60]
            if not title:
                continue
            items.append({
                "title": title,
                "content": text[:500],
                "source": "新浪财经",
                "publish_time": str(x.get("create_time") or "").strip(),
                "url": f"https://finance.sina.com.cn/7x24/?id={x.get('id', '')}",
                "sentiment": _guess_sentiment(title),
            })

        logger.info(f"新浪7x24: {len(items)} 条")
        return items

    except Exception as e:
        logger.error(f"新浪7x24获取失败: {e}")
        return []


# ===================== 东方财富直连 API =====================

def fetch_eastmoney_search(keyword: str, max_news: int = 30, sort: str = "default") -> List[Dict]:
    """
    东方财富搜索 API — 按关键词搜索财经新闻

    API: https://search-api-web.eastmoney.com/search/jsonp
    使用 JSON param 格式发送请求，返回 JSONP 包装数据
    sort: "default" 相关度排序；"time" 按时间倒序（热门主池用当天最新）
    """
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []

    try:
        url = "https://search-api-web.eastmoney.com/search/jsonp"
        # 东方财富搜索需要 JSON param 参数
        param_obj = {
            "uid": "",
            "keyword": keyword,
            "type": ["cmsArticleWebOld"],
            "client": "web",
            "clientType": "web",
            "clientVersion": "curr",
            "param": {
                "cmsArticleWebOld": {
                    "searchScope": "default",
                    "sort": sort,
                    "pageIndex": 1,
                    "pageSize": max_news,
                    "preTag": "",
                    "postTag": "",
                }
            },
        }
        params = {
            "cb": "jQuery",
            "param": json.dumps(param_obj, ensure_ascii=False),
        }
        headers = {
            **_HEADERS,
            "Referer": "https://so.eastmoney.com/",
        }

        resp = httpx.get(url, params=params, headers=headers, timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning(f"东方财富 API 返回 {resp.status_code}")
            return []

        # 去掉 JSONP 包装: jQuery({ ... })
        text = resp.text
        json_start = text.find("(")
        json_end = text.rfind(")")
        if json_start >= 0 and json_end > json_start:
            text = text[json_start + 1:json_end]

        data = json.loads(text)
        # 结果在 result.cmsArticleWebOld 中
        result_list = data.get("result", {}).get("cmsArticleWebOld", [])

        items = []
        for item in result_list[:max_news]:
            title = item.get("title", "")
            title = _strip_html(title)
            content = item.get("content", "") or title
            content = _strip_html(content)

            pub_time = item.get("date", "")
            # 东方财富返回格式: "2024-01-15 10:30:00"

            items.append({
                "title": title,
                "content": content,
                "source": "东方财富",
                "publish_time": pub_time,
                "url": item.get("url", ""),
                "sentiment": _guess_sentiment(title),
            })

        logger.info(f"东方财富搜索 '{keyword}': {len(items)} 条")
        return items

    except Exception as e:
        logger.error(f"东方财富搜索获取失败: {e}")
        return []


# ===================== 权威第一手快讯：newsnow 聚合 / 金十直连（2026-12-24 加） =====================

_NEWSNOW_BASE = "https://newsnow.busiyi.world/api/s"
_NEWSNOW_TIMEOUT = 5.0  # 公共聚合实例偶发 TLS 卡顿，超时宁可丢弃不拖主池
# newsnow 公共聚合实例的源 id（实测可达）：财联社电报（约 30 分钟缓存延迟）/ 华尔街见闻快讯
NEWSNOW_SOURCES = [
    ("财联社", "cls-telegraph"),
    ("华尔街见闻", "wallstreetcn"),
]


def _newsnow_time(x: Dict) -> str:
    """newsnow 条目时间：pubDate/timestamp 毫秒，或 extra.date / extra.extra.date（华尔街见闻嵌套）"""
    ts = x.get("pubDate") or x.get("timestamp")
    if not ts and isinstance(x.get("extra"), dict):
        extra = x["extra"]
        ts = extra.get("date") or ((extra.get("extra") or {}).get("date")
                                    if isinstance(extra.get("extra"), dict) else None)
    try:
        v = float(ts)
        if v > 1e12:
            v /= 1000.0
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v))
    except (TypeError, ValueError, OSError):
        return ""


def fetch_newsnow(source: str, source_id: str, max_news: int = 30) -> List[Dict]:
    """newsnow 公共聚合 API — 取财联社电报 / 华尔街见闻快讯（带原文 url 与毫秒时间戳）

    API: https://newsnow.busiyi.world/api/s?id=<source_id>
    """
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []
    try:
        resp = httpx.get(_NEWSNOW_BASE, params={"id": source_id}, headers=_HEADERS,
                         timeout=_NEWSNOW_TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning(f"newsnow:{source_id} 返回 {resp.status_code}")
            return []
        data = resp.json()
        items = []
        for x in (data.get("items") or [])[:max_news]:
            if not isinstance(x, dict):
                continue
            title = re.sub(r"\s+", " ", _strip_html(str(x.get("title") or ""))).strip()
            if not title:
                continue
            items.append({
                "title": title,
                "content": title[:500],
                "source": source,
                "publish_time": _newsnow_time(x),
                "url": str(x.get("url") or ""),
                "sentiment": _guess_sentiment(title),
            })
        logger.info(f"{source}(newsnow:{source_id}): {len(items)} 条")
        return items
    except Exception as e:
        logger.error(f"newsnow:{source_id} 获取失败: {e}")
        return []


def fetch_jin10_flash(max_news: int = 30) -> List[Dict]:
    """金十数据快讯（官方 flash-api 直连，带 important 标记 / 秒级时间 / 正文）

    API: https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1
    """
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []
    try:
        headers = {
            **_HEADERS,
            "x-app-id": "bVBF4FyRTn5NJF5n",
            "x-version": "1.0.0",
            "Referer": "https://www.jin10.com/",
        }
        resp = httpx.get("https://flash-api.jin10.com/get_flash_list",
                         params={"channel": "-8200", "vip": "1"},
                         headers=headers, timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning(f"金十 API 返回 {resp.status_code}")
            return []
        items = []
        for x in (resp.json().get("data") or [])[:max_news]:
            if not isinstance(x, dict):
                continue
            d = x.get("data") or {}
            content = _strip_html(str(d.get("content") or ""))
            title = _strip_html(str(d.get("title") or ""))
            if not title:
                m = re.match(r"^【([^】]{4,80})】", content)
                title = m.group(1).strip() if m else content.split("。")[0][:60]
            if not title:
                continue  # 纯图示/无文字快讯
            item_id = x.get("id") or ""
            items.append({
                "title": title,
                "content": (content or title)[:500],
                "source": "金十数据",
                "publish_time": str(x.get("time") or "").strip(),
                "url": f"https://flash.jin10.com/detail/{item_id}" if item_id else "",
                "important": bool(x.get("important")),
                "sentiment": _guess_sentiment(title),
            })
        logger.info(f"金十快讯: {len(items)} 条")
        return items
    except Exception as e:
        logger.error(f"金十快讯获取失败: {e}")
        return []


# ===================== AI/科技媒体 RSS（2026-12 换源：热门四条主池） =====================
# 热门新闻定位是 AI/芯片产业新闻本身（科创50 只是交易标的），数据源换成 AI 垂媒 +
# 科技媒体 RSS；不再从同花顺/新浪/东财这些泛财经滚动里捞（已实测噪声过高）。
AI_FEEDS = [
    ("量子位", "https://www.qbitai.com/feed"),
    ("IT之家", "https://www.ithome.com/rss/"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("OpenAI News", "https://openai.com/news/rss.xml"),
    ("Hacker News", "https://hnrss.org/newest?q=AI%20OR%20LLM&points=20"),
]

_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_RSS_MAX_CONTENT = 500


def _norm_pub_time(raw: str) -> str:
    """RSS pubDate（RFC 822）/ Atom updated（ISO 8601）→ 本地时间 YYYY-MM-DD HH:MM:SS"""
    s = str(raw or "").strip()
    if not s:
        return ""
    dt = None
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def fetch_ai_feed(source: str, url: str, max_news: int = 30) -> List[Dict]:
    """抓取单个 AI/科技媒体 RSS（兼容 RSS 2.0 <item> 与 Atom <entry>）"""
    if not HAS_HTTPX:
        logger.warning("请安装 httpx: pip install httpx")
        return []

    try:
        resp = httpx.get(url, headers=_HEADERS, timeout=_TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            logger.warning(f"{source} RSS 返回 {resp.status_code}")
            return []
        root = ET.fromstring(resp.content.strip())
    except Exception as e:
        logger.error(f"{source} RSS 获取失败: {e}")
        return []

    try:
        raw_items = root.findall(".//item") or root.findall(f".//{_ATOM_NS}entry")
        items = []
        for node in raw_items[:max_news]:
            title = _strip_html(node.findtext("title") or node.findtext(f"{_ATOM_NS}title") or "")
            if not title:
                continue
            desc = (node.findtext("description") or node.findtext(f"{_ATOM_NS}summary")
                    or node.findtext(f"{_ATOM_NS}content") or "")
            content = _strip_html(desc)[:_RSS_MAX_CONTENT] or title
            pub_time = _norm_pub_time(
                node.findtext("pubDate") or node.findtext(f"{_ATOM_NS}updated")
                or node.findtext(f"{_ATOM_NS}published") or "")
            link = (node.findtext("link") or "").strip()
            if not link:
                for ln in node.findall(f"{_ATOM_NS}link"):
                    if ln.get("rel") in (None, "alternate") and ln.get("href"):
                        link = ln.get("href")
                        break
            items.append({
                "title": title,
                "content": content,
                "source": source,
                "publish_time": pub_time,
                "url": link,
                "sentiment": _guess_sentiment(title),
            })
    except Exception as e:
        logger.error(f"{source} RSS 解析失败: {e}")
        return []

    logger.info(f"{source}: {len(items)} 条")
    return items


# ===================== 搜索与聚合 =====================

def search_news(
    keyword: str,
    feeds: Optional[List[str]] = None,
    max_news: int = 30,
) -> Dict:
    """
    从多个国内数据源搜索新闻并按关键词过滤

    Args:
        keyword: 搜索关键词（支持逗号/顿号分隔多关键词）
        feeds: 未使用，保留兼容
        max_news: 每个源最大返回条数

    Returns:
        {
            "keyword": "AI人工智能",
            "total": 15,
            "items": [...],
            "elapsed_ms": 1200,
        }
    """
    # Mock 模式
    from financial_rag.config import is_mock_enabled
    if is_mock_enabled():
        from financial_rag.datasources.mock_data import mock_search_news
        return mock_search_news(keyword, max_news=max_news)

    t0 = time.time()
    all_items = []

    # 拆分关键词
    kw_parts = [
        kw.strip()
        for kw in keyword.replace("、", ",").replace("，", ",").split(",")
        if kw.strip()
    ]

    # 1. 东方财富搜索（直连 API，按关键词精准搜索）
    items = fetch_eastmoney_search(keyword, max_news=max_news)
    all_items.extend(items)

    # 2. 同花顺（直连 API，实时资讯）
    items = fetch_ths_news(max_news=max_news * 2)
    all_items.extend(items)

    # 3. 新浪财经（直连 API，滚动新闻）
    items = fetch_sina_finance(max_news=max_news)
    all_items.extend(items)

    # 按关键词过滤
    filtered = []
    for item in all_items:
        text = item.get("title", "") + " " + item.get("content", "")
        # 至少匹配一个关键词子词（长度 >= 2）
        if any(p in text for p in kw_parts if len(p) >= 2):
            filtered.append(item)
        elif not kw_parts:
            filtered.append(item)

    # 去重（按标题）
    seen_titles = set()
    deduped = []
    for item in filtered:
        title = item.get("title", "").strip()
        if title and title not in seen_titles:
            seen_titles.add(title)
            deduped.append(item)

    deduped = deduped[:max_news]

    elapsed = (time.time() - t0) * 1000
    logger.info(f"新闻搜索 '{keyword}': 获取 {len(all_items)} 条, 过滤后 {len(deduped)} 条 ({elapsed:.0f}ms)")

    return {
        "keyword": keyword,
        "total": len(deduped),
        "items": deduped,
        "elapsed_ms": elapsed,
    }


def fetch_all_news(max_per_source: int = 20) -> List[Dict]:
    """
    获取所有数据源的最新新闻（不过滤）

    Returns:
        List of news item dicts
    """
    # Mock 模式
    from financial_rag.config import is_mock_enabled
    if is_mock_enabled():
        from financial_rag.datasources.mock_data import mock_fetch_all_news
        return mock_fetch_all_news(max_per_source=max_per_source)

    all_items = []

    # 同花顺（直连 API）
    items = fetch_ths_news(max_news=max_per_source)
    all_items.extend(items)

    # 新浪财经（直连 API）
    items = fetch_sina_finance(max_news=max_per_source)
    all_items.extend(items)

    # 东方财富（直连 API，取最新资讯）
    items = fetch_eastmoney_search("财经", max_news=max_per_source)
    all_items.extend(items)

    return all_items[:max_per_source * 3]


# ===================== 辅助函数 =====================

def _strip_html(text: str) -> str:
    """去除 HTML 标签"""
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&quot;", '"').replace("&#39;", "'")
    return text.strip()


def _guess_sentiment(title: str) -> str:
    """基于标题关键词简单推断情绪"""
    positive_words = ["增长", "上升", "利好", "突破", "创新高", "盈利", "分红", "回购", "超预期", "上涨"]
    negative_words = ["下跌", "亏损", "暴雷", "处罚", "违规", "退市", "减持", "下滑", "预警", "暴跌"]

    pos_count = sum(1 for w in positive_words if w in title)
    neg_count = sum(1 for w in negative_words if w in title)

    if pos_count > neg_count:
        return "正面"
    elif neg_count > pos_count:
        return "负面"
    return "中性"
