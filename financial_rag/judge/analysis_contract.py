"""
Financial RAG — Analysis Output Contract

研判输出的程序化校验与规范化（从 judge/analysis.py 拆出）。
全软错原则：clamp/回落 + 警告，不阻断主链路；硬错（非法枚举）由调用方重试。

Functions:
    _validate_assessment   — 研判输出校验入口（hard_errors, warnings）
    _check_impact_dims     — impact 四维结构校验（direction 枚举 / summary 类型）
    _normalize_verification — 验证窗口规范化
    _normalize_fermentation — 终局结算窗规范化（预测与裁决锚定的终局窗）
    _normalize_chain_relation — 事件链关系规范化（id 真实性由台账建档时校验）
    _normalize_next_node   — 下一个重要节点规范化（含空转节点识别与依据维度校验）
    _check_star50_impact   — 科创50 幅度区间校验
    _check_probabilities      — 概率输出层校验（p_hit / p_big_move，全软错 clamp + 警告）
    _direction_anchor_warning — 方向锚定软校验（制裁类判利好 + 高置信/重大 → 警告文案，不翻转）
    _check_news_meta       — 信息时效/来源/对冲核验规范化（event_time/freshness/source_grade/claim_type/hedge_level/hedge_type/hedge_evidence）
    _repairable_warnings   — 筛出值得重跑一轮修复的软错（其余软错只警告）
    _default_verification  — 诚实默认验证窗口
    _default_fermentation  — 诚实默认终局结算窗
    _fallback_next_node    — 节点兜底（不编造事件与日期）
"""
import re
import logging
from datetime import date

from financial_rag.shared.calibration import TERMINAL_DEFAULT_DAYS

logger = logging.getLogger(__name__)

_VERDICT_ENUM = {"bullish", "bearish", "neutral"}
_GRADE_ENUM = {"major", "moderate", "minor"}
_CONFIDENCE_ENUM = {"high", "medium", "low"}
_HORIZON_TYPE_ENUM = {"trading", "calendar"}
# key_signals.type 与 impact 四维 direction（前端卡片直接消费，schema 契约）
_SIGNAL_TYPE_ENUM = {"positive", "negative", "neutral"}
_IMPACT_DIMS = ("industry", "company", "tech", "market")
_IMPACT_DIRECTION_ENUM = {"bullish", "bearish", "neutral"}
_VERIFICATION_DEFAULT_DAYS = 5
# verification 是过程观察窗：与 prompt 契约一致 3-10（终局窗 fermentation 固定 30 见 calibration）
_VERIFICATION_MIN_DAYS = 3
_VERIFICATION_MAX_DAYS = 10
# 终局结算窗（fermentation）：固定 30 自然日（2026-12 用户拍板：90 天窗里市场漂移主导，
# 对账测的不是新闻影响；缩短到 30 天先保规则准确率），缺失/越界一律回落 30
# 单一来源：shared.calibration.TERMINAL_DEFAULT_DAYS（不再本地写死 30）
_FERMENT_DEFAULT_DAYS = TERMINAL_DEFAULT_DAYS
_FERMENT_MIN_DAYS = TERMINAL_DEFAULT_DAYS
_FERMENT_MAX_DAYS = TERMINAL_DEFAULT_DAYS
# p_big_move 的终局阈值：终局窗 |指数涨跌| ≥3% 才算大波动（原短期窗口径为 1%）
_BIG_MOVE_PCT = 3.0
_CHAIN_RELATION_ENUM = {"reinforce", "weaken", "override", "independent"}

# 信息时效与来源核验（2026-12 反提线木偶）：news_meta 枚举 + 事件发生时间保守解析
_NEWS_META_FRESHNESS_ENUM = {"new", "update", "recycled", "rumor"}
_NEWS_META_SOURCE_ENUM = {"primary", "media", "anonymous"}
_NEWS_META_CLAIM_ENUM = {"fact", "expectation", "rumor"}
_NEWS_META_HEDGE_LEVEL_ENUM = {"none", "mild", "strong"}
_NEWS_META_HEDGE_TYPE_ENUM = {"none", "counter_negative", "market_stimulus", "both"}
_NEWS_META_STALE_DAYS = 20
# 事件年龄解析（只认原文明确时间线索；解析不出返回 None，绝不猜）
_AGE_DAYS_AGO_RE = re.compile(r"(\d{1,3})\s*(?:天|日)\s*前")
_AGE_WEEKS_AGO_RE = re.compile(r"(\d{1,2})\s*(?:周|个?星期)\s*前")
_AGE_MONTHS_AGO_RE = re.compile(r"(\d{1,2})\s*个?月\s*前")
_AGE_HOURS_AGO_RE = re.compile(r"(\d{1,3})\s*(?:小时|分钟)\s*前")
_AGE_ABS_YMD_RE = re.compile(r"(\d{4})\s*[-年]\s*(\d{1,2})\s*[-月]\s*(\d{1,2})\s*日?")
_AGE_ABS_MD_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日")

