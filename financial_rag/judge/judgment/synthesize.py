"""融合总装：重大性 → 幅度 → 置信度，输出 star50_impact 与 judgment_trace。

重大性判决策略（2026-12 用户拍板 LLM 主导）：默认 llm_primary——LLM 独立重大性视图
materiality_view（含自己挑的 key_terms/key_numbers）即最终判断，规则词表/阈值只做缺视图兜底与
trace 对照；无视图时回落规则口径且规则判重大为底线（不凭 LLM 事件改写 down-flip，与 rule_only 同口径）；
hybrid（有限放权：规则判重大为底线，高置信+事实依据可复核放行）与 rule_only 仍可通过
环境变量 MATERIALITY_POLICY 切回；分歧全落 judgment_trace.decision / gate_mismatch。
权重硬口径（2026-12 RAG 降级）：KB 佐证 20%（零命中弃权）+ 自研/LLM 侧 80%（侧内规则与 LLM 各半）。
低置信响应（2026-12）：LLM 自评 low 且给了可用幅度 → 区间远端放宽 + LLM 侧内权重下调；
high/medium 保持旧行为（置信度融合公式不变，low 已由 llm_conf=30 自然压低）。
终局口径（2026-12）：幅度锚定终局结算窗（fermentation），规则基线经窗口系数换算为终局累计。
"""
import math
import logging

