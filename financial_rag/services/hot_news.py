"""今日热门四条：AI / 芯片方向 × 国内/国际 × 利好/利空 的 2×2 候选新闻。

数据源：同花顺 / 新浪财经 / 东方财富（AI 关键词搜索）直连 API，不调 LLM。
- 方向过滤：标题或摘要须命中 AI / 芯片 / 算力 / 大模型等词典，其余新闻不收
  （用户 2026-12-15 明确：只关心 AI、芯片这块方向，泛宏观/其他个股影响有限）
- 当日优先：只收当天发布的新闻；当天池太小回退近 24 小时并标注 window
- 地域：强主体词典计分（国际 vs 国内），平局且都命中归国际（如“中美芯片”）
- 情绪：正负面词典计分（标题权重 2、摘要权重 1），打平/零命中判中性不入选
- 热度：多源同事件共现 + 情绪强度 + AI 词命中数 + 新鲜度 + 摘要丰富度
- 同事件按标题 bigram 包含度聚类；选 4 槽时避免同一事件重复占两槽
- 诚实缺席：某槽无达标样本返回 item=None + reason，不硬凑
"""
from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_CACHE: Dict[str, object] = {"ts": 0.0, "data": None}
_CACHE_TTL = 600.0  # 10 分钟缓存，避免反复抓外部源
# 东方财富关键词搜索：只搜 AI / 芯片方向，补国内/国际热点覆盖（同花顺、新浪是滚动快讯流）
# 「美股」「英伟达」不可或缺：国际科技股涨跌/出口管制类新闻只在它们下能搜到
_EM_KEYWORDS = [
    ("AI", 12), ("AI芯片", 12), ("芯片", 12), ("半导体", 12), ("算力", 12), ("大模型", 12),
    ("存储芯片", 10), ("光模块", 10), ("英伟达", 12), ("美股", 12),
]

# ── 地域词典（强=2 分，弱=1 分）──
_INTL_STRONG = [
    "美联储", "美股", "纳指", "纳斯达克", "道指", "标普", "白宫", "特朗普", "拜登", "欧洲",
    "欧盟", "欧洲央行", "日本央行", "英国央行", "澳洲联储", "日元", "俄乌", "乌克兰", "普京",
    "泽连斯基", "中东", "以色列", "伊朗", "沙特", "欧佩克", "OPEC", "北约", "非农", "英伟达",
    "马斯克", "特斯拉", "苹果", "微软", "谷歌", "OpenAI", "Anthropic", "Meta", "台积电", "三星",
    "波音", "SpaceX", "比特币", "以太坊", "IMF",
    # AI / 芯片海外主体
    "AMD", "英特尔", "高通", "博通", "阿斯麦", "ASML", "美光", "海力士", "SK海力士",
    "xAI", "Grok", "ChatGPT", "Claude", "Gemini", "Copilot", "甲骨文", "超微电脑",
]
_INTL_WEAK = [
    "美国", "日本", "英国", "俄罗斯", "韩国", "印度", "德国", "法国", "加拿大", "墨西哥", "澳大利亚",
    "越南", "新加坡", "土耳其", "海外", "全球", "外盘", "原油", "黄金", "金价", "美元", "关税",
    "制裁", "地缘", "加密货币", "辉瑞", "高通", "英特尔", "甲骨文", "迪士尼",
]
_DOM_STRONG = [
    "A股", "沪指", "上证", "深成指", "创业板", "科创板", "科创50", "人民银行", "中国央行", "证监会",
    "国务院", "发改委", "财政部", "商务部", "工信部", "住建部", "上交所", "深交所", "北交所",
    "降准", "LPR", "MLF", "人民币", "国资委", "央企", "国企", "公积金", "政治局", "国家统计局",
    "社融", "专项债", "地方债", "汇金", "社保基金", "险资",
    # AI / 芯片国内主体（科创50 权重及产业链龙头）
    "DeepSeek", "海光", "摩尔线程", "昇腾", "鲲鹏", "北方华创", "中微公司", "长江存储",
    "长鑫存储", "兆易创新", "新易盛", "中际旭创", "天孚通信", "光迅科技", "沪电股份",
    "深南电路", "胜宏科技", "工业富联", "浪潮信息", "中科曙光", "科大讯飞", "紫光国微",
    "韦尔股份", "澜起科技", "芯原股份", "长电科技", "通富微电", "拓荆科技", "中科飞测",
    "华海清科", "龙芯", "景嘉微", "三安光电", "京东方", "壁仞", "燧原", "沐曦",
    "智谱", "月之暗面", "通义千问", "文心一言", "豆包",
]
_DOM_WEAK = [
    "中国", "我国", "国内", "央行", "港股", "恒指", "房地产", "楼市", "限购", "消费", "新能源",
    "光伏", "锂电", "华为", "小米", "比亚迪", "宁德时代", "茅台", "腾讯", "阿里",
    "阿里巴巴", "京东", "拼多多", "美团", "字节", "百度", "中芯国际", "寒武纪", "制造业", "出口", "内需",
    "中兴通讯", "立讯精密", "歌尔股份",
]

