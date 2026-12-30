"""融合总装：重大性 → 幅度 → 置信度，输出 star50_impact 与 judgment_trace。

重大性判决策略（2026-12 用户拍板「堵不如疏」彻底拆墙）：
- llm_primary（默认主链路）：分类/语境/影响面/幅度强度全交 LLM 语义字段，
  materiality_view（is_material / confidence / impact_scope / basis / key_terms / key_numbers）
  即最终判断，词表与规则分不参与；无视图时诚实降级为非重大（不做幅度），不猜。
- rule_only（仅无 LLM 离线降级）：门槛只认规则词表分类打分，LLM 视图仅留痕。
权重硬口径（2026-12 RAG 降级）：KB 佐证 20%（零命中弃权）+ 自研/LLM 侧 80%（侧内规则与 LLM 各半）。
低置信响应（2026-12）：LLM 自评 low 且给了可用幅度 → 区间远端放宽 + LLM 侧内权重下调；
high/medium 保持旧行为（置信度融合公式不变，low 已由 llm_conf=30 自然压低）。
终局口径（2026-12）：幅度锚定终局结算窗（fermentation），规则基线经窗口系数换算为终局累计。
"""
import math
import logging

from financial_rag.shared.calibration import (
    MAGNITUDE_SAMPLE_DISAGREE_U, MARKET_TERM_OPPOSING_CAP_RATIO,
    MATERIALITY_CONF_SCORE, MATERIALITY_CONF_UNCERTAINTY,
    SHORT_WINDOW_BASE_DAYS, TERMINAL_DEFAULT_DAYS, WINDOW_FACTOR_CAP,
    normalize_materiality_policy,
)
from financial_rag.judge.judgment.assets import (
    EVENT_TYPES, MAGNITUDE_CAP, MATERIALITY_THRESHOLD, W_KB, W_RULE_IN_SELF,
    _SECTOR_LEVEL, load_star50,
)
from financial_rag.judge.judgment.magnitude import (
    LOW_CONF_LLM_U, LOW_CONF_RULE_IN_SELF, _GRADE_MAG_FACTOR, _blend, is_low_confidence,
    kb_magnitude, market_term, normalize_llm_magnitude, region_factor, rule_magnitude,
    turnover_factor,
)
from financial_rag.judge.judgment.rules import (
    classify_event, confidence_label, detect_contradiction, llm_confidence_score,
    score_kb_support, score_materiality, score_rule_quality, transmission_factor,
)

logger = logging.getLogger(__name__)

# 终局窗口系数：规则基线是短期量级（5 交易日 ≈ 7 自然日），终局累计按 sqrt(终局天数/7) 换算；
# 开方而非线性，避免长窗口外推失控撞 MAGNITUDE_CAP；封顶 3.0。经验初值，非实测。
# 数值口径统一收拢到 calibration.py（保留旧别名，行为零变化）。
_SHORT_WINDOW_BASE_DAYS = SHORT_WINDOW_BASE_DAYS
_WINDOW_FACTOR_CAP = WINDOW_FACTOR_CAP
_TERMINAL_DEFAULT_DAYS = TERMINAL_DEFAULT_DAYS

# ---------------------------------------------------------------------------
# 重大性决策：LLM 独立语义视图规范化（llm_primary） / 规则离线降级（rule_only）
# ---------------------------------------------------------------------------

_MATERIALITY_VIEW_CONF = {"high", "medium", "low"}

# 信息时效/来源信号折扣（2026-12 反提线木偶）：传播强度不等于事实强度——
# 旧闻重炒/传闻/匿名信源对事件项 α 与置信度打折，折扣显式写进 basis 与 trace（可观测可调）；
# 2026-12 存货择时投放式对冲（用户澄清语义）：把早已掌握的利好存货压在重大利空时放出对冲、
# 或市场长期低迷时放出托市（hedge_level）→ 单条利好信号同样打折，不翻转方向
_FRESHNESS_DISCOUNT = {"recycled": (0.6, "旧闻重炒"), "rumor": (0.5, "传闻未证实")}
_SOURCE_DISCOUNT = {"anonymous": (0.6, "匿名/未具名信源")}
_CLAIM_DISCOUNT = {"rumor": (0.6, "待证实传闻")}
_HEDGE_DISCOUNT = {"mild": (0.85, "疑似对冲式投放"), "strong": (0.6, "明显对冲式投放")}
_SIGNAL_DISCOUNT_FLOOR = 0.3


def _signal_discount(news_meta) -> tuple:
    """按 news_meta 算信号折扣 (factor, parts)：缺字段/unknown → (1.0, [])。"""
    if not isinstance(news_meta, dict) or not news_meta:
        return 1.0, []
    raw, parts = 1.0, []
    for val, table in ((news_meta.get("freshness"), _FRESHNESS_DISCOUNT),
                       (news_meta.get("source_grade"), _SOURCE_DISCOUNT),
                       (news_meta.get("claim_type"), _CLAIM_DISCOUNT),
                       (news_meta.get("hedge_level"), _HEDGE_DISCOUNT)):
        hit = table.get(val) if isinstance(val, str) else None
        if hit:
            k, label = hit
            raw *= k
            parts.append((label, k))
    if not parts:
        return 1.0, []
    return max(_SIGNAL_DISCOUNT_FLOOR, round(raw, 3)), parts