from financial_rag.shared.calibration import (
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
# 重大性决策：LLM 独立视图规范化 + 有限放权辅助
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

    合法结构：{"is_material": bool, "confidence": high/medium/low, "basis": str,
               "key_terms": [{term,kind,why}], "key_numbers": [{value,why}]}
    basis 截断到 200 字，key_terms/key_numbers 各最多 4 条（LLM 自己挑的关键实体/数字，
    程序只校形态不评判内容；缺失视为空列表，兼容旧输出与 free-text 降级）。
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
    return {"is_material": is_mat, "confidence": conf, "basis": basis,
            "key_terms": _norm_key_terms(raw.get("key_terms")),
            "key_numbers": _norm_key_numbers(raw.get("key_numbers"))}


_TERM_KIND_ENUM = {"company", "industry", "policy", "tech", "other"}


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


def _release_block_reason(view) -> str:
    """有限放权复核未通过的可读原因（落 reasons / trace）。"""
    if not view:
        return "LLM 未给出独立重大性视图 materiality_view"
    if not view.get("is_material"):
        return "LLM 独立视图判未达门槛"
    if view.get("confidence") != "high":
        return f"LLM 置信度 {view.get('confidence')} 未达 high"
    if not view.get("basis"):
        return "materiality_view.basis 为空，缺少可复核的事实依据"
    return ""


def _released_materiality(base: dict, note: str, source: str) -> dict:
    """复核放行：把未达门槛的 materiality 标为重大，清理矛盾文案并追加减放行依据。

    score/threshold 保持规则打分的诚实原值（不伪造分数越过门槛）；
    is_material=True 由策略放行决定，下游幅度/建档按此正常走。
    """
    mat = dict(base)
    if not mat.get("is_material"):
        mat["is_material"] = True
        mat["reasons"] = [r for r in (base.get("reasons") or [])
                          if not str(r).startswith("未达重大门槛")] + [note]
    else:
        mat["reasons"] = list(base.get("reasons") or []) + [note]
    mat["decided_by"] = source
    return mat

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
    policy：重大性判决策略 rule_only / hybrid / llm_primary；缺省走 calibration 默认
    （MATERIALITY_POLICY，默认 llm_primary LLM 主导）；未知值回落默认。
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
    rule_event, matched = classify_event(text)
    # LLM 给的 event_type 优先（它读得懂语义），但必须在白名单内
    llm_event = (structured.get("event_type") or "").strip()
    llm_event_valid = llm_event in EVENT_TYPES
    event_type = llm_event if llm_event_valid else rule_event

    # 前置门槛用规则分类打分（注入 prompt 的那份口径）
    rule_materiality = score_materiality(text, metrics, rule_event)
    event_materiality = (score_materiality(text, metrics, event_type)
                         if event_type != rule_event else rule_materiality)
    rule_mat = bool(rule_materiality["is_material"])
    event_mat = bool(event_materiality["is_material"])

    # LLM 独立重大性视图（additive 可选字段，全软错）：缺失/非法 → None（回落规则口径）
    materiality_view = normalize_materiality_view(structured.get("materiality_view"))
    view_claims_material = bool(materiality_view and materiality_view["is_material"])
    view_release_ok = bool(view_claims_material
                           and materiality_view["confidence"] == "high"
                           and materiality_view["basis"])

    decision_source = "rule"
    decision_reason = ""
    blocked_up_flip = False
    materiality = dict(event_materiality)
    llm_label = EVENT_TYPES.get(llm_event, ("其他",))[0] if llm_event_valid else llm_event

    if policy == "rule_only":
        # 门槛只认规则分类打分；LLM 改写事件/独立视图仅留痕不翻案
        decision_source = "rule"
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

    elif policy == "llm_primary":
        # LLM 独立重大性视图主导；无视图时回落规则口径（不凭事件改写翻重大）
        if materiality_view is None:
            decision_source = "rule"
            if not rule_mat and event_mat:
                blocked_up_flip = True
                materiality = dict(rule_materiality)
                extra = (f"llm_primary 无独立重大性视图，回落规则口径：LLM 改写事件「{llm_label}」"
                         f"（{event_materiality['score']} 分）未达前置门槛，拦截")
                materiality["reasons"] = list(rule_materiality.get("reasons") or []) + [extra]
                materiality["decided_by"] = "rule"
                event_type = rule_event
                decision_reason = extra
            elif rule_mat and not event_mat:
                materiality = dict(rule_materiality)
                extra = (f"llm_primary 无独立重大性视图，回落规则口径：规则判重大为底线，"
                         f"LLM 改写事件「{llm_label}」（{event_materiality['score']} 分，未达门槛）仅留痕，不翻案")
                materiality["reasons"] = list(rule_materiality.get("reasons") or []) + [extra]
                materiality["decided_by"] = "rule"
                event_type = rule_event
                decision_reason = extra
            else:
                materiality = dict(event_materiality)
                materiality["decided_by"] = "rule"
                decision_reason = "LLM 未给出独立重大性视图 materiality_view，回落规则口径"
        else:
            decision_source = "llm_primary"
            conf = materiality_view["confidence"]
            basis = materiality_view["basis"] or "未给依据"
            if materiality_view["is_material"]:
                note = (f"LLM 主导策略判重大（confidence={conf}）：{basis}"
                        f"{_view_elements_note(materiality_view)}")
                materiality = _released_materiality(event_materiality, note, "llm_primary")
                decision_reason = f"llm_primary：采用 LLM 独立视图判重大（confidence={conf}）"
            else:
                note = (f"LLM 主导策略判未达重大门槛（confidence={conf}）：{basis}"
                        f"{_view_elements_note(materiality_view)}")
                materiality = dict(event_materiality)
                materiality["is_material"] = False
                materiality["reasons"] = list(event_materiality.get("reasons") or []) + [note]
                materiality["decided_by"] = "llm_primary"
                decision_reason = f"llm_primary：采用 LLM 独立视图判未达门槛（confidence={conf}）"

    else:
        # hybrid（默认，有限放权）：规则判重大为底线；规则未过门槛时 LLM 高置信+有事实依据可复核放行
        if rule_mat:
            decision_source = "rule"
            if not event_mat:
                materiality = dict(rule_materiality)
                extra = (f"规则判重大为底线（hybrid）：LLM 将事件类型改写为「{llm_label}」"
                         f"（{event_materiality['score']} 分，未达门槛）仅留痕，不翻案")
                materiality["reasons"] = list(rule_materiality.get("reasons") or []) + [extra]
                materiality["decided_by"] = "rule"
                event_type = rule_event
                decision_reason = extra
            else:
                materiality = dict(event_materiality)
                materiality["decided_by"] = "rule"
                if materiality_view is not None and not materiality_view["is_material"]:
                    extra = (f"规则判重大为底线：LLM 独立视图反对（不重大，"
                             f"confidence={materiality_view['confidence']}）仅留痕，不翻案")
                    materiality["reasons"] = list(materiality.get("reasons") or []) + [extra]
                    decision_reason = extra
                elif materiality_view is not None:
                    decision_reason = "规则与 LLM 独立视图一致判重大"
                else:
                    decision_reason = "规则判重大（LLM 未给独立重大性视图）"
        elif event_mat:
            # LLM 改写事件类型后过门槛：需有限放权复核（高置信 + 有事实依据）才放行
            if view_release_ok:
                decision_source = "llm_review"
                note = (f"前置规则分类「{rule_materiality['event_label']}」未达门槛"
                        f"（{rule_materiality['score']} 分），LLM 高置信复核放行：{materiality_view['basis']}")
                materiality = _released_materiality(event_materiality, note, "llm_review")
                decision_reason = note
            else:
                blocked_up_flip = True
                decision_source = "rule"
                why = _release_block_reason(materiality_view)
                materiality = dict(rule_materiality)
                extra = (f"LLM 将事件类型改写为「{llm_label}」（{event_materiality['score']} 分）"
                         f"但前置规则分类「{rule_materiality['event_label']}」未达门槛，"
                         f"有限放权复核未通过（{why}），后置不允许翻为重大")
                materiality["reasons"] = list(rule_materiality.get("reasons") or []) + [extra]
                materiality["decided_by"] = "rule"
                event_type = rule_event
                decision_reason = f"上翻拦截：{why}"
        else:
            decision_source = "rule"
            if view_release_ok:
                decision_source = "llm_review"
                note = (f"LLM 高置信复核放行（规则 {rule_materiality['score']} 分 < 门槛 "
                        f"{rule_materiality['threshold']}）：{materiality_view['basis']}")
                materiality = _released_materiality(event_materiality, note, "llm_review")
                decision_reason = note
            else:
                materiality = dict(event_materiality)
                materiality["decided_by"] = "rule"
                if materiality_view is not None and materiality_view["is_material"]:
                    why = _release_block_reason(materiality_view)
                    extra = f"LLM 独立视图判重大但有限放权复核未通过（{why}），维持未达门槛"
                    materiality["reasons"] = list(event_materiality.get("reasons") or []) + [extra]
                    decision_reason = extra
                elif materiality_view is not None:
                    decision_reason = "规则与 LLM 独立视图一致未达门槛"
                else:
                    decision_reason = "规则判未达门槛（LLM 未给独立重大性视图）"

    # 前后置口径不一致（兼容字段）：LLM 事件类型与规则分类结论相反时记录，resolution 标处理方式
    # final_* = 最终结论（event_type / materiality，与 decision.final 一致）；LLM 提议值另存 llm_event_*
    gate_mismatch = None
    if llm_event_valid and llm_event != rule_event and rule_mat != event_mat:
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
        elif decision_source == "llm_review":
            gate_mismatch["resolution"] = "released"
        elif decision_source == "llm_primary":
            gate_mismatch["resolution"] = "llm_primary"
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

    kb_support = score_kb_support(kb_sources, kb_search_info)
    rule_quality = score_rule_quality(text, metrics, structured)
    llm_conf = llm_confidence_score(confidence)
    contradiction = detect_contradiction(assessment, kb_sources)

    verdict = structured.get("verdict") or assessment or "neutral"
    raw_llm = (structured.get("star50_impact") or {}).get("magnitude_pct") \
        if isinstance(structured.get("star50_impact"), dict) else None
    l_range, mag_warns = normalize_llm_magnitude(raw_llm, verdict)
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
                  "source": "llm" if llm_event in EVENT_TYPES and event_type == llm_event else "rule",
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
    # 国内 0.8（新闻滞后已消耗 + 媒体放大，12-23 加码）/ 国际 1.1 / 未标注 1.0；
    # 国内利好再降级 0.65（历史回放实证 + 宣传侧放大）
    rf = region_factor(source_region, verdict)
    fused = [round(v * rf, 2) for v in fused]
    fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
    if fused[0] > fused[1]:
        fused = [fused[1], fused[0]]
    # 长期低量环境折扣（2026-12-23 用户拍板）：乘在地域因子之后、信号折扣之前——只打事件项 α，
    # 利好利空对称下调；市场 beta 不因低量缩放；缺席/数据不足/mock → 1.0 旧行为不变
    tf = turnover_factor(market_turnover)
    if tf != 1.0:
        fused = [round(v * tf, 2) for v in fused]
        if fused[0] > fused[1]:
            fused = [fused[1], fused[0]]
    # 信号折扣（2026-12）：乘在地域因子之后、市场项 g 之前——只打事件项 α，
    # 市场 beta 不因消息陈旧而缩放；旧闻重炒 0.6 / 传闻 0.5 / 匿名信源 0.6，乘积下限 0.3
    if sig_factor != 1.0:
        fused = [round(v * sig_factor, 2) for v in fused]
        if fused[0] > fused[1]:
            fused = [fused[1], fused[0]]

    # 幅度可归因分解（2026-12）：事件项 α（上面融合结果）+ 市场项 g（建档时行情档位），
    # 加法而非乘法：不同来源各占一项，残差可观测、系数可被台账分桶校准；
    # 与超额裁决口径对齐——裁决侧超额取事件项 α 对照，总幅度含市场项 g。
    # 缺省/行情不足（mock/unknown）→ g=0，旧行为逐字节不变。
    alpha_range = list(fused)
    mkt = market_term(market_regime)
    g = mkt["pct"]
    if g:
        fused = [round(v + g, 2) for v in fused]
        fused = [max(-MAGNITUDE_CAP, min(MAGNITUDE_CAP, v)) for v in fused]
        if fused[0] > fused[1]:
            fused = [fused[1], fused[0]]
    if mkt["available"]:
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
    fuse_parts = []
    if l_range is not None:
        fuse_parts.append(
            f"LLM 原始估计 {l_range[0]:g}%~{l_range[1]:g}% 与规则侧 {r_range[0]:g}%~{r_range[1]:g}% "
            f"按 LLM/规则 {1 - w_rule_self:.0%}/{w_rule_self:.0%} 融合")
    else:
        fuse_parts.append(f"LLM 未给幅度区间，按规则侧 {r_range[0]:g}%~{r_range[1]:g}% 兜底")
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
    if g:
        fuse_parts.append(f"叠加市场项 g {g:+.2f}%")
    fuse_head = f"系统最终定档 {fused[0]:g}%~{fused[1]:g}%：" + "，".join(fuse_parts)
    basis = f"{fuse_head}。" + (f"LLM 依据：{llm_basis}" if llm_basis else "LLM 未给幅度依据")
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
        "decomposition": {
            "event_pct": alpha_range,
            "market_pct": g,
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
            + (f"（LLM 自评低置信：侧内权重降至 {1 - w_rule_self:.0%}，没把握少占话语权）" if low_conf else "") + "；"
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
    trace["magnitude"] = {
        "skipped": False, "rule_range": r_range, "kb_range": k_range,
        "llm_range": l_range, "self_range": self_range, "fused_range": fused,
        "alpha_range": alpha_range,
        "market_term": g,
        "market_regime": mkt["regime"],
        "market_change_pct": mkt["change_pct"],
        "market_available": mkt["available"],
        "intensity_factor": round(0.6 + 0.7 * (materiality["score"] / 100.0), 4),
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
        "news_meta": news_meta,
        "signal_discount": sig_factor,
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