# ── 情绪词典（强=2 分，弱=1 分）──
_BULL_STRONG = [
    "大涨", "涨停", "暴涨", "飙升", "涨超", "降准", "降息", "减税", "降税", "回购", "增持",
    "获批", "中标", "签约", "创新高", "历史新高", "超预期", "扭亏", "预增", "翻倍", "利好",
    "重大突破", "放宽", "松绑", "补贴", "加码", "刺激", "提振", "取消关税", "大单", "上调",
]
_BULL_WEAK = [
    "上涨", "走高", "拉升", "反弹", "走强", "回暖", "复苏", "增长", "盈利", "分红", "突破",
    "支持", "鼓励", "推进", "受益", "领涨", "加仓", "改善", "企稳", "良好", "高开",
]
_BEAR_STRONG = [
    "大跌", "跌停", "暴跌", "崩盘", "跳水", "重挫", "爆雷", "暴雷", "退市", "立案", "处罚",
    "制裁", "断供", "加息", "加征", "预亏", "违约", "破产", "利空", "重罚", "封锁", "袭击",
    "警告", "下调", "损失", "跌超", "跌逾",
]
_BEAR_WEAK = [
    "下跌", "走低", "走弱", "下挫", "回落", "下滑", "亏损", "减持", "违规", "调查", "收紧",
    "风险", "警示", "裁员", "停产", "减产", "萎缩", "承压", "失守", "冲击", "冲突", "战争",
    "事故", "爆炸", "罚款", "压力", "放缓", "下降", "保守", "低开",
]

# ── AI / 芯片方向词典（硬门槛：标题或摘要须命中，同时作热度加权）──
# 只收 AI、芯片、算力、大模型、半导体产业链相关新闻；泛宏观/其他板块不进候选
_AI_TERMS = [
    # 方向 / 环节
    "人工智能", "大模型", "芯片", "半导体", "集成电路", "算力", "智算", "超算", "数据中心",
    "服务器", "液冷", "光模块", "光通信", "光芯片", "交换机", "晶圆", "封测", "存储芯片",
    "闪存", "光刻机", "光刻胶", "刻蚀", "先进制程", "先进封装", "第三代半导体", "碳化硅",
    "智能体", "多模态", "国产替代",
    # 海外主体（小写匹配；英文词按字母边界匹配）
    "英伟达", "台积电", "美光", "海力士", "阿斯麦", "英特尔", "高通", "博通", "甲骨文",
    "ai", "agi", "aigc", "llm", "gpu", "npu", "asic", "hbm", "cpo", "eda", "dram", "nand",
    "cowos", "nvidia", "amd", "intel", "tsmc", "asml", "openai", "anthropic", "chatgpt",
    "claude", "gemini", "copilot", "xai", "grok",
    # 国内主体
    "deepseek", "qwen", "kimi", "寒武纪", "中芯国际", "海光", "摩尔线程", "昇腾", "鲲鹏",
    "龙芯", "景嘉微", "长江存储", "长鑫存储", "兆易创新", "北方华创", "中微公司", "拓荆科技",
    "中科飞测", "华海清科", "芯原股份", "澜起科技", "韦尔股份", "长电科技", "通富微电",
    "工业富联", "浪潮信息", "中科曙光", "紫光国微", "新易盛", "中际旭创", "天孚通信",
    "光迅科技", "沪电股份", "深南电路", "胜宏科技", "科大讯飞", "智谱", "月之暗面",
    "通义千问", "文心一言", "豆包", "壁仞", "燧原", "沐曦",
]