def normalize_materiality_view(raw) -> dict:
    """规范化 LLM 独立重大性判断视图 materiality_view（全软错：非法/缺失 → None）。

    合法结构：{"is_material": bool, "confidence": high/medium/low, "impact_scope": sector/industry/company,
               "basis": str, "key_terms": [{term,kind,why}], "key_numbers": [{value,why}]}
    basis 截断到 200 字，key_terms/key_numbers 各最多 4 条（LLM 自己挑的关键实体/数字，
    程序只校形态不评判内容；缺失视为空列表，兼容旧输出与 free-text 降级）。
    impact_scope 是影响面语义字段（sector=科创板整体/产业链、industry=细分赛道供需、company=单一公司），
    缺失/非法 → unknown（传导按 company 档，不猜）。
    """
    if not isinstance(raw, dict) or not raw:
        return None
    is_mat = raw.get("is_material")
    if not isinstance(is_mat, bool):
        return None
    conf_raw = raw.get("confidence")
    conf = conf_raw.strip().lower() if isinstance(conf_raw, str) else ""
    if conf not in _MATERIALITY_VIEW_CONF:
        return None
    basis = raw.get("basis")
    basis = basis.strip()[:200] if isinstance(basis, str) else ""
    scope_raw = raw.get("impact_scope")
    scope = scope_raw.strip().lower() if isinstance(scope_raw, str) else ""
    if scope not in _IMPACT_SCOPE_ENUM:
        scope = "unknown"
    return {"is_material": is_mat, "confidence": conf, "impact_scope": scope, "basis": basis,
            "key_terms": _norm_key_terms(raw.get("key_terms")),
            "key_numbers": _norm_key_numbers(raw.get("key_numbers"))}


_TERM_KIND_ENUM = {"company", "industry", "policy", "tech", "other"}
_IMPACT_SCOPE_ENUM = {"sector", "industry", "company"}


def _norm_key_terms(raw) -> list:
    """规范化 key_terms（LLM 挑的关键实体/词汇：term ≤40字、kind 枚举、why ≤120字，上限4）。"""
    out = []
    if not isinstance(raw, list):
        return out
    for it in raw:
        if not isinstance(it, dict):
            continue
        term = it.get("term")
        term = term.strip()[:40] if isinstance(term, str) else ""
        if not term:
            continue
        kind = it.get("kind")
        kind = kind.strip().lower() if isinstance(kind, str) else ""
        if kind not in _TERM_KIND_ENUM:
            kind = "other"
        why = it.get("why")
        why = why.strip()[:120] if isinstance(why, str) else ""
        out.append({"term": term, "kind": kind, "why": why})
        if len(out) >= 4:
            break
    return out


def _norm_key_numbers(raw) -> list:
    """规范化 key_numbers（LLM 挑的关键数字：value 逐字字符串 ≤40字、why ≤120字，上限4）。"""
    out = []
    if not isinstance(raw, list):
        return out
    for it in raw:
        if not isinstance(it, dict):
            continue
        v = it.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            # 5.0 → "5"：避免原文只有 "5" 时逐字核验误丢
            v = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        v = v.strip()[:40] if isinstance(v, str) else ""
        if not v:
            continue
        why = it.get("why")
        why = why.strip()[:120] if isinstance(why, str) else ""
        out.append({"value": v, "why": why})
        if len(out) >= 4:
            break
    return out


def _view_elements_note(view: dict) -> str:
    """LLM 独立视图挑出的关键要素摘要（附进决策 note/trace 留痕对照）。"""
    parts = []
    terms = [t["term"] for t in (view.get("key_terms") or []) if t.get("term")]
    nums = [n["value"] for n in (view.get("key_numbers") or []) if n.get("value")]
    if terms:
        parts.append("关键要素：" + "、".join(terms))
    if nums:
        parts.append("关键数字：" + "、".join(nums))
    return ("；" + "；".join(parts)) if parts else ""