# 绝对日期（年月日 / ISO）：next_node 契约只允许相对窗口，系统不查日历
_ABS_DATE_RE = re.compile(r"\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{2}-\d{2}")
# 空转节点识别：把验证窗口本身包装成「事件」不是节点，是计时器（2026-12 修复）
_SPIN_NODE_RE = re.compile(r"窗口到期|验证窗口|窗口结束|window expir|verification window", re.IGNORECASE)
# 节点依据维度（2026-12 脚手架）：节点从哪来——原文明示 / 类型惯例推演 / 在途事件链 / 没有节点
_NODE_DIMENSION_ENUM = {"news_stated", "type_norm", "ledger_chain", "none"}
# 空话 basis：说了等于没说（未说明「为什么是这个节点」）→ 判无效回落
_VAGUE_BASIS_RE = re.compile(r"持续关注|值得关注|后续观察|待观察|保持关注|持续跟踪|观察后续进展", re.IGNORECASE)

# 概率输出层（2026-12 P0）：p_hit=方向在验证窗内被判正确的概率；p_big_move=|指数涨跌|≥1% 的概率
# 区间 0.05-0.95：0 与 1 是"绝对确定"的声明，模型不该给；越界一律 clamp + 警告
_PROB_FIELDS = ("p_hit", "p_big_move")
_PROB_MIN, _PROB_MAX = 0.05, 0.95
# 可修复软错：值得再花一次调用换正确性的那几类（幻觉证据 / 概率校准源 / 幅度依据缺失 / 未落地语境高估强度
# / 判重大+high 但缺事实依据）
# 其余软错（窗口越界、条数、措辞类）只警告——为它们多跑一次 LLM 不划算
_REPAIRABLE_MARKERS = (
    "evidence 未在原文", "probabilities", "star50_impact.basis 为空", "未正式落地语境",
    "materiality_view.basis 为空", "materiality_view.key_", "materiality_view.impact_scope",
)


def _norm_ws(s: str) -> str:
    """去空白后比对：避免 LLM 摘录时多打空格/换行导致逐字校验误判。"""
    return re.sub(r"\s+", "", s or "")


def _check_star50_impact(data: dict, warns: list) -> None:
    """校验 event_type 与 LLM 幅度区间（全软错：警告不阻断，融合层负责丢弃非法值）。"""
    from financial_rag.judge.judgment import EVENT_TYPES, normalize_llm_magnitude

    et = (data.get("event_type") or "").strip()
    if et and et not in EVENT_TYPES:
        warns.append(f"event_type 非法枚举: {et!r}（融合层回落 other）")
    impact = data.get("star50_impact")
    if impact is None:
        return
    if not isinstance(impact, dict):
        warns.append("star50_impact 非对象，已忽略")
        return
    _, mag_warns = normalize_llm_magnitude(impact.get("magnitude_pct"), data.get("verdict", ""))
    warns.extend(mag_warns)
    if not (impact.get("basis") or "").strip():
        warns.append("star50_impact.basis 为空，幅度依据缺失")


def _default_verification() -> dict:
    """LLM 未给验证窗口时的诚实默认：只给窗口长度，不编造验证口径。

    source=default 供前端提示"系统默认窗口，可手动调整"，不假装是模型判断。
    """
    return {
        "horizon_days": _VERIFICATION_DEFAULT_DAYS,
        "horizon_type": "trading",
        "criteria": "",
        "target": "",
        "source": "default",
    }


def _normalize_verification(data: dict, source_text: str, warns: list) -> None:
    """校验并规范化 verification（全软错：clamp/回落 + 警告，不触发重试）。

    窗口越界不值得重跑一次 LLM，但必须留警告让用户知道口径被修正过。
    """
    v = data.get("verification")
    if not isinstance(v, dict) or not v:
        data["verification"] = _default_verification()
        warns.append("verification 缺失，已补默认验证窗口（5 个交易日，口径待人工补充）")
        return

    days = v.get("horizon_days")
    if not isinstance(days, int) or isinstance(days, bool):
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = _VERIFICATION_DEFAULT_DAYS
        warns.append(f"verification.horizon_days 非整数: {v.get('horizon_days')!r}，已回落默认值")
    if not _VERIFICATION_MIN_DAYS <= days <= _VERIFICATION_MAX_DAYS:
        warns.append(f"verification.horizon_days 越界: {days}"
                     f"（契约 {_VERIFICATION_MIN_DAYS}-{_VERIFICATION_MAX_DAYS}），已 clamp")
        days = max(_VERIFICATION_MIN_DAYS, min(_VERIFICATION_MAX_DAYS, days))
    v["horizon_days"] = days

    htype = v.get("horizon_type")
    if htype not in _HORIZON_TYPE_ENUM:
        warns.append(f"verification.horizon_type 非法: {htype!r}，已回落 trading")
        htype = "trading"
    v["horizon_type"] = htype

    criteria = (v.get("criteria") or "").strip()
    if not criteria:
        warns.append("verification.criteria 为空，到期需人工补充验证口径")
    v["criteria"] = criteria[:200]

    target = (v.get("target") or "").strip()
    if target and target not in source_text:
        warns.append(f"verification.target 未在原文找到: {target[:30]!r}")
    v["target"] = target[:50]
    v["source"] = "llm"


def _default_fermentation() -> dict:
    """重大新闻未给终局结算窗时的诚实默认：只给窗口长度，不编造兑现判据。

    终局窗固定自然日（看累计兑现不受交易日历约束）；source=default 供前端提示。
    """
    return {
        "horizon_days": _FERMENT_DEFAULT_DAYS,
        "horizon_type": "calendar",
        "criteria": "",
        "basis": "",
        "source": "default",
    }


