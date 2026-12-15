"""融合总装：重大性 → 幅度 → 置信度，输出 star50_impact 与 judgment_trace。

权重硬口径（2026-12 RAG 降级）：KB 佐证 20%（零命中弃权）+ 自研/LLM 侧 80%（侧内规则与 LLM 各半）。
低置信响应（2026-12）：LLM 自评 low 且给了可用幅度 → 区间远端放宽 + LLM 侧内权重下调；
high/medium 保持旧行为（置信度融合公式不变，low 已由 llm_conf=30 自然压低）。
终局口径（2026-12）：幅度锚定终局结算窗（fermentation），规则基线经窗口系数换算为终局累计。
"""
import math
import logging

from financial_rag.services.judgment.assets import (
    EVENT_TYPES, MAGNITUDE_CAP, MATERIALITY_THRESHOLD, W_KB, W_RULE_IN_SELF,
    _SECTOR_LEVEL, load_star50,
)
from financial_rag.services.judgment.magnitude import (
    LOW_CONF_LLM_U, LOW_CONF_RULE_IN_SELF, _GRADE_MAG_FACTOR, _blend, is_low_confidence,
    kb_magnitude, normalize_llm_magnitude, region_factor, rule_magnitude,
)
from financial_rag.services.judgment.rules import (
    classify_event, confidence_label, detect_contradiction, llm_confidence_score,
    score_kb_support, score_materiality, score_rule_quality, transmission_factor,
)

logger = logging.getLogger(__name__)

# 终局窗口系数：规则基线是短期量级（5 交易日 ≈ 7 自然日），终局累计按 sqrt(终局天数/7) 换算；
# 开方而非线性，避免长窗口外推失控撞 MAGNITUDE_CAP；封顶 3.0。经验初值，非实测。
_SHORT_WINDOW_BASE_DAYS = 7.0
_WINDOW_FACTOR_CAP = 3.0
_TERMINAL_DEFAULT_DAYS = 30

# ---------------------------------------------------------------------------
# 总装：重大性 → 温度 → 置信度融合
# ---------------------------------------------------------------------------