_PUNCT_RE = re.compile(r"[\s\u3000，。、！？；：“”‘’（）()【】\[\]《》<>—\-_·,.;:!?\"'/\\|]+")
_SPACE_RE = re.compile(r"\s+")
# 短引号内容（如 “AI央行”“降准降息”）：标题党常用比喻写法，匹配词典前剥离
_SHORT_QUOTE_RE = re.compile(r"[“\"「『‘]([^”\"」』’]{1,16})[”\"」』’]")
# 缓释语境：「降低前期投入压力」「缓解风险」不是利空，情绪打分前删掉
_EASE_RE = re.compile(r"(降低|缓解|化解|减轻|消除)[^，。；！？]{0,8}(压力|风险|负担)")

_SLOT_META = [
    ("dom_bull", "domestic", "bullish", "国内 · 利好"),
    ("dom_bear", "domestic", "bearish", "国内 · 利空"),
    ("intl_bull", "international", "bullish", "国际 · 利好"),
    ("intl_bear", "international", "bearish", "国际 · 利空"),
]


# ===================== 文本/时间工具 =====================

def _norm(text: str) -> str:
    """归一化：去标点与空白、小写（标题聚类/词典匹配用）"""
    return _PUNCT_RE.sub("", str(text or "")).lower()


def _squash(text: str) -> str:
    """去掉全部空白，避免标题断词/排版空格导致关键词漏命中"""
    return _SPACE_RE.sub("", str(text or "")).lower()


def _strip_short_quotes(text: str) -> str:
    """剥离引号内的短内容（≤8 字，多为比喻/强调写法），长引语保留

    例：《当“AI央行”开始“降准降息”》剥后不再命中「央行/降准/降息」词典，
    避免比喻标题被误判成国内政策利好；真正政策新闻（不带引号）不受影响。
    """
    def _repl(m):
        inner = _PUNCT_RE.sub("", m.group(1))
        return "" if len(inner) <= 8 else m.group(0)
    return _SHORT_QUOTE_RE.sub(_repl, str(text or ""))


def _bigrams(norm: str):
    if len(norm) < 2:
        return frozenset([norm]) if norm else frozenset()
    return frozenset(norm[i:i + 2] for i in range(len(norm) - 1))


def _sim_big(a, b) -> float:
    """字符 bigram 包含度（短标题被长标题包含即视为同事件）

    极短标题（<8 个 bigram，约 9 字以内）共性短语太多，必须完全包含才算同事件：
    「美股短线跳水」与「港股大模型概念股短线跳水…」共享 4/5，但主谓不同。
    """
    if not a or not b:
        return 0.0
    m = min(len(a), len(b))
    shared = len(a & b)
    if not m or not shared:
        return 0.0
    if m < 8 and shared < m:
        return 0.0
    return shared / m


def _parse_time(raw) -> Optional[datetime]:
    """兼容 Unix 时间戳（同花顺 ctime）与 'YYYY-MM-DD HH:MM[:SS]' 字符串"""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.isdigit():
        try:
            v = int(s)
            if v > 1e12:
                v = v / 1000.0
            return datetime.fromtimestamp(v)
        except (ValueError, OSError, OverflowError):
            return None
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3]),
                            int(m[4] or 0), int(m[5] or 0), int(m[6] or 0))
        except ValueError:
            return None
    return None


# ===================== 分类与打分 =====================

_ASCII_TERM_RE: Dict[str, re.Pattern] = {}


def _has_term(text: str, term: str) -> bool:
    """词典命中：中文词子串匹配；ASCII 词按小写字母边界匹配（避免 ai 命中 said 等）"""
    t = term.lower()
    if t.isascii() and t.replace("-", "").replace("_", "").isalnum():
        pat = _ASCII_TERM_RE.get(t)
        if pat is None:
            pat = re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")
            _ASCII_TERM_RE[t] = pat
        return bool(pat.search(text))
    return t in text


def _hits(text: str, words: List[str]) -> int:
    return sum(1 for w in words if _has_term(text, w))


def _ai_hits(text: str) -> List[str]:
    return [w for w in _AI_TERMS if _has_term(text, w)]


def _classify_region(text: str) -> str:
    # 「博通集成」是 A 股公司，不能被国际词典的「博通」误伤
    text = text.replace("博通集成", "")
    intl = 2 * _hits(text, _INTL_STRONG) + _hits(text, _INTL_WEAK)
    dom = 2 * _hits(text, _DOM_STRONG) + _hits(text, _DOM_WEAK)
    if intl > dom or (intl == dom and intl > 0):
        return "international"
    return "domestic"