def _normalize_fermentation(data: dict, warns: list) -> None:
    """校验并规范化 fermentation（终局结算窗，全软错：clamp/回落 + 警告，不触发重试）。

    缺失/None 保持 None（是否补默认由建档层按重大性决定）；非法结构置 None。
    """
    f = data.get("fermentation")
    if f is None:
        return
    if not isinstance(f, dict) or not f:
        warns.append("fermentation 非对象，已忽略")
        data["fermentation"] = None
        return

    days = f.get("horizon_days")
    if not isinstance(days, int) or isinstance(days, bool):
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = _FERMENT_DEFAULT_DAYS
        warns.append(f"fermentation.horizon_days 非整数: {f.get('horizon_days')!r}，已回落默认值")
    if not _FERMENT_MIN_DAYS <= days <= _FERMENT_MAX_DAYS:
        warns.append(f"fermentation.horizon_days 越界: {days}"
                     f"（契约 {_FERMENT_MIN_DAYS}-{_FERMENT_MAX_DAYS}），已 clamp")
        days = max(_FERMENT_MIN_DAYS, min(_FERMENT_MAX_DAYS, days))
    f["horizon_days"] = days
    f["horizon_type"] = "calendar"   # 终局窗固定自然日，不设可选型

    criteria = (f.get("criteria") or "").strip()
    if not criteria:
        warns.append("fermentation.criteria 为空，终局兑现判据待人工补充")
    f["criteria"] = criteria[:200]
    f["basis"] = (f.get("basis") or "").strip()[:200]
    f["source"] = "llm"


def _normalize_chain_relation(data: dict, warns: list) -> None:
    """校验并规范化 chain_relation（全软错：非法丢弃 + 警告，不阻断主链路）。

    只校格式与枚举；related_verdict_id 是否真实存在由台账建档时校验（台账是 id 真相源）。
    """
    c = data.get("chain_relation")
    if c is None:
        return
    if not isinstance(c, dict) or not c:
        warns.append("chain_relation 非对象，已忽略")
        data["chain_relation"] = None
        return
    rel = (c.get("relation") or "").strip()
    rid = (c.get("related_verdict_id") or "").strip()
    if rel not in _CHAIN_RELATION_ENUM:
        warns.append(f"chain_relation.relation 非法: {rel!r}，已丢弃事件链关联")
        data["chain_relation"] = None
        return
    if not rid:
        warns.append("chain_relation.related_verdict_id 为空，已丢弃事件链关联")
        data["chain_relation"] = None
        return
    c["relation"] = rel
    c["related_verdict_id"] = rid
    c["reason"] = (c.get("reason") or "").strip()[:200]
    c["combined_view"] = (c.get("combined_view") or "").strip()[:300]


def _fallback_next_node(verification: dict, watch_next: list = None) -> dict:
    """LLM 未给节点时的诚实兜底，不编造事件与日期。

    优先从 watch_next 提升第一条观察点为节点事件（窗口沿用验证窗口，时间非模型判断）；
    无观察点则用验证窗口本身。source=fallback 供前端提示“系统兜底节点”；
    dimension=fallback 表明该节点未经模型判断，不冒充 LLM 依据。
    """
    v = verification or {}
    days = v.get("horizon_days")
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 60:
        days = _VERIFICATION_DEFAULT_DAYS
    htype = v.get("horizon_type")
    if htype not in _HORIZON_TYPE_ENUM:
        htype = "trading"
    wn = [w.strip() for w in (watch_next or [])
          if isinstance(w, str) and w.strip() and not _SPIN_NODE_RE.search(w)]
    return {
        "in_days": days,
        "horizon_type": htype,
        "event": wn[0][:100] if wn else "验证窗口到期",
        "criteria": (v.get("criteria") or "").strip()[:200],
        "dimension": "fallback",
        "basis": "系统兜底：沿用验证窗口，未给出更有价值的可期节点",
        "evidence": "",
        "source": "fallback",
    }