def _reference_impact(verdict: str, event_type: str, materiality: dict, uncertainty: float, *,
                      grade: str = "", window_factor: float = 1.0, source_region: str = "",
                      market_turnover: dict = None, sig_factor: float = 1.0):
    """非重大但方向明确（bullish/bearish）→ 规则侧弱幅度参考（中间档，2026-12 用户拍板）。

    与正式 star50_impact 的关系：复用同一套规则基线管线（强度×传导×grade×窗口系数 →
    地域因子 → 低量折扣 → 信号折扣），不做 KB/LLM 融合、不叠市场项 g——口径是「事件项 α
    的规则侧轻量参考」，仅供阅读（不建档、不入台账、不参与复盘统计）。
    verdict 中性/缺失 → None（无方向承诺，不给区间）。
    """
    if verdict not in ("bullish", "bearish"):
        return None
    r = rule_magnitude(event_type, verdict, materiality, uncertainty,
                       grade=grade, window_factor=window_factor)
    rf = region_factor(source_region, verdict)
    r = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, round(v * rf, 2))) for v in r]
    if r[0] > r[1]:
        r = [r[1], r[0]]
    tf = turnover_factor(market_turnover)
    if tf != 1.0:
        r = [round(v * tf, 2) for v in r]
        if r[0] > r[1]:
            r = [r[1], r[0]]
    if sig_factor != 1.0:
        r = [round(v * sig_factor, 2) for v in r]
        if r[0] > r[1]:
            r = [r[1], r[0]]
    return {
        "direction": verdict,
        "grade": grade or "",
        "magnitude_pct": r,
        "label": "非重大 · 弱幅度参考",
        "note": ("非重大信息，不建档、不入台账、不参与复盘统计，仅供参考；"
                 "规则侧轻量估算（强度×传导×grade×窗口系数×地域/低量/信号折扣），"
                 "未做 LLM 融合、未叠市场项 g，非正式预测"),
    }


def _cap_opposing_market_term(g: float, verdict: str, alpha_range: list) -> tuple:
    """方向保护（2026-12）：反向市场项封顶——反向 g 最多吃掉事件项近端（方向承诺侧）的
    MARKET_TERM_OPPOSING_CAP_RATIO，保证总区间不翻向（bullish 下限恒正 / bearish 上限恒负）。

    同向（g 与 verdict 同号）/ 中性 / g=0 / 区间非法 → 原样返回 (g, False) 不封顶；
    近端取 alpha 的近零端（bullish=下限 / bearish=上限），封顶值向下截断（宁少不多，
    避免四舍五入把近端吃穿）。返回 (applied_g, capped_bool)。
    """
    s = 1 if verdict == "bullish" else (-1 if verdict == "bearish" else 0)
    if not s or not g or g * s >= 0:
        return g, False
    if not isinstance(alpha_range, (list, tuple)) or len(alpha_range) != 2:
        return g, False
    try:
        near = abs(float(alpha_range[0] if s > 0 else alpha_range[1]))
    except (TypeError, ValueError):
        return g, False
    if near <= 0:
        return g, False
    cap_abs = math.floor(near * MARKET_TERM_OPPOSING_CAP_RATIO * 100) / 100.0
    if abs(g) <= cap_abs:
        return g, False
    return round(math.copysign(cap_abs, g), 2), True


# ---------------------------------------------------------------------------
# 总装：重大性 → 温度 → 置信度融合
# ---------------------------------------------------------------------------

