"""规则打分：事件分类 / 重大性硬门槛 / 传导系数 / KB 佐证 / 规则质量 / 置信度映射。

只读 assets.py 的资产表与常量；不做幅度与融合（见 magnitude.py / synthesize.py）。
"""
import re

from financial_rag.shared.calibration import MATERIALITY_NON_SECTOR_OFFSET
from financial_rag.judge.judgment.assets import (
    EVENT_TYPES, MATERIALITY_THRESHOLD, _EVENT_PATTERNS, _MOOT_RE, _SECTOR_LEVEL,
    _SECTOR_WORDING_RE,
)
# 一手数据词 / 澄清语境 / 矛盾正负面词统一来自词表资产（data/dictionaries/lexicon.json）
from financial_rag.shared.lexicon import (
    CLARIFICATION_RE as _CLARIFICATION_RE,
    CONTRADICTION_NEG_RE as _CONTRADICTION_NEG_RE,
    CONTRADICTION_POS_RE as _CONTRADICTION_POS_RE,
    FIRST_HAND_RE as _FIRST_HAND_RE,
)

# 量化数据识别（金额 / 比例 / 倍数与产能，中英双语：$35.1 billion / 5 billion yuan / 30,000 wafers 等）
# 裸「万」收窄：排除「200万token / 50万台 / 30万字」等非金额单位（2026-12 拦截侧修复）
_AMOUNT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:亿元|亿美元|亿|万元|百万|千万"
    r"|万(?!\s*(?:[A-Za-z]|个|次|人|名|户|家|台|套|片|颗|件|条|字|行|步|笔|份|张|吨|米|公里|小时|天|年|月|日|周|轮|倍|度|辆|架|艘|只|页|卡|瓦)))"
    r"|[$¥￥]\s*\d+(?:\.\d+)?(?:\s*(?:billion|million|trillion|bn|mn|[BMT]))?"
    r"|\d+(?:\.\d+)?\s*(?:billion|million|trillion|bn|mn|yuan|RMB)",
    re.IGNORECASE)
# 金额换算「亿」：仅作弱硬数据分（≥1 亿 +8 / 小额 +5）——AI 行业几亿几十亿是常态，
# 金额绝对体量不代表影响权重；真正的权重信号是占比/增速等比例（见 _max_ratio_pct）
_AMOUNT_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(亿美元|亿元|亿|千万|百万|万元|万|trillion|billion|million|bn|mn|yuan|RMB|[BMT])",
    re.IGNORECASE)
_AMOUNT_UNIT_TO_YI = {
    "亿": 1.0, "亿元": 1.0, "亿美元": 1.0, "billion": 1.0, "bn": 1.0, "b": 1.0,
    "trillion": 1000.0, "t": 1000.0,
    "千万": 0.1, "百万": 0.01, "million": 0.01, "mn": 0.01, "m": 0.01,
    "万": 0.0001, "万元": 0.0001, "yuan": 0.0001, "rmb": 0.0001,
}
_RATIO_RE = re.compile(r"\d+(?:\.\d+)?\s*%|百分之\d+|\d+(?:\.\d+)?\s*percent", re.IGNORECASE)
_RATIO_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)|百分之(\d+(?:\.\d+)?)", re.IGNORECASE)

# 盘面行情句识别（2026-12 修复）：板块/概念/个股/指数当日涨跌 % 与资金流是盘面情绪，
# 不是事件本身的产业/财务量化数据，不得计入重大性量化分
# （如"光刻机概念板块以约3%的涨幅领涨"曾给 quant_score 贡献 +2 与数值型指标 +10）。
_MARKET_SUBJECT_RE = re.compile(
    r"(?:概念|板块|个股|股价|指数|股指|大盘|A股|港股|美股|沪指|深成指|创业板指|科创50|纳指|标普|道指|主力资金)")
_MARKET_SESSION_RE = re.compile(
    r"(?:盘中|盘初|早盘|午盘|午后|尾盘|收盘|开盘|截至发稿|发稿前|收报|报收)")