def _normalize_next_node(data: dict, warns: list, source_text: str = "") -> None:
    """校验并规范化 next_node（全软错：clamp/回落 + 警告，不触发重试）。

    只给相对窗口；LLM 写了绝对日期也不静默吞掉，留警告告知未经日历核实。
    依据脚手架（2026-12）：dimension 说明节点从哪来、basis 说明为何是这个节点；
    news_stated 的 evidence 必须是原文逐字摘录，否则降级 type_norm（推演而非事实）。
    """
    n = data.get("next_node")
    if not isinstance(n, dict) or not n:
        data["next_node"] = _fallback_next_node(
            data.get("verification"), data.get("watch_next"))
        warns.append("next_node 缺失，已回落系统兜底节点")
        return

    # 系统兜底节点（首轮校验 / analysis.py 生成）：终态复核幂等放行。
    # dimension/source=fallback 是契约自身产物，不重复报「非法枚举/空转节点」假警告
    if n.get("dimension") == "fallback" and n.get("source") == "fallback":
        return

    dim = (n.get("dimension") or "").strip()
    if dim not in _NODE_DIMENSION_ENUM:
        warns.append(f"next_node.dimension 缺失或非法: {n.get('dimension')!r}"
                     "（契约 news_stated/type_norm/ledger_chain/none），按 type_norm 处理")
        dim = "type_norm"
    if dim == "none":
        warns.append("next_node.dimension=none（无可期节点），已回落系统兜底节点")
        data["next_node"] = _fallback_next_node(
            data.get("verification"), data.get("watch_next"))
        return

    days = n.get("in_days")
    if not isinstance(days, int) or isinstance(days, bool):
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = _VERIFICATION_DEFAULT_DAYS
        warns.append(f"next_node.in_days 非整数: {n.get('in_days')!r}，已回落默认值")
    if not 1 <= days <= 60:
        warns.append(f"next_node.in_days 越界: {days}（契约 1-60），已 clamp")
        days = max(1, min(60, days))
    n["in_days"] = days

    htype = n.get("horizon_type")
    if htype not in _HORIZON_TYPE_ENUM:
        warns.append(f"next_node.horizon_type 非法: {htype!r}，已回落 trading")
        htype = "trading"
    n["horizon_type"] = htype

    event = (n.get("event") or "").strip()
    if not event:
        warns.append("next_node.event 为空，节点事件待人工补充")
    criteria = (n.get("criteria") or "").strip()
    if not criteria:
        warns.append("next_node.criteria 为空，届时判据待人工补充")
    basis = (n.get("basis") or "").strip()
    if not basis:
        warns.append("next_node.basis 为空，节点依据待人工补充")
    elif _VAGUE_BASIS_RE.search(basis):
        warns.append("next_node.basis 是空话（未说明为何是这个节点），已回落系统兜底")
        data["next_node"] = _fallback_next_node(
            data.get("verification"), data.get("watch_next"))
        return
    if _ABS_DATE_RE.search(event + " " + criteria + " " + basis):
        warns.append("next_node 写了绝对日期（契约只允许相对窗口），该日期未经日历核实")

    evidence = (n.get("evidence") or "").strip()
    if dim == "news_stated":
        if not evidence:
            warns.append("next_node.dimension=news_stated 但 evidence 为空，降级为 type_norm")
            dim = "type_norm"
        elif source_text and _norm_ws(evidence) not in _norm_ws(source_text):
            warns.append("next_node.evidence 未在原文找到逐字依据，news_stated 降级为 type_norm")
            dim = "type_norm"

    # 内容校验（2026-12 修复）：格式合法不等于内容有效。
    # 空转词（窗口到期类）或与验证窗口同窗同型且判据雷同 → 判无效，回落系统兜底。
    v = data.get("verification") or {}
    spin = bool(_SPIN_NODE_RE.search(event))
    same_window = (days == v.get("horizon_days") and htype == v.get("horizon_type")
                   and (spin or criteria == (v.get("criteria") or "").strip()))
    if spin or same_window:
        warns.append("next_node 只是验证窗口的包装（空转节点），已回落系统兜底")
        data["next_node"] = _fallback_next_node(v, data.get("watch_next"))
        return
    n["event"] = event[:100]
    n["criteria"] = criteria[:200]
    n["basis"] = basis[:200]
    n["evidence"] = evidence[:200] if dim == "news_stated" else ""
    n["dimension"] = dim
    n["source"] = "llm"


_TREND_VIEW_ENUM = ("pullback", "reversal", "uncertain")
_MATERIALITY_VIEW_CONF_ENUM = {"high", "medium", "low"}
_MATERIALITY_VIEW_SCOPE_ENUM = {"sector", "industry", "company"}
_MATERIALITY_TERM_KIND_ENUM = {"company", "industry", "policy", "tech", "other"}


def _check_materiality_view(data: dict, warns: list, source_text: str = "") -> None:
    """校验 materiality_view（LLM 独立重大性判断，additive 可选字段，全软错不重试）。

    缺失 → 保持 None 不警告（free-text 降级路径与旧输出无此字段）；
    非法结构/枚举 → 警告 + 置 None（主链路不猜、不补规则口径：诚实降级为未放行/无幅度）；
    impact_scope 缺失/非法 → 警告 + 回落 unknown（诚实降级：传导默认 0.5）；
    判重大且 confidence=high 但 basis 为空 → 警告（标记可修复，让修复轮补齐事实依据）。
    LLM 主导（2026-12）：key_terms/key_numbers 是 LLM 自己挑的关键实体与关键数字——
    程序只校形态 + term/value 原文逐字有据（同 evidence 口径），不评判词对不对/数字大不大；
    未在原文的丢弃并警告（标记可修复，触发修复轮）。
    """
    mv = data.get("materiality_view")
    if mv is None:
        return
    if not isinstance(mv, dict) or not mv:
        warns.append("materiality_view 非对象，已忽略")
        data["materiality_view"] = None
        return
    is_mat = mv.get("is_material")
    conf_raw = mv.get("confidence")
    conf = conf_raw.strip().lower() if isinstance(conf_raw, str) else ""
    if not isinstance(is_mat, bool):
        warns.append(f"materiality_view.is_material 非布尔: {is_mat!r}，已忽略")
        data["materiality_view"] = None
        return
    if conf not in _MATERIALITY_VIEW_CONF_ENUM:
        warns.append(f"materiality_view.confidence 非法枚举: {conf_raw!r}，已忽略")
        data["materiality_view"] = None
        return
    basis = mv.get("basis")
    basis = basis.strip()[:200] if isinstance(basis, str) else ""
    if is_mat and conf == "high" and not basis:
        warns.append("materiality_view.basis 为空，判重大且 confidence=high 的复核放行缺少事实依据")
    scope_raw = mv.get("impact_scope")
    scope = scope_raw.strip().lower() if isinstance(scope_raw, str) else ""
    if scope not in _MATERIALITY_VIEW_SCOPE_ENUM:
        warns.append(f"materiality_view.impact_scope 缺失或非法: {scope_raw!r}"
                     "（契约 sector/industry/company），已回落 unknown")
        scope = "unknown"

    src_nows = _norm_ws(source_text)
    key_terms = []
    raw_terms = mv.get("key_terms")
    if raw_terms is not None and not isinstance(raw_terms, list):
        warns.append("materiality_view.key_terms 非数组，已忽略")
        raw_terms = None
    for entry in raw_terms or []:
        if not isinstance(entry, dict):
            continue
        t = entry.get("term")
        t = t.strip()[:40] if isinstance(t, str) else ""
        if not t:
            continue
        if src_nows and _norm_ws(t) not in src_nows:
            warns.append(f"materiality_view.key_terms term 未在原文找到逐字依据，已丢弃: {t[:30]!r}")
            continue
        kind = entry.get("kind")
        kind = kind.strip().lower() if isinstance(kind, str) else ""
        if kind not in _MATERIALITY_TERM_KIND_ENUM:
            kind = "other"
        why = entry.get("why")
        why = why.strip()[:120] if isinstance(why, str) else ""
        key_terms.append({"term": t, "kind": kind, "why": why})
        if len(key_terms) >= 4:
            break

    key_numbers = []
    raw_nums = mv.get("key_numbers")
    if raw_nums is not None and not isinstance(raw_nums, list):
        warns.append("materiality_view.key_numbers 非数组，已忽略")
        raw_nums = None
    for entry in raw_nums or []:
        if not isinstance(entry, dict):
            continue
        v = entry.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            # 5.0 → "5"：避免原文只有 "5" 时逐字核验误丢并触发修复轮
            v = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        v = v.strip()[:40] if isinstance(v, str) else ""
        if not v:
            continue
        if src_nows and _norm_ws(v) not in src_nows:
            warns.append(f"materiality_view.key_numbers value 未在原文找到逐字依据，已丢弃: {v[:30]!r}")
            continue
        why = entry.get("why")
        why = why.strip()[:120] if isinstance(why, str) else ""
        key_numbers.append({"value": v, "why": why})
        if len(key_numbers) >= 4:
            break

    data["materiality_view"] = {
        "is_material": is_mat, "confidence": conf, "basis": basis,
        "impact_scope": scope,
        "key_terms": key_terms, "key_numbers": key_numbers,
    }