def synthesize(text: str, structured: dict, assessment: str, confidence: str, *,
               metrics: dict = None, entities: dict = None,
               kb_sources: list = None, kb_search_info: dict = None,
               source_region: str = "", policy: str = None,
               market_regime: dict = None, market_turnover: dict = None) -> dict:
    """自研评判机制总入口。

    source_region：新闻来源地域 domestic/international，幅度乘地域因子
    （国内打折/国际放大）；缺省/未知 → 1.0 中性，旧调用方行为不变。
    policy：重大性判决策略 rule_only / llm_primary；缺省走 calibration 默认
    （MATERIALITY_POLICY，默认 llm_primary 纯语义主导）；未知值回落默认。
    rule_only 仅用于无 LLM 离线降级（词表仅此路径使用）。
    market_regime：建档时行情分档快照（market.market_regime() dict，或档位字符串）；
    幅度可归因分解的市场项 g = clip(coef × 近20交易日涨跌%, ±cap)，与事件项 α 相加；
    缺省/数据不足 → g=0（旧行为逐字节不变）。
    market_turnover：market.market_turnover_state() 快照；长期低量（sustained_low）时
    乘低量环境折扣（利好利空对称下调事件项 α）；缺省/数据不足/mock → 1.0 旧行为不变。

    Returns: {materiality, star50_impact, judgment_trace, confidence_fused}
    star50_impact 为 None 表示未达重大门槛（诚实：不给幅度）。
    """
    structured = structured or {}
    policy = normalize_materiality_policy(policy)

    # LLM 独立重大性视图（主链路核心输入，全软错）：缺失/非法 → None（诚实降级，不猜）
    materiality_view = normalize_materiality_view(structured.get("materiality_view"))
    llm_event = (structured.get("event_type") or "").strip()
    llm_event_valid = llm_event in EVENT_TYPES

    rule_event, matched = None, []
    rule_materiality, event_materiality = None, None
    rule_mat, event_mat = False, False
    decision_reason = ""
    decision_source = "rule"
    blocked_up_flip = False

    if policy == "rule_only":
        # 无 LLM 离线降级：门槛只认规则词表分类打分（词表仅此路径使用）
        rule_event, matched = classify_event(text)
        event_type = llm_event if llm_event_valid else rule_event
        rule_materiality = score_materiality(text, metrics, rule_event)
        event_materiality = (score_materiality(text, metrics, event_type)
                             if event_type != rule_event else rule_materiality)
        rule_mat = bool(rule_materiality["is_material"])
        event_mat = bool(event_materiality["is_material"])
        llm_label = EVENT_TYPES.get(llm_event, ("其他",))[0] if llm_event_valid else llm_event
        if not rule_mat and event_mat:
            blocked_up_flip = True
            materiality = dict(rule_materiality)
            extra = (f"LLM 将事件类型改写为「{llm_label}」（{event_materiality['score']} 分）"
                     f"但 rule_only 策略只认规则门槛（「{rule_materiality['event_label']}」"
                     f"{rule_materiality['score']} 分未达门槛），拦截")
            materiality["reasons"] = list(rule_materiality.get("reasons") or []) + [extra]
            materiality["decided_by"] = "rule"
            event_type = rule_event
            decision_reason = extra
        elif rule_mat and not event_mat:
            materiality = dict(rule_materiality)
            extra = (f"rule_only 策略只认规则门槛：LLM 将事件类型改写为「{llm_label}」"
                     f"（{event_materiality['score']} 分，未达门槛）仅留痕，不翻案")
            materiality["reasons"] = list(rule_materiality.get("reasons") or []) + [extra]
            materiality["decided_by"] = "rule"
            event_type = rule_event
            decision_reason = extra
        else:
            materiality = dict(event_materiality)
            materiality["decided_by"] = "rule"
            decision_reason = ("规则与 LLM 独立视图一致判重大" if rule_mat
                               else "规则判未达门槛")
        if materiality_view is not None and materiality_view["is_material"] != rule_mat:
            extra = (f"rule_only 策略：LLM 独立视图判"
                     f"{'重大' if materiality_view['is_material'] else '未达门槛'}"
                     f"（confidence={materiality_view['confidence']}）仅留痕，不翻案")
            materiality["reasons"] = list(materiality.get("reasons") or []) + [extra]
            decision_reason = f"{decision_reason}；{extra}" if decision_reason else extra
    else:
        # llm_primary（主链路）：分类/语境/影响面/重大性全交 LLM 语义字段，词表不参与
        event_type = llm_event if llm_event_valid else "other"
        label = EVENT_TYPES.get(event_type, ("其他",))[0]
        if materiality_view is None:
            decision_source = "llm_missing_view"
            decision_reason = ("LLM 未给出独立重大性视图 materiality_view（缺失/非法），"
                               "不做重大性放行（诚实降级：无幅度）")
            materiality = {
                "is_material": False,
                "event_type": event_type,
                "event_label": label,
                "confidence": "low",
                "basis": "",
                "impact_scope": "unknown",
                "key_terms": [],
                "key_numbers": [],
                "intensity_score": 0,
                "decided_by": "llm_primary",
                "reasons": [decision_reason],
            }
        else:
            decision_source = "llm_primary"
            conf = materiality_view["confidence"]
            basis = materiality_view["basis"] or "未给依据"
            is_mat = bool(materiality_view["is_material"])
            prefix = "LLM 主导策略判重大" if is_mat else "LLM 主导策略判未达重大门槛"
            note = f"{prefix}（confidence={conf}）：{basis}{_view_elements_note(materiality_view)}"
            materiality = {
                "is_material": is_mat,
                "event_type": event_type,
                "event_label": label,
                "confidence": conf,
                "basis": materiality_view["basis"],
                "impact_scope": materiality_view["impact_scope"],
                "key_terms": materiality_view["key_terms"],
                "key_numbers": materiality_view["key_numbers"],
                "intensity_score": MATERIALITY_CONF_SCORE.get(conf, 60),
                "decided_by": "llm_primary",
                "reasons": [note],
            }
            decision_reason = (f"llm_primary：采用 LLM 独立视图判"
                               f"{'重大' if is_mat else '未达门槛'}（confidence={conf}）")

    # 前后置口径不一致（兼容字段）：仅 rule_only 路径可能产生；llm_primary 恒 None（无规则对照）
    gate_mismatch = None
    if policy == "rule_only" and llm_event_valid and llm_event != rule_event and rule_mat != event_mat:
        gate_mismatch = {
            "rule_event": rule_event, "rule_score": rule_materiality["score"],
            "rule_material": rule_mat,
            "final_event": event_type, "final_score": materiality["score"],
            "final_material": materiality["is_material"],
            "llm_event": llm_event, "llm_event_score": event_materiality["score"],
            "llm_event_material": event_mat,
            "blocked_flip": blocked_up_flip,
        }
        if blocked_up_flip:
            gate_mismatch["resolution"] = "blocked"
        elif (rule_mat and not event_mat and event_type == rule_event
              and materiality.get("is_material") == rule_mat):
            gate_mismatch["resolution"] = "rule_floor"
        else:
            gate_mismatch["resolution"] = "llm_adopted"
        logger.warning(
            f"[Judgment] 重大性前后置口径不一致(policy={policy}): 规则「{rule_event}」"
            f"{rule_materiality['score']}分(material={rule_mat}) ↔ LLM「{llm_event}」"
            f"{event_materiality['score']}分(material={event_mat}) → "
            f"source={decision_source} resolution={gate_mismatch['resolution']}"
            f" blocked={blocked_up_flip} | {decision_reason}")

    if policy == "rule_only":
        decision = {
            "policy": policy,
            "source": decision_source,
            "reason": decision_reason,
            "flipped": materiality["is_material"] != rule_mat,
            "flip_direction": ("up" if (materiality["is_material"] and not rule_mat)
                               else "down" if (rule_mat and not materiality["is_material"]) else None),
            "llm_disagrees": bool(materiality_view is not None
                                  and materiality_view["is_material"] != rule_mat),
            "rule": {"event_type": rule_event, "score": rule_materiality["score"],
                     "threshold": rule_materiality["threshold"], "is_material": rule_mat},
            "llm": {"event_type": llm_event if llm_event_valid else None,
                    "view": materiality_view},
            "final": {"event_type": event_type, "score": materiality["score"],
                      "threshold": materiality["threshold"],
                      "is_material": materiality["is_material"]},
        }
    else:
        decision = {
            "policy": policy,
            "source": decision_source,
            "reason": decision_reason,
            "llm": {"event_type": llm_event if llm_event_valid else None,
                    "view": materiality_view},
            "final": {"event_type": event_type,
                      "is_material": materiality["is_material"],
                      "impact_scope": materiality.get("impact_scope")},
        }

    kb_support = score_kb_support(kb_sources, kb_search_info)
    rule_quality = score_rule_quality(text, metrics, structured)
    llm_conf = llm_confidence_score(confidence)
    contradiction = detect_contradiction(assessment, kb_sources)

    verdict = structured.get("verdict") or assessment or "neutral"
    raw_llm = (structured.get("star50_impact") or {}).get("magnitude_pct") \
        if isinstance(structured.get("star50_impact"), dict) else None
    l_range, mag_warns = normalize_llm_magnitude(raw_llm, verdict)
    # 多次取样聚合 meta（2026-12）：n≥2 → 幅度为多样本中位数；分歧大 → 远端不确定度上调
    sampling = (structured.get("star50_impact") or {}).get("magnitude_sampling") \
        if isinstance(structured.get("star50_impact"), dict) else None
    if not isinstance(sampling, dict):
        sampling = None
    high_disagreement = bool(sampling and sampling.get("high_disagreement"))
    # 信息时效/来源信号折扣（2026-12）：旧闻重炒/传闻/匿名信源 → 事件项幅度与置信度打折；
    # 缺 news_meta → 1.0 旧行为不变
    news_meta = structured.get("news_meta") if isinstance(structured.get("news_meta"), dict) else None
    sig_factor, sig_parts = _signal_discount(news_meta)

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
    # 旧闻重炒/传闻/匿名信源 → 置信度按折扣同向下调（传播强度不等于事实强度）
    if sig_factor != 1.0:
        conf_score = max(0.0, conf_score - (1.0 - sig_factor) * 40.0)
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
                  "source": (("llm" if llm_event_valid and event_type == llm_event else "rule")
                             if policy == "rule_only" else "llm"),
                  "rule_type": rule_event, "clarification": materiality.get("clarification", False)},
        "gate_mismatch": gate_mismatch,
        "decision": decision,
        "contradiction": contradiction,
        "confidence_score": conf_score,
        "confidence_fused": confidence_label(conf_score),
        "transmission_factor": transmission_factor(event_type, materiality),
        "news_meta": news_meta,
        "signal_discount": sig_factor,
        "signal_discount_parts": [{"label": lb, "factor": k} for lb, k in sig_parts],
    }

    # 不确定度（0~1）：重大性置信度低 + 无硬数据 + LLM 缺幅度或自评低置信 → 区间诚实放宽
    # KB 佐证弱由 kb_magnitude 单独校准，不在此重复计入
    if policy == "rule_only":
        threshold = materiality.get("threshold", MATERIALITY_THRESHOLD)
        margin_u = 1 - max(0.0, min(1.0, (materiality["score"] - threshold) / 40.0))
        quant_u = 1 - min(1.0, (materiality.get("quant_score", 0) or 0) / 30.0)
    else:
        # 语义口径：置信度越低越不确定；LLM 未挑出关键数字 → 视为无硬数据支撑
        margin_u = MATERIALITY_CONF_UNCERTAINTY.get(materiality.get("confidence"), 0.5)
        quant_u = 0.0 if materiality.get("key_numbers") else 1.0
    llm_u = 1.0 if l_range is None else (LOW_CONF_LLM_U if low_conf else 0.0)
    # 多次取样分歧大（2026-12）：与低置信同机制远端放宽（近端 0.65c 不动）
    if high_disagreement and l_range is not None:
        llm_u = max(llm_u, MAGNITUDE_SAMPLE_DISAGREE_U)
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

    if not materiality["is_material"]:
        # 中间档弱参考（2026-12 用户拍板）：非重大但方向明确 → 仍给规则侧弱幅度参考，
        # 不整卡空白；口径「非重大·不建档不入台账·仅供参考」。star50_impact 仍为 None、
        # skipped 仍为 True（正式幅度契约不变，不入台账）。
        reference_impact = _reference_impact(
            verdict, event_type, materiality, uncertainty,
            grade=grade, window_factor=window_factor,
            source_region=source_region, market_turnover=market_turnover,
            sig_factor=sig_factor)
        trace["magnitude"] = {
            "skipped": True,
            "reason": ("未达重大性硬门槛，不做幅度预测" if policy == "rule_only"
                       else "LLM 未放行重大性（无独立视图或判未达重大），不做幅度预测"),
        }
        if reference_impact is not None:
            trace["magnitude"]["reference"] = reference_impact
        return {"materiality": materiality,
                "star50_impact": None, "judgment_trace": trace,
                "reference_impact": reference_impact,
                "confidence_fused": confidence_label(conf_score)}

    r_range = rule_magnitude(event_type, verdict, materiality, uncertainty, grade=grade,
                             window_factor=window_factor)
    k_range = kb_magnitude(r_range, kb_support)

    degraded = l_range is None
    self_range = _blend(r_range, l_range, w_rule_self) if l_range else r_range
    fused = _blend(k_range, self_range, w_kb)
    # 缩放链逐步快照（单一真相源）：沙盘/报告直接消费，不再另写一份缩放复算
    scale_chain = [{"key": "fused", "factor": None, "range": list(fused)}]
    # 地域因子（2026-12）：乘在融合后区间上，规则侧与 LLM 侧统一缩放；
    # 国内 0.8（新闻滞后已消耗 + 媒体放大，12-23 加码）/ 国际 1.1 / 未标注 1.0；
    # 国内利好再降级 0.65（历史回放实证 + 宣传侧放大）
    rf = region_factor(source_region, verdict)
    fused = [round(v * rf, 2) for v in fused]
    fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
    if fused[0] > fused[1]:
        fused = [fused[1], fused[0]]
    scale_chain.append({"key": "region", "factor": rf, "range": list(fused)})
    # 长期低量环境折扣（2026-12-23 用户拍板）：乘在地域因子之后、信号折扣之前——只打事件项 α，
    # 利好利空对称下调；市场 beta 不因低量缩放；缺席/数据不足/mock → 1.0 旧行为不变
    tf = turnover_factor(market_turnover)
    if tf != 1.0:
        fused = [round(v * tf, 2) for v in fused]
        if fused[0] > fused[1]:
            fused = [fused[1], fused[0]]
    scale_chain.append({"key": "turnover", "factor": tf, "range": list(fused)})
    # 信号折扣（2026-12）：乘在地域因子之后、市场项 g 之前——只打事件项 α，
    # 市场 beta 不因消息陈旧而缩放；旧闻重炒 0.6 / 传闻 0.5 / 匿名信源 0.6，乘积下限 0.3
    if sig_factor != 1.0:
        fused = [round(v * sig_factor, 2) for v in fused]
        if fused[0] > fused[1]:
            fused = [fused[1], fused[0]]
    scale_chain.append({"key": "signals", "factor": sig_factor, "range": list(fused)})

    # 幅度可归因分解（2026-12）：事件项 α（上面融合结果）+ 市场项 g（建档时行情档位），
    # 加法而非乘法：不同来源各占一项，残差可观测、系数可被台账分桶校准；
    # 与超额裁决口径对齐——裁决侧超额取事件项 α 对照，总幅度含市场项 g。
    # 方向保护（2026-12）：g 与 verdict 相反时封顶（见 _cap_opposing_market_term）——
    # bullish 下限恒正 / bearish 上限恒负，总区间不翻向（跌市里利好不再被拉成负幅度）；
    # 同向 / 中性不封顶，缺省/行情不足（mock/unknown）→ g=0，旧行为逐字节不变。
    alpha_range = list(fused)
    mkt = market_term(market_regime)
    g = mkt["pct"]
    g_applied, g_capped = _cap_opposing_market_term(g, verdict, alpha_range)
    if g_applied:
        fused = [round(v + g_applied, 2) for v in fused]
        fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
        if fused[0] > fused[1]:
            fused = [fused[1], fused[0]]
    if mkt["available"]:
        if g_capped:
            mkt_note = (
                f"可归因分解：事件项 α {alpha_range} + 市场项 g {g:+.2f}%"
                f"（与研判方向相反 → 方向保护封顶为 {g_applied:+.2f}%：反向 g 最多吃掉事件项"
                f"近端方向承诺的 {MARKET_TERM_OPPOSING_CAP_RATIO:.0%}，总区间不翻向；"
                f"行情档位 {mkt['regime']}，近 20 交易日 {mkt['change_pct']:+.2f}%"
                f" × 系数 {mkt['coefficient']:g} 截 ±{mkt['cap_pct']:g}%）= 合计 {fused}；"
                "加法分解（非乘法），经验初值、非实测，待台账 by_regime 分桶战绩校准；")
        else:
            mkt_note = (
                f"可归因分解：事件项 α {alpha_range} + 市场项 g {g:+.2f}%"
                f"（行情档位 {mkt['regime']}，近 20 交易日 {mkt['change_pct']:+.2f}%"
                f" × 系数 {mkt['coefficient']:g} 截 ±{mkt['cap_pct']:g}%）= 合计 {fused}；"
                "加法分解（非乘法），经验初值、非实测，待台账 by_regime 分桶战绩校准；")
    elif market_regime is not None:
        mkt_note = "市场项 g 缺席（行情分档不可用或数据不足）→ 幅度仅事件项 α；"
    else:
        mkt_note = ""

    star = load_star50()
    llm_impact = structured.get("star50_impact") if isinstance(
        structured.get("star50_impact"), dict) else {}

    llm_basis = (llm_impact.get("basis") or "").strip()
    # 最终依据与最终数字对齐（2026-12）：LLM basis 解释的是它自己那档区间，融合/地域/市场项
    # 改写后的终局数字必须在 basis 里显式定档，否则用户看到“数字是 A、依据解释的是 B”两张皮；
    # LLM 原文依据完整保留在 llm_basis 字段与下面的 basis 后半句。
    sampling_note = ""
    if sampling and (sampling.get("n") or 0) >= 2:
        sampling_note = f"，{sampling['n']} 次独立取样中位数（spread={(sampling.get('spread') or 0):g}）"
    fuse_parts = []
    if l_range is not None:
        fuse_parts.append(
            f"LLM 原始估计 {l_range[0]:g}%~{l_range[1]:g}%{sampling_note} 与规则侧 {r_range[0]:g}%~{r_range[1]:g}% "
            f"按 LLM/规则 {1 - w_rule_self:.0%}/{w_rule_self:.0%} 融合")
    else:
        fuse_parts.append(f"LLM 未给幅度区间，按规则侧 {r_range[0]:g}%~{r_range[1]:g}% 兜底")
    if high_disagreement and l_range is not None:
        fuse_parts.append("多次取样分歧大 → 远端不确定度上调")
    if rf != 1.0:
        fuse_parts.append(f"乘地域因子 {rf:g}")
    if tf != 1.0:
        fuse_parts.append(f"乘低量环境折扣 {tf:g}（市场长期低成交，利好利空对称下调）")
    if sig_factor != 1.0:
        prod = 1.0
        for _, k in sig_parts:
            prod *= k
        floor_note = (f"，下限 {_SIGNAL_DISCOUNT_FLOOR:g}"
                      if sig_factor > round(prod, 3) else "")
        fuse_parts.append(
            f"乘信号折扣 {sig_factor:g}（{'×'.join(f'{label} {k:g}' for label, k in sig_parts)}{floor_note}）")
    if g_capped:
        fuse_parts.append(
            f"市场项 g 原 {g:+.2f}% 与研判方向相反 → 方向保护封顶为 {g_applied:+.2f}%"
            f"（反向 g 最多吃掉事件项近端方向承诺的 {MARKET_TERM_OPPOSING_CAP_RATIO:.0%}，总区间不翻向）")
    elif g:
        fuse_parts.append(f"叠加市场项 g {g:+.2f}%")
    fuse_head = f"系统最终定档 {fused[0]:g}%~{fused[1]:g}%：" + "，".join(fuse_parts)
    basis = f"{fuse_head}。" + (f"LLM 依据：{llm_basis}" if llm_basis else "LLM 未给幅度依据")
    transmission = (llm_impact.get("transmission") or "").strip()
    if not transmission:
        if policy == "rule_only":
            scope = ("科创板整体" if event_type in _SECTOR_LEVEL
                     else "相关产业链" if materiality.get("sector_wording")
                     else "板块情绪")
        else:
            scope = {"sector": "科创板整体", "industry": "相关产业链",
                     "company": "板块情绪"}.get(materiality.get("impact_scope"), "板块情绪")
        transmission = f"事件「{materiality['event_label']}」→ {scope} → 科创50指数"

    impact = {
        "index_code": star["meta"].get("index_code", "000688.SH"),
        "index_name": star["meta"].get("index_name", "科创50"),
        "direction": verdict,
        "magnitude_pct": fused,
        "decomposition": {
            "event_pct": alpha_range,
            "market_pct": g_applied,
            "market_raw_pct": g,
            "market_capped": g_capped,
            "total_pct": fused,
            "regime": mkt["regime"],
            "regime_change_pct": mkt["change_pct"],
            "coefficient": mkt["coefficient"],
            "cap_pct": mkt["cap_pct"],
            "available": mkt["available"],
        },
        "horizon_days": terminal_days,
        "horizon_type": "calendar",
        "transmission": transmission,
        "basis": basis,
        "llm_basis": llm_basis,
        "confidence": confidence_label(conf_score),
        "degraded": degraded,
        "magnitude_basis": (
            f"经验基线×强度×影响面分档×grade乘数({grade_factor})（规则侧 {r_range}）经 KB 佐证校准（{k_range}），"
            f"与 LLM 预期（{l_range if l_range else '缺失，仅用规则侧'}）按 {w_kb:.0%}/{w_self:.0%} 融合"
            + ("（KB 零命中弃权：不校准、不占权重）" if kb_abstain else "")
            + (f"（LLM 自评低置信：侧内权重降至 {1 - w_rule_self:.0%}，没把握少占话语权）" if low_conf else "")
            + (f"（LLM 幅度为 {sampling['n']} 次独立取样中位数，spread={(sampling.get('spread') or 0):g}）"
               if sampling and (sampling.get("n") or 0) >= 2 else "")
            + ("（多次取样分歧大 → 远端不确定度上调）"
               if high_disagreement and l_range is not None else "") + "；"
            f"方向性区间非对称：下限承诺方向、上限随不确定度放宽（u={uncertainty}：重大性裕度/硬数据/LLM 幅度缺失或低置信）；"
            f"终局累计口径：短期规则基线 × 窗口系数 {window_factor}"
            f"（sqrt(终局 {terminal_days} 自然日/{_SHORT_WINDOW_BASE_DAYS:g})，封顶 {_WINDOW_FACTOR_CAP:g}；经验设定、非实测）；"
            + (f"地域因子 {rf}（来源 {source_region}"
               + ("·国内利好降级" if (source_region or "").strip().lower() == "domestic" and verdict == "bullish" else "")
               + "：国内新闻折扣（时效滞后已被消化 + 媒体宣传放大，利好更甚）/国际放大，经验初值、待分地域战绩校准）；"
               if rf != 1.0 else "")
            + (f"低量环境折扣 {tf}（市场长期低成交量、增量承接不足：利好利空对称下调，"
               "经验初值、待台账分桶校准）；" if tf != 1.0 else "")
            + (f"信号折扣 {sig_factor}（{'×'.join(f'{label} {k:g}' for label, k in sig_parts)}）："
               "传播强度不等于事实强度，旧闻重炒/传闻/匿名信源只打事件项 α，经验初值、待台账分桶校准；"
               if sig_factor != 1.0 else "")
            + mkt_note
            + "非实测。不做个股映射，传导按事件影响面粗粒度分档，不区分龙头与尾部公司"
        ),
        "warnings": mag_warns,
    }
    # 多次取样明细随 impact 透出（2026-12 开诚布公：三次取样各自区间 + 中位数综合结果）
    if sampling is not None:
        impact["magnitude_sampling"] = sampling
    trace["magnitude"] = {
        "skipped": False, "rule_range": r_range, "kb_range": k_range,
        "llm_range": l_range, "self_range": self_range, "fused_range": fused,
        "alpha_range": alpha_range,
        "scale_chain": scale_chain,
        "market_term": g_applied,
        "market_term_raw": g,
        "market_term_capped": g_capped,
        "market_regime": mkt["regime"],
        "market_change_pct": mkt["change_pct"],
        "market_available": mkt["available"],
        "intensity_factor": round(0.6 + 0.7 * (
            (materiality.get("intensity_score") if materiality.get("intensity_score") is not None
             else materiality.get("score", 0)) / 100.0), 4),
        "grade_factor": grade_factor,
        "window_factor": window_factor,
        "terminal_days": terminal_days,
        "region_factor": rf,
        "turnover_factor": tf,
        "turnover_sustained_low": tf != 1.0,
        "turnover_sustained_ratio_pct": (
            market_turnover.get("sustained_ratio_pct")
            if isinstance(market_turnover, dict) and tf != 1.0 else None),
        "source_region": (source_region or "unlabeled"),
        "transmission_factor": transmission_factor(event_type, materiality),
        "kb_factor": round(0.6 + 0.6 * (kb_support["score"] / 100.0), 4),
        "uncertainty": uncertainty,
        "low_conf_adjusted": low_conf,
        "llm_range_sampling": sampling,
        "high_disagreement_adjusted": bool(high_disagreement and l_range is not None),
        "news_meta": news_meta,
        "signal_discount": sig_factor,
        "degraded": degraded, "warnings": mag_warns,
    }
    mat_tag = materiality["score"] if "score" in materiality else materiality.get("confidence", "?")
    logger.info(f"[Judgment] 重大性={mat_tag}({materiality['is_material']}) "
                f"事件={event_type} 传导={transmission_factor(event_type, materiality)} "
                f"幅度={fused}% 置信度={conf_score}→{confidence_label(conf_score)} "
                f"KB={kb_support['score']} 规则={rule_quality['score']} LLM={llm_conf}"
                + (" [降级:无LLM幅度]" if degraded else ""))
    return {"materiality": materiality,
            "star50_impact": impact, "judgment_trace": trace,
            "confidence_fused": confidence_label(conf_score)}