def synthesize(text: str, structured: dict, assessment: str, confidence: str, *,
               metrics: dict = None, entities: dict = None,
               kb_sources: list = None, kb_search_info: dict = None,
               source_region: str = "") -> dict:
    """自研评判机制总入口。

    source_region：新闻来源地域 domestic/international，幅度乘地域因子
    （国内打折/国际放大）；缺省/未知 → 1.0 中性，旧调用方行为不变。

    Returns: {materiality, star50_impact, judgment_trace, confidence_fused}
    star50_impact 为 None 表示未达重大门槛（诚实：不给幅度）。
    """
    structured = structured or {}
    rule_event, matched = classify_event(text)
    event_type = rule_event
    # LLM 给的 event_type 优先（它读得懂语义），但必须在白名单内
    llm_event = (structured.get("event_type") or "").strip()
    if llm_event in EVENT_TYPES:
        event_type = llm_event

    # 前置门槛用规则分类打分（注入 prompt 的那份口径）
    rule_materiality = score_materiality(text, metrics, rule_event)
    materiality = (score_materiality(text, metrics, event_type)
                   if event_type != rule_event else rule_materiality)

    # 前后置口径一致性（2026-12 修复）：前置门槛（注入 prompt 的那份）用规则分类，
    # 后置采纳 LLM 事件类型；但前置未过门槛时，后置不得仅凭 LLM 改写事件类型翻为重大
    # （拦截侧修复 2026-12：防止低权重信息靠“换个事件类型”绕过硬门槛）。
    gate_mismatch = None
    if event_type != rule_event:
        rule_only = rule_materiality
        if rule_only["is_material"] != materiality["is_material"]:
            blocked_flip = (not rule_only["is_material"]) and materiality["is_material"]
            gate_mismatch = {
                "rule_event": rule_event, "rule_score": rule_only["score"],
                "rule_material": rule_only["is_material"],
                "final_event": event_type, "final_score": materiality["score"],
                "final_material": materiality["is_material"],
                "llm_event": llm_event,
                "blocked_flip": blocked_flip,
            }
            logger.warning(
                f"[Judgment] 重大性前后置口径不一致: 规则「{rule_event}」"
                f"{rule_only['score']}分(material={rule_only['is_material']}) → "
                f"LLM「{event_type}」{materiality['score']}分(material={materiality['is_material']})"
                + ("（前置未过门槛，后置翻重大被拦截，回退规则分类）" if blocked_flip else ""))
            if blocked_flip:
                materiality = dict(rule_only)
                materiality["reasons"] = list(rule_only.get("reasons") or []) + [
                    f"LLM 将事件类型改写为「{EVENT_TYPES.get(event_type, ('其他',))[0]}」"
                    f"（{gate_mismatch['final_score']} 分）但前置规则分类「{rule_only['event_label']}」"
                    f"未达门槛，后置不允许翻为重大"]
                event_type = rule_event

    kb_support = score_kb_support(kb_sources, kb_search_info)
    rule_quality = score_rule_quality(text, metrics, structured)
    llm_conf = llm_confidence_score(confidence)
    contradiction = detect_contradiction(assessment, kb_sources)

    verdict = structured.get("verdict") or assessment or "neutral"
    raw_llm = (structured.get("star50_impact") or {}).get("magnitude_pct") \
        if isinstance(structured.get("star50_impact"), dict) else None
    l_range, mag_warns = normalize_llm_magnitude(raw_llm, verdict)

    # 低置信响应（2026-12）：LLM 自评 low 且给了可用幅度才响应——区间远端放宽 +
    # LLM 侧内权重下调；幅度缺失时 llm_u=1 已主导，不叠加；high/medium 旧行为不变
    low_conf = is_low_confidence(confidence) and l_range is not None
    w_rule_self = LOW_CONF_RULE_IN_SELF if low_conf else W_RULE_IN_SELF

    # KB 零命中弃权：没有证据 ≠ 证据弱，零命中时不让 KB 拖低置信度/幅度
    kb_abstain = kb_support["count"] == 0
    w_kb = 0.0 if kb_abstain else W_KB
    w_self = 1.0 - w_kb
    conf_score = w_kb * kb_support["score"] + w_self * (
        W_RULE_IN_SELF * rule_quality["score"] + (1 - W_RULE_IN_SELF) * llm_conf)
    if contradiction:
        conf_score = max(0.0, conf_score - 20)
    # 重大新闻但 LLM 没给出可用幅度 → 结构化输出不完整，置信度下调
    if materiality["is_material"] and l_range is None:
        conf_score = max(0.0, conf_score - 10)
    conf_score = round(conf_score, 1)

    trace = {
        "weights": {"kb": w_kb, "self": w_self, "rule_in_self": w_rule_self,
                    "kb_abstain": kb_abstain},
        "kb": dict(kb_support, weight=w_kb),
        "rule": dict(rule_quality, weight=w_self * w_rule_self),
        "llm": {"confidence_input": confidence, "score": llm_conf,
                "weight": w_self * (1 - w_rule_self)},
        "event": {"type": event_type, "label": EVENT_TYPES.get(event_type, ("其他",))[0],
                  "matched_keywords": matched,
                  "source": "llm" if llm_event in EVENT_TYPES and event_type == llm_event else "rule",
                  "rule_type": rule_event, "clarification": materiality.get("clarification", False)},
        "gate_mismatch": gate_mismatch,
        "contradiction": contradiction,
        "confidence_score": conf_score,
        "confidence_fused": confidence_label(conf_score),
        "transmission_factor": transmission_factor(event_type, materiality),
    }

    if not materiality["is_material"]:
        trace["magnitude"] = {"skipped": True,
                              "reason": "未达重大性硬门槛，不做幅度预测"}
        return {"materiality": materiality,
                "star50_impact": None, "judgment_trace": trace,
                "confidence_fused": confidence_label(conf_score)}

    # 不确定度（0~1）：重大性裕度小 + 无硬数据 + LLM 缺幅度或自评低置信 → 区间诚实放宽
    # KB 佐证弱由 kb_magnitude 单独校准，不在此重复计入
    threshold = materiality.get("threshold", MATERIALITY_THRESHOLD)
    margin_u = 1 - max(0.0, min(1.0, (materiality["score"] - threshold) / 40.0))
    quant_u = 1 - min(1.0, (materiality.get("quant_score", 0) or 0) / 30.0)
    llm_u = 1.0 if l_range is None else (LOW_CONF_LLM_U if low_conf else 0.0)
    uncertainty = round(0.5 * margin_u + 0.2 * quant_u + 0.3 * llm_u, 3)

    grade = structured.get("verdict_grade") or ""
    grade_factor = _GRADE_MAG_FACTOR.get(grade, 1.0)
    # 终局结算窗：幅度锚定到 fermentation 截止日（预测与裁决的主口径）
    terminal = structured.get("fermentation") if isinstance(structured.get("fermentation"), dict) else {}
    try:
        terminal_days = int(terminal.get("horizon_days") or _TERMINAL_DEFAULT_DAYS)
    except (TypeError, ValueError):
        terminal_days = _TERMINAL_DEFAULT_DAYS
    terminal_days = max(1, terminal_days)
    window_factor = round(
        min(_WINDOW_FACTOR_CAP, math.sqrt(terminal_days / _SHORT_WINDOW_BASE_DAYS)), 3)
    r_range = rule_magnitude(event_type, verdict, materiality, uncertainty, grade=grade,
                             window_factor=window_factor)
    k_range = kb_magnitude(r_range, kb_support)

    degraded = l_range is None
    self_range = _blend(r_range, l_range, w_rule_self) if l_range else r_range
    fused = _blend(k_range, self_range, w_kb)
    # 地域因子（2026-12）：乘在融合后区间上，规则侧与 LLM 侧统一缩放；
    # 国内 0.9 / 国际 1.1 / 未标注 1.0；国内利好降级 0.75（历史回放实证）
    rf = region_factor(source_region, verdict)
    fused = [round(v * rf, 2) for v in fused]
    fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
    if fused[0] > fused[1]:
        fused = [fused[1], fused[0]]

    star = load_star50()
    llm_impact = structured.get("star50_impact") if isinstance(
        structured.get("star50_impact"), dict) else {}

    basis = (llm_impact.get("basis") or "").strip()
    transmission = (llm_impact.get("transmission") or "").strip()
    if not transmission:
        scope = ("科创板整体" if event_type in _SECTOR_LEVEL
                 else "相关产业链" if materiality.get("sector_wording")
                 else "板块情绪")
        transmission = f"事件「{materiality['event_label']}」→ {scope} → 科创50指数"

    impact = {
        "index_code": star["meta"].get("index_code", "000688.SH"),
        "index_name": star["meta"].get("index_name", "科创50"),
        "direction": verdict,
        "magnitude_pct": fused,
        "horizon_days": terminal_days,
        "horizon_type": "calendar",
        "transmission": transmission,
        "basis": basis,
        "confidence": confidence_label(conf_score),
        "degraded": degraded,
        "magnitude_basis": (
            f"经验基线×强度×影响面分档×grade乘数({grade_factor})（规则侧 {r_range}）经 KB 佐证校准（{k_range}），"
            f"与 LLM 预期（{l_range if l_range else '缺失，仅用规则侧'}）按 {w_kb:.0%}/{w_self:.0%} 融合"
            + ("（KB 零命中弃权：不校准、不占权重）" if kb_abstain else "")
            + (f"（LLM 自评低置信：侧内权重降至 {1 - w_rule_self:.0%}，没把握少占话语权）" if low_conf else "") + "；"
            f"方向性区间非对称：下限承诺方向、上限随不确定度放宽（u={uncertainty}：重大性裕度/硬数据/LLM 幅度缺失或低置信）；"
            f"终局累计口径：短期规则基线 × 窗口系数 {window_factor}"
            f"（sqrt(终局 {terminal_days} 自然日/{_SHORT_WINDOW_BASE_DAYS:g})，封顶 {_WINDOW_FACTOR_CAP:g}；经验设定、非实测）；"
            + (f"地域因子 {rf}（来源 {source_region}"
               + ("·国内利好降级" if (source_region or "").strip().lower() == "domestic" and verdict == "bullish" else "")
               + "：国内打折/国际放大，经验初值、待分地域战绩校准）；"
               if rf != 1.0 else "")
            + "非实测。不做个股映射，传导按事件影响面粗粒度分档，不区分龙头与尾部公司"
        ),
        "warnings": mag_warns,
    }
    trace["magnitude"] = {
        "skipped": False, "rule_range": r_range, "kb_range": k_range,
        "llm_range": l_range, "self_range": self_range, "fused_range": fused,
        "intensity_factor": round(0.6 + 0.7 * (materiality["score"] / 100.0), 4),
        "grade_factor": grade_factor,
        "window_factor": window_factor,
        "terminal_days": terminal_days,
        "region_factor": rf,
        "source_region": (source_region or "unlabeled"),
        "transmission_factor": transmission_factor(event_type, materiality),
        "kb_factor": round(0.6 + 0.6 * (kb_support["score"] / 100.0), 4),
        "uncertainty": uncertainty,
        "low_conf_adjusted": low_conf,
        "degraded": degraded, "warnings": mag_warns,
    }
    logger.info(f"[Judgment] 重大性={materiality['score']}({materiality['is_material']}) "
                f"事件={event_type} 传导={transmission_factor(event_type, materiality)} "
                f"幅度={fused}% 置信度={conf_score}→{confidence_label(conf_score)} "
                f"KB={kb_support['score']} 规则={rule_quality['score']} LLM={llm_conf}"
                + (" [降级:无LLM幅度]" if degraded else ""))
    return {"materiality": materiality,
            "star50_impact": impact, "judgment_trace": trace,
            "confidence_fused": confidence_label(conf_score)}