def _check_trend_view(data: dict, warns: list) -> None:
    """校验 trend_view 回调vs反转判别（2026-12-14，additive 可选字段，全软错不重试）。

    只认 pullback/reversal/uncertain；非法→警告+置 null。
    仅单边上涨且本条为利空/回调信号时要求填写（prompt 约束，建档侧另有硬兜底）；
    其他行情/利好/中性 null 是常态，缺失不报错。
    """
    tv = data.get("trend_view")
    if tv is None:
        return
    if not isinstance(tv, dict) or tv.get("stance") not in _TREND_VIEW_ENUM:
        warns.append(f"trend_view 非法（stance 须为 pullback/reversal/uncertain），已置 null")
        data["trend_view"] = None
        return
    data["trend_view"] = {"stance": tv["stance"],
                          "basis": str(tv.get("basis") or "")[:200]}


def _check_impact_dims(data: dict, warns: list) -> None:
    """校验 impact 四维结构（全软错：警告不阻断，不改写数据）。

    impact 是前端「多维影响」卡片直接消费的数据源（analyze.js / graph.js 读
    direction/summary），此前无任何程序校验，非法枚举/非字符串会静默流到前端。
    缺失（freetext 降级路径诚实不伪造 impact）不警告；存在则四维须齐备。
    """
    imp = data.get("impact")
    if imp is None:
        return
    if not isinstance(imp, dict):
        warns.append("impact 非对象，已忽略")
        return
    for key in _IMPACT_DIMS:
        dim = imp.get(key)
        if not isinstance(dim, dict):
            warns.append(f"impact.{key} 缺失或非对象（契约四维齐备）")
            continue
        direction = dim.get("direction")
        if direction not in _IMPACT_DIRECTION_ENUM:
            warns.append(f"impact.{key}.direction 非法枚举: {direction!r}"
                         "（契约 bullish/bearish/neutral）")
        if not isinstance(dim.get("summary"), str):
            warns.append(f"impact.{key}.summary 非字符串: {type(dim.get('summary')).__name__}")


def _check_black_swan(data: dict, warns: list) -> None:
    """校验黑天鹅判定（2026-12 v3，additive 可选字段，全软错不重试）。

    black_swan 须为 {is_black_swan: bool, reason: str} 或 null；非法 → 警告+置 null。
    is_black_swan=false 一律归一为 null（未触发）；只有 true 才落标记（仅全球性/全行业
    系统性冲击，prompt 约束，这里只做结构归一）。
    """
    bs = data.get("black_swan")
    if bs is None:
        return
    if not isinstance(bs, dict) or not isinstance(bs.get("is_black_swan"), bool):
        warns.append("black_swan 非法（须为 {is_black_swan: bool, reason: str} 或 null），已置 null")
        data["black_swan"] = None
        return
    if not bs["is_black_swan"]:
        data["black_swan"] = None
        return
    data["black_swan"] = {"is_black_swan": True,
                          "reason": str(bs.get("reason") or "")[:200]}