def _sentiment_score(text: str, strong: List[str], weak: List[str]) -> int:
    return 2 * _hits(text, strong) + _hits(text, weak)


def _classify_sentiment(title: str, body: str):
    """标题权重 2、摘要权重 1；返回 (bullish|bearish|'', 强度, 命中词)"""
    bull = 2 * _sentiment_score(title, _BULL_STRONG, _BULL_WEAK) + _sentiment_score(body, _BULL_STRONG, _BULL_WEAK)
    bear = 2 * _sentiment_score(title, _BEAR_STRONG, _BEAR_WEAK) + _sentiment_score(body, _BEAR_STRONG, _BEAR_WEAK)
    if bull > bear:
        matched = [w for w in _BULL_STRONG + _BULL_WEAK if _has_term(title, w)][:2]
        return "bullish", bull - bear, matched
    if bear > bull:
        matched = [w for w in _BEAR_STRONG + _BEAR_WEAK if _has_term(title, w)][:2]
        return "bearish", bear - bull, matched
    return "", 0, []


# ===================== 采集 =====================

def _collect_live() -> List[Dict]:
    from financial_rag.datasources.rss_fetcher import (
        fetch_ths_news, fetch_sina_finance, fetch_eastmoney_search,
    )
    tasks = [
        ("ths", lambda: fetch_ths_news(60)),
        ("sina", lambda: fetch_sina_finance(60)),
    ]
    for kw, n in _EM_KEYWORDS:
        tasks.append((f"em:{kw}", (lambda k=kw, m=n: fetch_eastmoney_search(k, m))))
    out: List[Dict] = []
    with ThreadPoolExecutor(max_workers=min(8, len(tasks))) as ex:
        futs = [(name, ex.submit(fn)) for name, fn in tasks]
        for name, fut in futs:
            try:
                out.extend(fut.result(timeout=25) or [])
            except Exception as e:
                logger.warning(f"[hot-news] 新闻源 {name} 抓取失败: {e}")
    return out


def _collect_mock() -> List[Dict]:
    from financial_rag.datasources.mock_data import mock_search_news
    res = mock_search_news("", max_news=40)
    return list(res.get("items", []))


# ===================== 聚类 =====================

def _cluster(raw_items: List[Dict]) -> List[Dict]:
    """同事件聚类：同标题/相似标题合并，记录 sources 集合（多源共现=热度信号）"""
    clusters: List[Dict] = []
    for it in raw_items:
        title = _SPACE_RE.sub(" ", str(it.get("title") or "")).strip()
        if not title:
            continue
        content = _SPACE_RE.sub(" ", str(it.get("content") or "")).strip() or title
        src = str(it.get("source") or "未知").strip()
        dt = it["_dt"]
        norm = _norm(title)
        big = _bigrams(norm)
        hit = None
        for c in clusters:
            if norm == c["norm"] or _sim_big(big, c["big"]) >= 0.55:
                hit = c
                break
        if hit is None:
            clusters.append({
                "norm": norm, "big": big, "title": title, "content": content,
                "sources": {src}, "latest": dt, "url": it.get("url") or "",
            })
        else:
            hit["sources"].add(src)
            if dt > hit["latest"]:
                hit["latest"] = dt
                if it.get("url"):
                    hit["url"] = it["url"]
            if len(content) > len(hit["content"]):
                hit["content"] = content
                hit["title"] = title
    return clusters


# ===================== 主入口 =====================

