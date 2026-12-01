"""
Financial RAG — 自研评判机制（重大新闻 → 科创50 影响量化）

产品定位：这不是 RAG 产品，知识库只是半个证据源。最终研判由两侧各 50% 合成：
  - KB 侧 50%：知识库佐证分（相关度 / 条数 / 一手数据 / 检索门控）
  - 自研 + LLM 侧 50%：规则质量分与 LLM 结构化判断各半
方向由 LLM 判定、自研规则校验与降级；KB 矛盾降置信度但不翻转方向。

温度（幅度）只对科创50指数给预期区间，且只对通过重大性硬门槛的新闻给；
未达门槛 → 不出幅度、不建档复盘（小新闻不追求准确率）。

诚实边界（不可美化）：
  - 成分股清单本地手工维护，非交易所官方最新；权重等权近似（index_weight 无权限）
  - 幅度 = 经验基线 × 强度 × 暴露度，经 KB 佐证校准与 LLM 预期融合，非实测
  - LLM 没给幅度 → 只用规则侧并标 degraded；不编造精确数字
  - 等权近似会低估龙头真实权重，此局限在 basis 中明示
"""
import os
import re
import json
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 资产与常量
# ---------------------------------------------------------------------------

STAR50_PATH = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "dictionaries", "star50_members.json"
))

# 重大性硬门槛：低于此分不出温度、不建档
MATERIALITY_THRESHOLD = 55
# 指数幅度绝对值上限（%）：超出视为不可信，丢弃而非截断成"看起来合理"的数字
MAGNITUDE_CAP = 20.0
# 融合权重：KB 侧 50%，自研+LLM 侧 50%（侧内规则与 LLM 再各半）
W_KB = 0.5
W_SELF = 0.5
W_RULE_IN_SELF = 0.5

# 事件类型 → (中文名, 识别关键词, 指数幅度经验基线绝对值区间 %)
# 基线是自研评判资产（经验值，非实测），符号由 LLM verdict 决定
EVENT_TYPES = {
    "policy_regulation": ("政策/监管", ["政策", "新政", "监管", "工信部", "发改委", "国务院",
                                      "补贴", "试点", "规划", "立法", "新规", "指导意见"], (0.8, 2.5)),
    "sanction_restrict": ("制裁/管制", ["制裁", "管制", "禁售", "禁令", "实体清单", "出口限制",
                                       "断供", "封锁", "加征关税"], (0.6, 2.5)),
    "earnings": ("财报/业绩", ["财报", "业绩", "营收", "净利润", "毛利", "季报", "年报",
                              "业绩预告", "超预期", "低于预期", "扭亏", "亏损"], (0.3, 1.2)),
    "order_contract": ("订单/中标", ["订单", "中标", "签约", "合同", "采购", "供货",
                                    "框架协议", "协议", "大客户", "定点"], (0.2, 0.9)),
    "capacity_production": ("产能/量产", ["产能", "量产", "投产", "扩产", "产线", "良率",
                                        "出货", "交付", "满产", "爬坡"], (0.2, 0.9)),
    "tech_breakthrough": ("技术突破", ["突破", "研发成功", "流片", "首发", "全球首个", "国内首个",
                                      "专利", "制程", "性能提升", "迭代"], (0.3, 1.5)),
    "product_launch": ("产品/发布会", ["发布", "发布会", "新品", "上市", "推出", "上线",
                                      "开源", "商用"], (0.2, 1.0)),
    "ma_restructure": ("并购/重组", ["并购", "收购", "重组", "合并", "增资", "入股",
                                    "借壳", "分拆", "股权转让"], (0.3, 1.5)),
    "accident_litigation": ("事故/诉讼", ["事故", "诉讼", "起诉", "处罚", "罚款", "违规",
                                        "立案", "召回", "爆炸", "停产", "调查"], (0.4, 1.8)),
    "shareholding": ("减持/解禁", ["减持", "解禁", "增持", "回购", "质押", "平仓",
                                  "股东", "套现"], (0.2, 1.0)),
    "price_change": ("价格/价格战", ["降价", "涨价", "价格战", "调价", "提价", "杀价",
                                    "毛利率下滑"], (0.3, 1.2)),
    "other": ("其他", [], (0.1, 0.5)),
}