def _check_verdict_grade(data: dict, warns: list, kind: str = "news",
                         source_text: str = "") -> None:
    """校验 verdict_grade 强度分层（additive 可选字段，全软错不重试）。

    非法枚举→警告+忽略；neutral 带非 null grade→警告+置 null；
    major 但 key_signals 无 severity≥4→警告（grade 与证据强度脱节）；
    未落地语境（2026-12 拆墙：语义字段判定，不再用传闻词表扫原文）：
    LLM 自报 news_meta.freshness=rumor 或 claim_type=expectation/rumor 时，
    verdict_grade 最高 minor、confidence 不得 high（只警告不翻转，由修复轮纠正）。
    """
    unconfirmed = False
    if kind == "news":
        nm = data.get("news_meta")
        if isinstance(nm, dict):
            freshness = nm.get("freshness")
            freshness = freshness.strip().lower() if isinstance(freshness, str) else ""
            claim_type = nm.get("claim_type")
            claim_type = claim_type.strip().lower() if isinstance(claim_type, str) else ""
            unconfirmed = (freshness == "rumor"
                           or claim_type in ("expectation", "rumor"))
    if unconfirmed and (data.get("confidence") or "") == "high":
        warns.append("新闻处于传闻/拟议等未正式落地语境，confidence 应降档（当前 high）")
    if "verdict_grade" not in data:
        if data.get("verdict") in ("bullish", "bearish"):
            warns.append("verdict_grade 缺失（schema 必填）但方向非中性，强度分层缺失")
        return
    grade = data.get("verdict_grade")
    verdict = data.get("verdict", "")
    if grade is None:
        if verdict in ("bullish", "bearish"):
            warns.append("verdict_grade 为 null 但方向非中性，强度分层缺失")
        return
    if grade not in _GRADE_ENUM:
        warns.append(f"verdict_grade 非法枚举: {grade!r}，已忽略")
        data["verdict_grade"] = None
        return
    if verdict == "neutral":
        warns.append("verdict=neutral 时 verdict_grade 应为 null，已置 null")
        data["verdict_grade"] = None
        return
    if grade == "major" and kind == "news":
        sigs = data.get("key_signals") or []
        if not any(isinstance(s, dict) and isinstance(s.get("severity"), int)
                   and s["severity"] >= 4 for s in sigs):
            warns.append("verdict_grade=major 但 key_signals 无 severity≥4，强度与证据脱节")
    if unconfirmed and grade in ("major", "moderate"):
        warns.append(f"新闻处于传闻/拟议等未正式落地语境，verdict_grade 最高应为 minor（当前 {grade}）")


def _direction_anchor_warning(event_type: str, data: dict) -> str:
    """方向锚定软校验（2026-12-24）：制裁/管制/断供类事件以被管制方受损为准定方向。

    事件类型为 sanction_restrict 但 verdict=bullish 且 confidence=high 或 grade=major
    时返回警告文案（留痕不翻转方向、不阻断主链路，也不改 confidence）；否则空串。
    对应 prompt <verdict_grading> 方向锚定：间接受益（国产替代/竞品/出清收益等共振
    叙事）仅结构性对冲，不得把方向翻成相反；若仍判相反方向须说明理由且 confidence
    不得 high。
    """
    if (event_type or "").strip() != "sanction_restrict":
        return ""
    if (data.get("verdict") or "") != "bullish":
        return ""
    conf = data.get("confidence", "")
    grade = data.get("verdict_grade")
    if conf != "high" and grade != "major":
        return ""
    return ("方向锚定校验：事件类型为制裁/管制（sanction_restrict）却判 bullish"
            f"（confidence={conf}, grade={grade}）；该类事件以被管制/被断供方受损为准"
            "（对华管制→bearish），间接受益仅结构性对冲；若确有新硬事实支撑受益主导"
            "须说明理由且 confidence 不得 high，请人工复核")


def _check_probabilities(data: dict, warns: list) -> None:
    """校验 probabilities（全软错：clamp + 警告，不阻断）。

    缺失只警告不阻断——free-text 降级路径本就没有概率，不能因为缺概率把降级结果判死。
    数值归一为两位小数入库，后续 Brier/可靠性分箱依赖它。
    """
    p = data.get("probabilities")
    if p is None:
        warns.append("probabilities 缺失（p_hit/p_big_move），本次研判无法参与概率校准")
        return
    if not isinstance(p, dict):
        warns.append(f"probabilities 非对象: {type(p).__name__}，已忽略")
        data["probabilities"] = None
        return
    for k in _PROB_FIELDS:
        v = p.get(k)
        if v is None:
            warns.append(f"probabilities.{k} 缺失")
            continue
        if isinstance(v, bool):
            warns.append(f"probabilities.{k} 非数值: {v!r}，已丢弃")
            p[k] = None
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            warns.append(f"probabilities.{k} 非数值: {v!r}，已丢弃")
            p[k] = None
            continue
        if not _PROB_MIN <= f <= _PROB_MAX:
            warns.append(f"probabilities.{k} 越界: {f}（契约 {_PROB_MIN}-{_PROB_MAX}），已 clamp")
            f = max(_PROB_MIN, min(_PROB_MAX, f))
        p[k] = round(f, 2)

    # 自洽校验：概率不能与 confidence / 幅度区间打架（只警告，但属可修复软错）
    def _num(key):
        v = p.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    conf = data.get("confidence", "")
    p_hit, p_big = _num("p_hit"), _num("p_big_move")
    if p_hit is not None:
        if conf == "high" and p_hit < 0.5:
            warns.append(f"probabilities.p_hit={p_hit} 与 confidence=high 矛盾"
                         "（高置信却给不到五五开）")
        elif conf == "low" and p_hit > 0.75:
            warns.append(f"probabilities.p_hit={p_hit} 与 confidence=low 矛盾"
                         "（低置信却给高概率）")
    impact = data.get("star50_impact")
    mag = impact.get("magnitude_pct") if isinstance(impact, dict) else None
    if p_big is not None and isinstance(mag, (list, tuple)) and len(mag) == 2:
        try:
            top = max(abs(float(mag[0])), abs(float(mag[1])))
        except (TypeError, ValueError):
            top = None
        if top is not None:
            if top >= _BIG_MOVE_PCT and p_big < 0.3:
                warns.append(f"probabilities.p_big_move={p_big} 与幅度区间上限 {top}% 矛盾"
                             f"（预期有 ≥{_BIG_MOVE_PCT}% 波动却给低概率）")
            elif top < _BIG_MOVE_PCT and p_big > 0.5:
                warns.append(f"probabilities.p_big_move={p_big} 与幅度区间"
                             f"（整体窄于 {_BIG_MOVE_PCT}%）矛盾")