def fetch_hot_quad(refresh: bool = False) -> Dict:
    """抓今日热门四条（AI/芯片方向，2×2：国内/国际 × 利好/利空）。带 10 分钟进程内缓存。"""
    now_ts = time.time()
    if not refresh and _CACHE["data"] and now_ts - _CACHE["ts"] < _CACHE_TTL:
        data = dict(_CACHE["data"])
        data["cached"] = True
        return data

    from financial_rag.config import is_mock_enabled
    mock = is_mock_enabled()
    raw = _collect_mock() if mock else _collect_live()

    now = datetime.now()
    today = now.date()

    parsed: List[Dict] = []
    for it in raw:
        dt = _parse_time(it.get("publish_time"))
        title = (it.get("title") or "").strip()
        if not title or dt is None:
            continue
        parsed.append({**it, "_dt": dt})

    today_items = [x for x in parsed if x["_dt"].date() == today]
    if len(today_items) >= 12:
        pool, window = today_items, f"今日 {today.strftime('%m-%d')}"
    else:
        cut = now - timedelta(hours=24)
        pool, window = [x for x in parsed if x["_dt"] >= cut], "近 24 小时"

    clusters = _cluster(pool)
    buckets: Dict[tuple, List[Dict]] = {}
    ai_events = 0
    for c in clusters:
        t_raw = _squash(c["title"])
        b_raw = _squash(c["content"][:160])
        t_sq = _strip_short_quotes(t_raw) or t_raw
        b_sq = _strip_short_quotes(b_raw) or b_raw
        ai_title = _ai_hits(t_sq)
        ai_body = [w for w in _ai_hits(b_sq) if w not in ai_title]
        if not ai_title and not ai_body:
            continue  # 非 AI / 芯片方向：对科创50 综合影响有限，不进候选
        ai_events += 1
        region = _classify_region(t_sq + " " + b_sq[:80])
        # 情绪只看标题 + 摘要第一句（快讯首句是核心，避免技术描述/后文被误判方向）
        b_first = _EASE_RE.sub("", b_sq.split("。")[0])
        sent, strength, matched = _classify_sentiment(t_sq, b_first)
        if not sent:
            continue
        ai_all = (ai_title + ai_body)[:3]
        age_h = max(0.0, (now - c["latest"]).total_seconds() / 3600.0)
        fresh = 2.0 if age_h <= 12 else (1.0 if age_h <= 24 else 0.0)
        raw_sources = {s.split("财经")[0].strip() or s for s in c["sources"]}
        heat = (
            3.0 * max(0, len(raw_sources) - 1)
            + 0.5 * strength
            + 1.0 * min(3, len(ai_all))
            + fresh
            + (0.5 if len(c["content"]) >= 40 else 0.0)
        )
        why = []
        if len(raw_sources) > 1:
            why.append(f"{len(raw_sources)} 源共现")
        if matched:
            why.append("命中 " + "/".join(matched[:2]))
        if ai_all:
            why.append("AI/芯片 " + "/".join(ai_all[:2]))
        c.update({
            "region": region, "sentiment": sent, "heat": round(heat, 1),
            "heat_why": " · ".join(why) or "今日发布",
        })
        buckets.setdefault((region, sent), []).append(c)

    picked: List[Dict] = []
    slots: List[Dict] = []
    for key, region, sent, label in _SLOT_META:
        cands = sorted(buckets.get((region, sent), []),
                       key=lambda c: (-c["heat"], -c["latest"].timestamp()))
        chosen = None
        for c in cands:
            if any(_sim_big(c["big"], p["big"]) >= 0.5 for p in picked):
                continue  # 与已选槽同事件：跳过，避免四条其实是同一件事
            chosen = c
            break
        if chosen:
            picked.append(chosen)
            slots.append({
                "key": key, "region": region, "sentiment": sent, "label": label, "reason": "",
                "item": {
                    "title": chosen["title"],
                    "content": chosen["content"],
                    "source": " / ".join(sorted(chosen["sources"])),
                    "publish_time": chosen["latest"].strftime("%Y-%m-%d %H:%M"),
                    "url": chosen["url"],
                    "region": region,
                    "sentiment": sent,
                    "heat": chosen["heat"],
                    "heat_why": chosen["heat_why"],
                },
            })
        else:
            slots.append({
                "key": key, "region": region, "sentiment": sent, "label": label, "item": None,
                "reason": f"今天抓到的 AI/芯片新闻里暂无「{label.replace(' · ', '')}」达标样本，可点按钮重抓或直接粘贴新闻",
            })

    data = {
        "date": today.isoformat(),
        "window": window,
        "fetched_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "raw_count": len(parsed),
        "pool_size": len(clusters),
        "ai_size": ai_events,
        "scored_size": sum(len(v) for v in buckets.values()),
        "source": "mock" if mock else "live",
        "cached": False,
        "slots": slots,
    }
    if mock:
        logger.info(f"[hot-news] mock 模式返回：{sum(1 for s in slots if s['item'])}/4 槽有候选")
    else:
        logger.info(f"[hot-news] 原始 {len(parsed)} 条 → 聚类 {len(clusters)} 事件 → AI/芯片 {ai_events} 条 → "
                    f"{data['scored_size']} 条带方向 → {sum(1 for s in slots if s['item'])}/4 槽命中")
    _CACHE["ts"] = now_ts
    _CACHE["data"] = data
    return data