_MARKET_MOVE_WORD_RE = re.compile(
    r"(?:涨幅|跌幅|涨跌|涨跌幅|领涨|领跌|大涨|大跌|上涨|下跌|收涨|收跌|走高|走低|拉升|跳水|涨停|跌停|翻红|翻绿|飘红|飘绿|净流入|净流出|涨|跌)")
# 行情类指标键名（metrics 里的涨幅/股价等不算事件量化指标）
_MARKET_METRIC_KEY_RE = re.compile(
    r"(?:涨幅|跌幅|涨跌|涨跌幅|股价|收盘价|成交额|成交|换手率|振幅|主力资金)")


def _grade_information(text: str) -> dict:
    """信息分级（2026-12：行情信息不能一刀切删光，分三级给下游参考）。

    - tier1（一级·硬证据）：事件本体的产业/财务量化表述 → 计入 quant_score
    - tier2（二级·参考）：带具体数字的盘面行情句（概念/板块/股价涨跌幅、资金流等）
      → 不计硬量化分，保留作「市场情绪/是否已提前定价」的参考
    - noise_count（无效·噪音）：无具体数字的盘面情绪话（"相关概念也小幅上涨"）→ 忽略

    句子含行情涨跌词，且含行情主体词或盘面时间词 → 判为盘面行情句；
    产业量价（如"报价上调10%""合约价上涨15%"）无行情主体/盘面词，仍是一级信息。
    """
    tier1, tier2, noise_count = [], [], 0
    for sent in re.split(r"[。；;！!？?\n]", text or ""):
        sent = sent.strip()
        if not sent:
            continue
        if (_MARKET_MOVE_WORD_RE.search(sent)
                and (_MARKET_SUBJECT_RE.search(sent) or _MARKET_SESSION_RE.search(sent))):
            if re.search(r"\d", sent):
                tier2.append(sent)
            else:
                noise_count += 1
            continue
        tier1.append(sent)
    return {"tier1_text": "。".join(tier1), "tier2": tier2, "noise_count": noise_count}


def _strip_market_moves(text: str) -> str:
    """仅保留一级信息文本（兼容旧调用，等价 _grade_information(text)["tier1_text"]）。"""
    return _grade_information(text)["tier1_text"]


def _max_amount_yi(text: str) -> float:
    """文本中最大金额换算为「亿」（人民币/美元不区分，按面值）；解析不到 → 0。"""
    best = 0.0
    for m in _AMOUNT_UNIT_RE.finditer(text or ""):
        try:
            val = float(m.group(1)) * _AMOUNT_UNIT_TO_YI.get(m.group(2).lower(), 0.0)
        except (TypeError, ValueError):
            continue
        best = max(best, val)
    return best


def _max_ratio_pct(text: str) -> float:
    """文本中最大百分比数值（取绝对值，方向无关）；解析不到 → 0。"""
    best = 0.0
    for m in _RATIO_NUM_RE.finditer(text or ""):
        raw = m.group(1) or m.group(2)
        try:
            best = max(best, abs(float(raw)))
        except (TypeError, ValueError):
            continue
    return best
_MULTIPLE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:倍|纳米|nm|GW|MW|万片|万台|万套|颗|PFLOPS|TOPS"
    r"|wafers?|TFLOPS|GHz|MHz|fold|times|x)",
    re.IGNORECASE)
_NUM_RE = re.compile(r"\d")

# ---------------------------------------------------------------------------
# 事件分类与重大性硬门槛
# ---------------------------------------------------------------------------

def classify_event(text: str, title: str = None) -> tuple:
    """事件类型识别：白名单关键词加权计分，最高者胜出，无命中 → other。

    计分原则（比纯命中计数更深）：
    - 标题/导语（title 或正文前 60 字）命中 ×3——编辑提炼的要点最能代表事件性质
    - 正文命中边际递减（封顶 3）——重复刷词不代表重要，正文顺带提"订单"不该劫持分类
    """
    text = text or ""
    lead = title if title else text[:60]
    best, best_score, matched = "other", 0, []
    for etype, pattern in _EVENT_PATTERNS.items():
        hits = pattern.findall(text)
        score = 3 * len(pattern.findall(lead)) + min(len(hits), 3)
        if score > best_score:
            best, best_score, matched = etype, score, sorted(set(hits))[:6]
    return best, matched