def _estimate_event_age_days(event_time: str, now: date = None) -> int:
    """从原文时间线索保守估算事件发生在几天前（解析不出返回 None，绝不猜）。

    只认明确线索：刚刚/今天→0、昨天→1、前天→2、N小时/分钟前→0、N天前→N、
    N周前→7N、N个月前→30N、绝对日期（YYYY-MM-DD/YYYY年M月D日/M月D日，晚于今天按上一年）。
    未来日期或超过 730 天 → None（不可信线索不参与窗口回拨）。
    """
    if not isinstance(event_time, str) or not event_time.strip():
        return None
    s = event_time.strip()
    today = now or date.today()
    if "刚刚" in s or "今天" in s or "今日" in s:
        return 0
    if "前天" in s or "前日" in s:
        return 2
    if "昨天" in s or "昨日" in s:
        return 1
    if _AGE_HOURS_AGO_RE.search(s):
        return 0
    m = _AGE_DAYS_AGO_RE.search(s)
    if m:
        n = int(m.group(1))
        return n if n <= 730 else None
    m = _AGE_WEEKS_AGO_RE.search(s)
    if m:
        n = int(m.group(1)) * 7
        return n if n <= 730 else None
    m = _AGE_MONTHS_AGO_RE.search(s)
    if m:
        n = int(m.group(1)) * 30
        return n if n <= 730 else None
    m = _AGE_ABS_YMD_RE.search(s)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        age = (today - d).days
        return age if 0 <= age <= 730 else None
    m = _AGE_ABS_MD_RE.search(s)
    if m:
        try:
            d = date(today.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
        if d > today:
            try:
                d = date(today.year - 1, int(m.group(1)), int(m.group(2)))
            except ValueError:
                return None
        age = (today - d).days
        return age if 0 <= age <= 730 else None
    return None


def _check_news_meta(data: dict, warns: list) -> None:
    """校验 news_meta 信息时效/来源/对冲核验（2026-12，additive 可选字段，全软错不重试）。

    缺失 → 保持 None 不警告（旧输出/降级路径无此字段，下游折扣默认 1.0、窗口不动）；
    非对象/空 → 警告 + 置 None；枚举非法 → 警告 + 回落 unknown（不折扣，不误罚）；
    event_age_days 由 event_time 保守解析（解析不出 None）；
    解析出 >20 天却标 new → 强制回落 recycled（疑似旧闻当新事件，超上限旧闻不吃新事件窗口）；
    对冲语义（用户澄清）：存货利好择时投放式对冲（重大利空时放存货对冲 / 低迷市放存货托市），
    hedge_level 缺失/非法 → none 不误罚，hedge_evidence 截断到 120 字；
    语义守门：仅 verdict=bullish 可标对冲，hedge_level 非 none 必须有 hedge_evidence（无依据不折扣），
    hedge_type 非 none 必须有 hedge_level（无等级不折扣）。
    """
    nm = data.get("news_meta")
    if nm is None:
        return
    if not isinstance(nm, dict) or not nm:
        warns.append("news_meta 非对象，已忽略（按无时效/来源信息处理）")
        data["news_meta"] = None
        return
    raw_et = nm.get("event_time")
    event_time = raw_et.strip()[:40] if isinstance(raw_et, str) else ""

    def _enum(key, allowed, fallback="unknown"):
        raw = nm.get(key)
        val = raw.strip().lower() if isinstance(raw, str) else ""
        if val not in allowed:
            warns.append(f"news_meta.{key} 非法枚举: {raw!r}"
                         f"（契约 {'/'.join(sorted(allowed))}），已回落 {fallback}（不折扣）")
            val = fallback
        return val

    freshness = _enum("freshness", _NEWS_META_FRESHNESS_ENUM)
    source_grade = _enum("source_grade", _NEWS_META_SOURCE_ENUM)
    claim_type = _enum("claim_type", _NEWS_META_CLAIM_ENUM)
    raw_hl = nm.get("hedge_level")
    hedge_level = raw_hl.strip().lower() if isinstance(raw_hl, str) else ""
    if not hedge_level:
        hedge_level = "none"                  # 旧输出/缺失：按无对冲处理，不误罚不警告
    elif hedge_level not in _NEWS_META_HEDGE_LEVEL_ENUM:
        warns.append(f"news_meta.hedge_level 非法枚举: {raw_hl!r}"
                     f"（契约 none/mild/strong），已回落 none（不折扣）")
        hedge_level = "none"
    raw_ht = nm.get("hedge_type")
    hedge_type = raw_ht.strip().lower() if isinstance(raw_ht, str) else ""
    if not hedge_type:
        hedge_type = "none"
    elif hedge_type not in _NEWS_META_HEDGE_TYPE_ENUM:
        warns.append(f"news_meta.hedge_type 非法枚举: {raw_ht!r}"
                     f"（契约 none/counter_negative/market_stimulus/both），已回落 none")
        hedge_type = "none"
    raw_he = nm.get("hedge_evidence")
    hedge_evidence = raw_he.strip()[:120] if isinstance(raw_he, str) else ""
    # 语义守门：存货对冲只针对利好；无依据（evidence 空）不折扣；有类型无等级不折扣
    verdict = str(data.get("verdict") or "").strip().lower()
    if hedge_level != "none" and verdict and verdict != "bullish":
        warns.append(f"news_meta.hedge_level={hedge_level!r} 但 verdict={verdict!r}："
                     "存货对冲式投放只适用于利好，已回落 none（不折扣）")
        hedge_level, hedge_type = "none", "none"
    elif hedge_level != "none" and not hedge_evidence:
        warns.append(f"news_meta.hedge_level={hedge_level!r} 但 hedge_evidence 为空："
                     "无依据不标对冲，已回落 none（不折扣）")
        hedge_level, hedge_type = "none", "none"
    elif hedge_type != "none" and hedge_level == "none":
        warns.append(f"news_meta.hedge_type={hedge_type!r} 但 hedge_level=none："
                     "未给对冲等级，已回落 none（不折扣）")
        hedge_type = "none"
    basis = nm.get("basis")
    basis = basis.strip()[:200] if isinstance(basis, str) else ""
    age = _estimate_event_age_days(event_time)
    if age is not None and age > _NEWS_META_STALE_DAYS and freshness == "new":
        warns.append(f"news_meta.event_time 显示事件约 {age} 天前发生，"
                     f"freshness=new 疑似旧闻当新事件，已强制回落 recycled（超 {_NEWS_META_STALE_DAYS} 天旧闻不吃新事件窗口）")
        freshness = "recycled"
    data["news_meta"] = {
        "event_time": event_time,
        "freshness": freshness,
        "source_grade": source_grade,
        "claim_type": claim_type,
        "hedge_level": hedge_level,
        "hedge_type": hedge_type,
        "hedge_evidence": hedge_evidence,
        "event_age_days": age,
        "basis": basis,
    }


def _repairable_warnings(warns: list) -> list:
    """筛出值得重跑一轮修复的软错（幻觉证据 / 概率校准源 / 幅度依据缺失）。"""
    return [w for w in warns if any(m in w for m in _REPAIRABLE_MARKERS)]


def _validate_assessment(data: dict, source_text: str, kind: str = "news") -> tuple:
    """研判输出程序化校验（rubric 一致性不再只靠 prompt 自觉）。

    Returns: (hard_errors, warnings)
      hard_errors — verdict/confidence 非法枚举 → 调用方重试，仍失败降级
      warnings — evidence 不在原文/severity 越界/条数超界 → 透出前端不阻断
    evidence 契约：逐字摘录原文；空串豁免（无原文依据时允许留空）。
    """
    errors, warns = [], []
    if data.get("verdict") not in _VERDICT_ENUM:
        errors.append(f"verdict 非法: {data.get('verdict')!r}")
    if data.get("confidence") not in _CONFIDENCE_ENUM:
        errors.append(f"confidence 非法: {data.get('confidence')!r}")
    _check_verdict_grade(data, warns, kind, source_text)
    _check_trend_view(data, warns)
    _check_materiality_view(data, warns, source_text)
    _check_impact_dims(data, warns)

    src_nows = _norm_ws(source_text)   # 去空白比对，与 next_node 同口径：摘录多打空格不算幻觉

    def _check_evidence(items, label):
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            ev = (it.get("evidence") or "").strip()
            if not ev:
                continue
            if _norm_ws(ev) not in src_nows:
                warns.append(f"{label}[{i}] evidence 未在原文找到逐字依据: {ev[:30]!r}")

    if kind == "news":
        _check_news_meta(data, warns)
        for label in ("risks", "watch_next"):
            if label in data and not isinstance(data.get(label), list):
                warns.append(f"{label} 非数组: {type(data.get(label)).__name__}（契约数组）")
        sigs = data.get("key_signals") or []
        if not 2 <= len(sigs) <= 4:
            warns.append(f"key_signals 条数越界: {len(sigs)}（契约 2-4）")
        for i, s in enumerate(sigs):
            if not isinstance(s, dict):
                continue
            sev = s.get("severity")
            if not isinstance(sev, int) or not 1 <= sev <= 5:
                warns.append(f"key_signals[{i}] severity 越界: {sev!r}（契约 1-5 整数）")
            stype = s.get("type")
            if stype not in _SIGNAL_TYPE_ENUM:
                warns.append(f"key_signals[{i}] type 非法枚举: {stype!r}"
                             "（契约 positive/negative/neutral）")
        _check_evidence(sigs, "key_signals")
        _normalize_verification(data, source_text, warns)
        _normalize_fermentation(data, warns)
        _normalize_chain_relation(data, warns)
        _check_black_swan(data, warns)
        _normalize_next_node(data, warns, source_text)
        _check_star50_impact(data, warns)
        _check_probabilities(data, warns)
    return errors, warns