# 板块级事件：影响整个板块而非单一公司，重大性额外加分
_SECTOR_LEVEL = {"policy_regulation", "sanction_restrict", "price_change"}

_EVENT_PATTERNS = {
    k: re.compile("|".join(re.escape(w) for w in v[1]))
    for k, v in EVENT_TYPES.items() if v[1]
}

# 量化数据识别（金额 / 比例 / 倍数与产能）
_AMOUNT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:亿元|亿|万元|万|亿美元|百万|千万)")
_RATIO_RE = re.compile(r"\d+(?:\.\d+)?\s*%|百分之\d+")
_MULTIPLE_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:倍|纳米|nm|GW|MW|万片|万台|万套|颗|PFLOPS|TOPS)")
_FIRST_HAND_RE = re.compile(r"营收|净利|毛利|出货|产能|订单|研发|财报|同比|环比")
_NUM_RE = re.compile(r"\d")

_STAR50_CACHE: dict = {}


# ---------------------------------------------------------------------------
# 科创50 清单加载（本地资产，不依赖指数接口）
# ---------------------------------------------------------------------------

def load_star50(path: str = STAR50_PATH) -> dict:
    """加载科创50 成分股清单（惰性一次）+ 注入词典供实体识别/检索复用。

    返回 {meta, members, industry_keywords, name_map, weight_pct}。
    清单缺失时返回空成员（诚实降级：不猜成分股）。
    """
    if _STAR50_CACHE:
        return _STAR50_CACHE

    meta, members, industry_keywords = {}, [], {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        meta = data.get("meta") or {}
        members = [m for m in (data.get("members") or [])
                 if isinstance(m, dict) and m.get("ts_code") and m.get("name")]
        industry_keywords = data.get("industry_keywords") or {}
    except FileNotFoundError:
        logger.warning(f"[Judgment] 科创50 清单不存在: {path}（映射降级为无命中）")
    except Exception as e:
        logger.warning(f"[Judgment] 科创50 清单加载失败: {e}")

    n = len(members)
    weight_pct = round(100.0 / n, 4) if n else 0.0
    name_map = {}
    for m in members:
        m["weight_pct"] = weight_pct
        name_map[m["name"]] = m["ts_code"]

    _STAR50_CACHE.update({
        "meta": meta, "members": members, "industry_keywords": industry_keywords,
        "name_map": name_map, "weight_pct": weight_pct,
    })

    # 注入词典：成分股名进入 stock_map / jieba，实体抽取与检索才能识别它们
    if name_map:
        try:
            from financial_rag.retrievers.dictionary_registry import get_registry
            get_registry().add_words(
                "stocks", {m["name"]: (m["ts_code"], m["name"]) for m in members},
                source="star50_members",
            )
        except Exception as e:
            logger.debug(f"[Judgment] 成分股注入词典跳过: {e}")

    logger.info(f"[Judgment] 科创50 清单: {n} 只，等权 {weight_pct}%，"
                f"官方={meta.get('authoritative', False)}")
    return _STAR50_CACHE


def star50_name_map() -> dict:
    """名→代码映射，供研判台账标的解析复用（词典裁决，不猜代码）。"""
    return load_star50()["name_map"]


# ---------------------------------------------------------------------------
# 暴露映射：新闻 → 科创50 成分股
# ---------------------------------------------------------------------------

def map_exposure(text: str, entities: dict = None) -> dict:
    """命中成分股（直接暴露）+ 命中行业（板块传导）。

    直接暴露只认清单里的规范名（含 entities.companies），不做模糊猜测；
    行业命中只用于板块传导系数，不给个股幅度。
    """
    star = load_star50()
    text = text or ""
    companies = []
    for c in (entities or {}).get("companies") or []:
        companies.append(c.get("name", "") if isinstance(c, dict) else str(c))

    hit_members, seen = [], set()
    for m in star["members"]:
        name = m["name"]
        if name in text or name in companies:
            if name not in seen:
                seen.add(name)
                hit_members.append({
                    "name": name, "ts_code": m["ts_code"],
                    "industry": m.get("industry", ""), "weight_pct": m["weight_pct"],
                    "channel": "direct",
                })

    hit_industries = []
    for industry, kws in (star["industry_keywords"] or {}).items():
        if any(kw and kw in text for kw in kws):
            hit_industries.append(industry)

    exposure_weight = round(sum(m["weight_pct"] for m in hit_members), 4)
    return {
        "members": hit_members,
        "industries": hit_industries,
        "exposure_weight": exposure_weight,
        "direct_hits": len(hit_members),
        "weight_basis": star["meta"].get("weight_basis", "equal_weight"),
        "membership_authoritative": bool(star["meta"].get("authoritative", False)),
    }


def exposure_factor(exposure: dict) -> float:
    """暴露度 → 传导系数（可解释、有界）。

    命中权重占比越高传导越强；无个股命中但有行业命中 → 板块情绪传导；
    两者皆无 → 弱传导。等权近似下龙头被低估，此局限在 basis 明示。
    """
    w = exposure.get("exposure_weight", 0.0) or 0.0
    if exposure.get("direct_hits"):
        return round(0.5 + min(1.0, w / 10.0), 4)
    if exposure.get("industries"):
        return 0.6
    return 0.4


# ---------------------------------------------------------------------------
# 事件分类与重大性硬门槛
# ---------------------------------------------------------------------------

def classify_event(text: str) -> tuple:
    """事件类型识别：命中关键词最多的白名单类型胜出，无命中 → other。"""
    text = text or ""
    best, best_hits, matched = "other", 0, []
    for etype, pattern in _EVENT_PATTERNS.items():
        hits = pattern.findall(text)
        if len(hits) > best_hits:
            best, best_hits, matched = etype, len(hits), sorted(set(hits))[:6]
    return best, matched


def score_materiality(text: str, metrics: dict = None, entities: dict = None,
                      exposure: dict = None, event_type: str = "other") -> dict:
    """重大性硬门槛（自研规则，不交给 LLM 主观判断）。

    计分：白名单事件 +30；板块级事件 +15；量化数据最高 +30；
          直接命中成分股每只 +10（上限 20）；行业命中 +10；短文 -20。
    """
    text = text or ""
    exposure = exposure or {}
    reasons, score = [], 0

    label = EVENT_TYPES.get(event_type, EVENT_TYPES["other"])[0]
    if event_type != "other":
        score += 30
        reasons.append(f"命中重大事件类型「{label}」+30")
    else:
        reasons.append("未命中重大事件白名单 +0")

    if event_type in _SECTOR_LEVEL:
        score += 15
        reasons.append("板块级事件（影响整个板块而非单一公司）+15")

    quant = 0
    if _AMOUNT_RE.search(text):
        quant += 15
        reasons.append("含具体金额 +15")
    if _RATIO_RE.search(text):
        quant += 10
        reasons.append("含具体比例 +10")
    if _MULTIPLE_RE.search(text):
        quant += 10
        reasons.append("含倍数/产能/制程等硬指标 +10")
    quant = min(30, quant)
    score += quant
    if not quant:
        reasons.append("无量化数据 +0")

    direct = exposure.get("direct_hits", 0)
    if direct:
        bonus = min(20, direct * 10)
        score += bonus
        reasons.append(f"直接命中科创50成分股 {direct} 只 +{bonus}")
    if exposure.get("industries"):
        score += 10
        reasons.append(f"命中板块关键词（{'、'.join(exposure['industries'][:3])}）+10")

    # 短快讯惩罚只在「非板块级事件 且 无量化数据」时生效：
    # "寒武纪被纳入实体清单"这类十几个字的重大节点不能被字数门槛漏掉
    if len(text.strip()) < 80 and event_type not in _SECTOR_LEVEL and not quant:
        score -= 20
        reasons.append("正文不足 80 字且无量化数据，信息量不够 -20")

    score = max(0, min(100, score))
    is_material = event_type != "other" and score >= MATERIALITY_THRESHOLD
    if not is_material:
        reasons.append(f"未达重大门槛（{score} < {MATERIALITY_THRESHOLD}）→ 不出幅度、不建档")
    return {
        "is_material": is_material,
        "score": score,
        "threshold": MATERIALITY_THRESHOLD,
        "event_type": event_type,
        "event_label": label,
        "quant_score": quant,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# KB 佐证分（占最终权重 50%）
# ---------------------------------------------------------------------------

def score_kb_support(kb_sources: list = None, kb_search_info: dict = None) -> dict:
    """知识库佐证强度：相关度 / 条数 / 一手数据 / 检索门控。

    用 top_score 相对 threshold 的倍数而非绝对分，避免不同检索标度失真。
    检索被硬拦截或零结果 → 佐证接近 0（诚实：没有证据就是没有）。
    """
    sources = kb_sources or []
    info = kb_search_info or {}
    reasons = []
    count = len(sources)

    if info.get("gate_blocked"):
        return {"score": 5, "count": count, "top_score": 0.0, "relevance_ratio": 0.0,
                "has_first_hand_data": False,
                "reasons": ["检索质量门控硬拦截，知识库无可用佐证 → 5 分"]}
    if not count:
        return {"score": 5, "count": 0, "top_score": 0.0, "relevance_ratio": 0.0,
                "has_first_hand_data": False,
                "reasons": ["知识库零结果，无佐证 → 5 分"]}

    tops = info.get("top_scores") or [s.get("score", 0) for s in sources]
    top = float(tops[0]) if tops else 0.0
    threshold = float(info.get("threshold") or 0) or 0.0
    ratio = (top / threshold) if threshold > 0 else 1.0
    ratio = max(0.0, min(2.0, ratio))

    score = 30
    reasons.append(f"检索到 {count} 条过阈值证据 → 基础 30")
    rel_bonus = round(15 * ratio)
    score += rel_bonus
    reasons.append(f"相关度 top/threshold={ratio:.2f} → +{rel_bonus}")
    cnt_bonus = round(20 * min(1.0, count / 3.0))
    score += cnt_bonus
    reasons.append(f"证据条数 {count}（3 条封顶）→ +{cnt_bonus}")

    joined = " ".join(str(s.get("text", ""))[:600] for s in sources[:5])
    has_data = bool(_NUM_RE.search(joined) and _FIRST_HAND_RE.search(joined))
    if has_data:
        score += 20
        reasons.append("证据含一手财务/经营数据 → +20")
    else:
        reasons.append("证据无一手数据 → +0")

    return {"score": max(0, min(100, score)), "count": count, "top_score": round(top, 4),
            "relevance_ratio": round(ratio, 3), "has_first_hand_data": has_data,
            "reasons": reasons}


def detect_contradiction(verdict: str, kb_sources: list = None) -> bool:
    """KB 与新闻方向是否明显矛盾（只降置信度，不翻转方向）。"""
    if verdict not in ("bullish", "bearish"):
        return False
    joined = " ".join(str(s.get("text", ""))[:800] for s in (kb_sources or [])[:5])
    if not joined:
        return False
    neg = len(re.findall(r"下降|亏损|裁员|下滑|制裁|暴跌|违规|退市|预警|不及预期", joined))
    pos = len(re.findall(r"增长|突破|超预期|创新高|获批|盈利|回暖|上调", joined))
    return (verdict == "bullish" and neg >= 2 and neg > pos) or \
           (verdict == "bearish" and pos >= 2 and pos > neg)


# ---------------------------------------------------------------------------
# 自研规则质量分 + LLM 置信度映射（合成侧内各 50%）
# ---------------------------------------------------------------------------

def score_rule_quality(text: str, metrics: dict = None, structured: dict = None) -> dict:
    """规则侧质量分：数据完备度 / 信号条数 / 证据逐字率 / 强度 / 判定依据。"""
    structured = structured or {}
    reasons, score = [], 0
    text = text or ""

    if metrics:
        score += 25
        reasons.append(f"抽取到 {len(metrics)} 项财务指标 → +25")
    else:
        reasons.append("未抽取到财务指标 → +0")

    sigs = structured.get("key_signals") or []
    if 2 <= len(sigs) <= 4:
        score += 20
        reasons.append(f"关键信号 {len(sigs)} 条（契约 2-4）→ +20")
    else:
        reasons.append(f"关键信号 {len(sigs)} 条越界 → +0")

    cited = [s for s in sigs if isinstance(s, dict) and (s.get("evidence") or "").strip()]
    verbatim = [s for s in cited
                if s["evidence"].startswith(("知识库:", "知识库：")) or s["evidence"] in text]
    if cited:
        rate = len(verbatim) / len(cited)
        bonus = round(25 * rate)
        score += bonus
        reasons.append(f"证据逐字命中率 {rate:.0%}（{len(verbatim)}/{len(cited)}）→ +{bonus}")
    else:
        reasons.append("信号无原文依据 → +0")

    sevs = [s.get("severity") for s in sigs
            if isinstance(s, dict) and isinstance(s.get("severity"), int)]
    if sevs and sum(sevs) / len(sevs) >= 3:
        score += 15
        reasons.append(f"平均信号强度 {sum(sevs) / len(sevs):.1f} ≥ 3 → +15")

    if (structured.get("verdict_reasoning") or "").strip():
        score += 15
        reasons.append("判定依据非空 → +15")
    else:
        reasons.append("判定依据缺失 → +0")

    return {"score": max(0, min(100, score)), "reasons": reasons}


_LLM_CONF_SCORE = {"high": 85, "medium": 60, "low": 30}


def llm_confidence_score(confidence: str) -> int:
    return _LLM_CONF_SCORE.get((confidence or "").strip().lower(), 40)


def confidence_label(score: float) -> str:
    """融合分 → 置信度标签。阈值偏严：证据与输出质量高不等于判断一定对。"""
    if score >= 80:
        return "high"
    if score >= 55:
        return "medium"
    return "low"


# ---------------------------------------------------------------------------
# 幅度：规则基线 / KB 校准 / LLM 预期 → 50-50 融合
# ---------------------------------------------------------------------------

def _sign(verdict: str) -> int:
    return 1 if verdict == "bullish" else (-1 if verdict == "bearish" else 0)


def rule_magnitude(event_type: str, verdict: str, materiality: dict,
                   exposure: dict) -> list:
    """自研规则幅度：经验基线 × 强度系数 × 暴露传导系数，符号取自 verdict。"""
    lo, hi = EVENT_TYPES.get(event_type, EVENT_TYPES["other"])[2]
    mid = (lo + hi) / 2.0
    intensity = 0.6 + 0.7 * (materiality.get("score", 0) / 100.0)
    factor = exposure_factor(exposure)
    s = _sign(verdict)
    if s == 0:
        return [-0.3, 0.3]
    center = mid * intensity * factor * s
    # 负方向时 center*1.4 更小，必须排序保证 [下限, 上限] 语义
    return sorted([round(center * 0.6, 2), round(center * 1.4, 2)])


def kb_magnitude(rule_range: list, kb_support: dict) -> list:
    """KB 侧幅度：规则基线经佐证强度校准（佐证弱 → 保守收窄）。

    知识库无结构化的历史事件实证幅度，故 KB 侧以校准系数参与，
    此局限在 magnitude_basis 中明示，不假装有历史实证。
    """
    f = 0.6 + 0.6 * (kb_support.get("score", 0) / 100.0)
    return [round(v * f, 2) for v in rule_range]


def normalize_llm_magnitude(raw, verdict: str) -> tuple:
    """校验 LLM 给的幅度区间：非法/越界 → 丢弃（不截断成看似合理的数字）。

    Returns: (range or None, warnings)
    """
    warns = []
    if raw is None:
        return None, warns
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None, ["star50_impact.magnitude_pct 非二元区间，已丢弃"]
    try:
        lo, hi = float(raw[0]), float(raw[1])
    except (TypeError, ValueError):
        return None, ["star50_impact.magnitude_pct 含非数值，已丢弃"]
    if lo > hi:
        lo, hi = hi, lo
        warns.append("magnitude_pct 上下限颠倒，已交换")
    if max(abs(lo), abs(hi)) > MAGNITUDE_CAP:
        return None, [f"magnitude_pct 超出 ±{MAGNITUDE_CAP}% 常识上限，已丢弃"]
    s = _sign(verdict)
    if s and (lo * s < 0 or hi * s < 0):
        warns.append("magnitude_pct 符号与 verdict 方向不一致，融合时以方向为准")
        lo, hi = abs(lo) * s, abs(hi) * s
        if lo > hi:
            lo, hi = hi, lo
    return [round(lo, 2), round(hi, 2)], warns


def _mid(r: list) -> float:
    return (r[0] + r[1]) / 2.0


def _blend(a: list, b: list, wa: float) -> list:
    """按权重混合两个区间（端点分别加权）。"""
    return [round(a[0] * wa + b[0] * (1 - wa), 2),
            round(a[1] * wa + b[1] * (1 - wa), 2)]


# ---------------------------------------------------------------------------
# 总装：重大性 → 温度 → 置信度融合
# ---------------------------------------------------------------------------

def synthesize(text: str, structured: dict, assessment: str, confidence: str, *,
               metrics: dict = None, entities: dict = None,
               kb_sources: list = None, kb_search_info: dict = None) -> dict:
    """自研评判机制总入口。

    Returns: {materiality, exposure, star50_impact, judgment_trace, confidence_fused}
    star50_impact 为 None 表示未达重大门槛（诚实：不给幅度）。
    """
    structured = structured or {}
    exposure = map_exposure(text, entities)
    event_type, matched = classify_event(text)
    # LLM 给的 event_type 优先（它读得懂语义），但必须在白名单内
    llm_event = (structured.get("event_type") or "").strip()
    if llm_event in EVENT_TYPES:
        event_type = llm_event
    materiality = score_materiality(text, metrics, entities, exposure, event_type)

    kb_support = score_kb_support(kb_sources, kb_search_info)
    rule_quality = score_rule_quality(text, metrics, structured)
    llm_conf = llm_confidence_score(confidence)
    contradiction = detect_contradiction(assessment, kb_sources)

    verdict = structured.get("verdict") or assessment or "neutral"
    raw_llm = (structured.get("star50_impact") or {}).get("magnitude_pct") \
        if isinstance(structured.get("star50_impact"), dict) else None
    l_range, mag_warns = normalize_llm_magnitude(raw_llm, verdict)

    conf_score = W_KB * kb_support["score"] + W_SELF * (
        W_RULE_IN_SELF * rule_quality["score"] + (1 - W_RULE_IN_SELF) * llm_conf)
    if contradiction:
        conf_score = max(0.0, conf_score - 20)
    # 重大新闻但 LLM 没给出可用幅度 → 结构化输出不完整，置信度下调
    if materiality["is_material"] and l_range is None:
        conf_score = max(0.0, conf_score - 10)
    conf_score = round(conf_score, 1)

    trace = {
        "weights": {"kb": W_KB, "self": W_SELF, "rule_in_self": W_RULE_IN_SELF},
        "kb": dict(kb_support, weight=W_KB),
        "rule": dict(rule_quality, weight=W_SELF * W_RULE_IN_SELF),
        "llm": {"confidence_input": confidence, "score": llm_conf,
                "weight": W_SELF * (1 - W_RULE_IN_SELF)},
        "event": {"type": event_type, "label": EVENT_TYPES.get(event_type, ("其他",))[0],
                  "matched_keywords": matched, "source": "llm" if llm_event in EVENT_TYPES else "rule"},
        "contradiction": contradiction,
        "confidence_score": conf_score,
        "confidence_fused": confidence_label(conf_score),
        "exposure": exposure,
    }

    if not materiality["is_material"]:
        trace["magnitude"] = {"skipped": True,
                              "reason": "未达重大性硬门槛，不做幅度预测"}
        return {"materiality": materiality, "exposure": exposure,
                "star50_impact": None, "judgment_trace": trace,
                "confidence_fused": confidence_label(conf_score)}

    r_range = rule_magnitude(event_type, verdict, materiality, exposure)
    k_range = kb_magnitude(r_range, kb_support)

    degraded = l_range is None
    self_range = _blend(r_range, l_range, W_RULE_IN_SELF) if l_range else r_range
    fused = _blend(k_range, self_range, W_KB)
    fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
    if fused[0] > fused[1]:
        fused = [fused[1], fused[0]]

    star = load_star50()
    verification = structured.get("verification") or {}
    llm_impact = structured.get("star50_impact") if isinstance(
        structured.get("star50_impact"), dict) else {}
    names = [m["name"] for m in exposure["members"]]
    llm_names = [n for n in (llm_impact.get("exposed_members") or []) if isinstance(n, str)]
    for n in llm_names:
        if n in star["name_map"] and n not in names:
            names.append(n)

    basis = (llm_impact.get("basis") or "").strip()
    transmission = (llm_impact.get("transmission") or "").strip()
    if not transmission:
        transmission = (f"事件「{materiality['event_label']}」→ "
                        + ("、".join(names[:4]) if names else "、".join(exposure["industries"][:3]) or "板块情绪")
                        + " → 科创50指数")

    impact = {
        "index_code": star["meta"].get("index_code", "000688.SH"),
        "index_name": star["meta"].get("index_name", "科创50"),
        "direction": verdict,
        "magnitude_pct": fused,
        "horizon_days": verification.get("horizon_days"),
        "horizon_type": verification.get("horizon_type", "trading"),
        "exposed_members": exposure["members"],
        "exposed_names": names,
        "transmission": transmission,
        "basis": basis,
        "confidence": confidence_label(conf_score),
        "degraded": degraded,
        "magnitude_basis": (
            f"经验基线×强度×暴露度（规则侧 {r_range}）经 KB 佐证校准（{k_range}），"
            f"与 LLM 预期（{l_range if l_range else '缺失，仅用规则侧'}）各半融合；"
            "非实测。成分股为本地近似清单、权重等权近似，会低估龙头真实权重"
        ),
        "membership_authoritative": exposure["membership_authoritative"],
        "weight_basis": exposure["weight_basis"],
        "warnings": mag_warns,
    }
    trace["magnitude"] = {
        "skipped": False, "rule_range": r_range, "kb_range": k_range,
        "llm_range": l_range, "self_range": self_range, "fused_range": fused,
        "intensity_factor": round(0.6 + 0.7 * (materiality["score"] / 100.0), 4),
        "exposure_factor": exposure_factor(exposure),
        "kb_factor": round(0.6 + 0.6 * (kb_support["score"] / 100.0), 4),
        "degraded": degraded, "warnings": mag_warns,
    }
    logger.info(f"[Judgment] 重大性={materiality['score']}({materiality['is_material']}) "
                f"事件={event_type} 暴露={exposure['direct_hits']}只 "
                f"幅度={fused}% 置信度={conf_score}→{confidence_label(conf_score)} "
                f"KB={kb_support['score']} 规则={rule_quality['score']} LLM={llm_conf}"
                + (" [降级:无LLM幅度]" if degraded else ""))
    return {"materiality": materiality, "exposure": exposure,
            "star50_impact": impact, "judgment_trace": trace,
            "confidence_fused": confidence_label(conf_score)}