def score_materiality(text: str, metrics: dict = None,
                      event_type: str = "other") -> dict:
    """重大性硬门槛（自研规则，不交给 LLM 主观判断，也不依赖成分股清单）。

    计分：白名单事件 +30；板块级事件 +15；行业级措辞 +10；
          量化数据最高 +30（比例为主力：≥50% +18 / ≥20% +15 / ≥5% +8 / 更小 +2；
          金额仅作弱硬数据：≥1 亿 +8 / 小额 +5；倍数/产能 +10；抽取到的数值型指标
          补足至 30）；短文 -20（仅非板块级且无量化时）；澄清 -25；未落地语境（拟议/
          草案/传闻/计划类表述）额外 -15。
    门槛：板块级事件基线 40（裸命中 30+15=45 即过）；非板块白名单事件门槛上浮 5
    分（45），单个小比例/小额或泛泛行业措辞不再够格。
    2026-12 修复：metrics 此前是死参数（收了不用），现在数值型指标真参与计分；
    非数值 value（原文片段/型号）不计分；entities 死参数已删。
    """
    text = text or ""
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

    sector_wording = bool(_SECTOR_WORDING_RE.search(text))
    if sector_wording:
        score += 10
        reasons.append("行业级措辞（行业/产业链/国产/供应链等）+10")

    # 信息分级：一级信息（事件硬数据）计量化分；二级信息（盘面行情）只作参考不计量化分
    graded = _grade_information(text)
    quant_text = graded["tier1_text"]
    quant = 0
    if _AMOUNT_RE.search(quant_text):
        amt_yi = _max_amount_yi(quant_text)
        if amt_yi >= 1.0:
            quant += 8
            reasons.append(f"含大额数字（最大约 {amt_yi:g} 亿；AI 行业金额体量普遍大，仅作弱硬数据）+8")
        else:
            quant += 5
            reasons.append("含金额数字（不足 1 亿，仅作弱硬数据）+5")
    if _RATIO_RE.search(quant_text):
        pct = _max_ratio_pct(quant_text)
        if pct >= 50:
            quant += 18
            reasons.append(f"含大比例（最高 {pct:g}% ≥50%）+18")
        elif pct >= 20:
            quant += 15
            reasons.append(f"含显著比例（最高 {pct:g}% ≥20%）+15")
        elif pct >= 5:
            quant += 8
            reasons.append(f"含小比例（最高 {pct:g}% ≥5%）+8")
        elif pct > 0:
            quant += 2
            reasons.append(f"含极小比例（最高 {pct:g}% <5%）+2")
        else:
            quant += 6
            reasons.append("含具体比例 +6")
    if _MULTIPLE_RE.search(quant_text):
        quant += 10
        reasons.append("含倍数/产能/制程等硬指标 +10")
    # 抽取到的数值型指标也算硬数据（只认纯数字 value，非数值片段不计分；行情类指标归二级参考）
    numeric_metrics = 0
    tier2_metric_keys = []
    for k, v in (metrics or {}).items():
        if _MARKET_METRIC_KEY_RE.search(str(k or "")):
            tier2_metric_keys.append(str(k))
            continue
        val = v.get("value") if isinstance(v, dict) else v
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            numeric_metrics += 1
        elif isinstance(val, str):
            try:
                float(val)
                numeric_metrics += 1
            except ValueError:
                pass
    if numeric_metrics and quant < 30:
        bonus = min(10, 30 - quant)
        quant += bonus
        reasons.append(f"抽取到 {numeric_metrics} 项数值型指标 +{bonus}")
    quant = min(30, quant)
    score += quant
    if not quant:
        reasons.append("无量化数据 +0")

    # 二级信息（盘面行情）：不计量化硬分，但保留为市场情绪/是否已提前定价的参考
    tier2_refs = graded["tier2"]
    if tier2_refs or tier2_metric_keys:
        ref = "；".join(s[:80] for s in tier2_refs[:2])
        if tier2_metric_keys:
            ref += ("；" if ref else "") + "行情类指标：" + "/".join(tier2_metric_keys[:3])
        reasons.append(
            f"含二级信息（盘面行情，仅作情绪/是否已提前定价参考，不计量化硬分）：{ref}")

    # 短快讯惩罚只在「非板块级事件 且 无量化数据」时生效：
    # "寒武纪被纳入实体清单"这类十几个字的重大节点不能被字数门槛漏掉
    if len(text.strip()) < 80 and event_type not in _SECTOR_LEVEL and not quant:
        score -= 20
        reasons.append("正文不足 80 字且无量化数据，信息量不够 -20")

    # 澄清/否认/传闻语境：事件未经证实，不能凭关键词判重大
    # （"公司澄清被制裁传闻" ≠ 制裁落地）。LLM 语义覆盖 + gate_mismatch 兜底 nuanced 翻转。
    clarification = bool(_CLARIFICATION_RE.search(text))
    if clarification and event_type != "other":
        score -= 25
        reasons.append("事件处于澄清/否认/传闻语境，未经证实 -25")

    # 未落地语境（拟议/草案/征求意见/计划类表述）：事件尚未正式落地，降级（2026-12 拦截侧修复）
    moot = bool(_MOOT_RE.search(text))
    if moot and not clarification and event_type != "other":
        score -= 15
        reasons.append("未落地语境（拟议/计划/草案/传闻等）尚未正式落地 -15")

    score = max(0, min(100, score))
    # 非板块白名单事件门槛上浮 5 分（45）：单个小比例/小额或泛泛行业措辞不再够格
    threshold = MATERIALITY_THRESHOLD + (
        MATERIALITY_NON_SECTOR_OFFSET
        if event_type not in _SECTOR_LEVEL and event_type != "other" else 0)
    is_material = event_type != "other" and score >= threshold
    if not is_material:
        reasons.append(f"未达重大门槛（{score} < {threshold}）→ 不出幅度、不建档")
    return {
        "is_material": is_material,
        "score": score,
        "threshold": threshold,
        "event_type": event_type,
        "event_label": label,
        "quant_score": quant,
        "sector_wording": sector_wording,
        "clarification": clarification,
        "moot": moot,
        "info_tiers": {
            "tier2_reference": graded["tier2"],
            "tier2_metric_keys": tier2_metric_keys,
            "noise_count": graded["noise_count"],
        },
        "reasons": reasons,
    }


def transmission_factor(event_type: str, materiality: dict) -> float:
    """事件影响面 → 传导系数（可解释、有界，不依赖成分股清单）。

    板块级事件（政策/制裁/价格战）影响整个科创板 → 满档 1.0；
    硬数据（量化分 ≥10）或行业级措辞 → 0.8（2026-12 校准：影响面超出单公司，
    旧 0.6 把重大利好压到 0.5% 量级）；其余 → 0.5。
    粗粒度分档不区分龙头与尾部公司，此局限在 magnitude_basis 明示。
    """
    if event_type in _SECTOR_LEVEL:
        return 1.0
    quant = materiality.get("quant_score", 0) or 0
    if quant >= 10 or materiality.get("sector_wording"):
        return 0.8
    return 0.5

# ---------------------------------------------------------------------------
# KB 佐证分（占最终权重 20%，零命中弃权）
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
    neg = len(_CONTRADICTION_NEG_RE.findall(joined))
    pos = len(_CONTRADICTION_POS_RE.findall(joined))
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
    # 去空白比对，与输出校验同口径：LLM 摘录多打空格/换行不算未命中
    text_nows = re.sub(r"\s+", "", text)
    verbatim = [s for s in cited
                if re.sub(r"\s+", "", s["evidence"]) in text_nows]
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
