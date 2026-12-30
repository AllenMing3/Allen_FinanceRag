"""幅度计算：规则基线 / KB 校准 / LLM 预期校验 / 区间混合。

硬口径：±MAGNITUDE_CAP 上限、grade 乘数、方向性区间非对称（近端承诺方向、远端随不确定度放宽）。
终局口径（2026-12）：规则基线是短期量级，终局累计幅度由调用方传 window_factor 放大。
"""
import statistics

from financial_rag.shared.calibration import (
    DOMESTIC_BULLISH_FACTOR, GRADE_MAG_FACTOR, LOW_CONF_LLM_U, LOW_CONF_RULE_IN_SELF,
    LOW_TURNOVER_FACTOR, MAGNITUDE_SAMPLE_DISAGREE_SPREAD, MARKET_TERM_CAP_PCT,
    MARKET_TERM_COEF, REGION_MAG_FACTOR,
)
from financial_rag.judge.judgment.assets import EVENT_TYPES, MAGNITUDE_CAP
from financial_rag.judge.judgment.rules import transmission_factor

# ---------------------------------------------------------------------------
# 幅度：规则基线 / KB 校准 / LLM 预期 → 20-80 融合（零命中弃权）
# ---------------------------------------------------------------------------

def _sign(verdict: str) -> int:
    return 1 if verdict == "bullish" else (-1 if verdict == "bearish" else 0)


# verdict_grade → 幅度强度乘数：强度分层传导进温度，重大利好与轻微利好必须拉开差距
# 与重大性强度系数并存不合并：重大性 = 证据硬度（规则量），grade = LLM 综合强度判断
# major 1.6→2.0（2026-12 校准：对齐 prompt「major 中心≈moderate 1.5-2 倍」锚点上沿）
# 数值口径统一收拢到 calibration.py（GRADE_MAG_FACTOR），保留旧名别名供旧调用方
_GRADE_MAG_FACTOR = GRADE_MAG_FACTOR

# 新闻来源地域 → 幅度因子（2026-12 用户决策，12-23 加码国内）：国内新闻对科创50 的影响打折
# （新闻天然落后机构、部分情绪已提前消耗 + 媒体侧放大实际影响：利空源受控、利好宣传放大），
# 国际（全球科技/海外政策）新闻传导适当放大。经验初值、非实测；
# 后续按台账分地域战绩（by_region 命中率/幅度偏差）校准。未知/未标注 → 1.0 中性。
_REGION_MAG_FACTOR = REGION_MAG_FACTOR

# 国内利好降级（2026-12 用户拍板，两轮历史回放实证 + 12-23 宣传侧放大加码）：平稳市里国内
# 重大利好实际效果系统性低于预期（2025-11~12 样本 3/3 高估）→ 国内利好额外打折 0.75→0.65；
# 国内利空/中性跟随地域因子 0.9→0.8（12-23 用户：国内新闻整体还要降）。
_DOMESTIC_BULLISH_FACTOR = DOMESTIC_BULLISH_FACTOR


def region_factor(source_region: str, direction: str = "") -> float:
    """来源地域 → 幅度乘数；只认 domestic/international，其余中性 1.0（不擅自调整）。

    direction=bullish 且国内 → 降级因子（历史回放实证，见 _DOMESTIC_BULLISH_FACTOR）；
    缺省 direction 保持旧行为（只按地域），旧调用方不破。
    """
    region = (source_region or "").strip().lower()
    if region == "domestic" and direction == "bullish":
        return _DOMESTIC_BULLISH_FACTOR
    return _REGION_MAG_FACTOR.get(region, 1.0)


def turnover_factor(turnover_state) -> float:
    """长期低量环境折扣（2026-12-23 用户拍板）：利好利空对称下调。

    只认 market.market_turnover_state() 真实 feed 快照且 sustained_low=True；
    缺席/数据不足/mock/旧调用方未传 → 1.0（旧行为逐字节不变）。
    """
    if not isinstance(turnover_state, dict):
        return 1.0
    src = str(turnover_state.get("data_source") or "").strip().lower()
    if (turnover_state.get("available") is True and src != "mock"
            and turnover_state.get("sustained_low") is True):
        return LOW_TURNOVER_FACTOR
    return 1.0


# 低置信响应（2026-12 用户批准：让 LLM 的「没把握」算数）——只 low 档响应，
# high/medium/未知保持旧行为逐字节不变（既有数学锁全走 high 路径）：
#   1) 区间远端放宽：llm_u 0 → 0.6（近端 0.65c 不动，方向承诺不变）
#   2) LLM 侧融合权重下调：侧内规则权重 0.5 → 0.7（没把握的判断少占话语权）
# 经验初值非实测：台账 by_means.confidence 分桶战绩样本积累后据此校准
# 数值口径统一收拢到 calibration.py（LOW_CONF_LLM_U / LOW_CONF_RULE_IN_SELF）


def is_low_confidence(confidence: str) -> bool:
    """LLM 自评置信度是否 low 档（归一化大小写/空白；缺失/非法不算 low）。"""
    return (confidence or "").strip().lower() == "low"


def rule_magnitude(event_type: str, verdict: str, materiality: dict,
                   uncertainty: float = 0.0, grade: str = "",
                   window_factor: float = 1.0) -> list:
    """自研规则幅度：经验基线 × 强度系数 × 影响面传导系数 × grade 乘数，符号取自 verdict。

    方向性区间非对称：方向已由 verdict 判定，不确定的是"动多少"不是"往哪动"——
    近端（方向承诺侧）固定 0.65c 不随不确定度放宽，远端随 u 放宽（0.4c → 0.8c）。
    下限是方向兑现的保守估计（不贴 0），上限宽度传达"我们有多确定"。
    grade 缺失/非法 → 乘数 1.0，回落纯重大性口径（降级路径诚实）。
    中性保持对称 ±0.3(1+u)：无方向承诺，两侧同等放宽。
    window_factor：终局窗口系数（短期基线 → 终局累计的量级换算），默认 1.0 = 旧行为不变；
    非法/非正 → 回落 1.0，不放大也不收窄。
    """
    lo, hi = EVENT_TYPES.get(event_type, EVENT_TYPES["other"])[2]
    mid = (lo + hi) / 2.0
    # llm_primary 语义口径用 intensity_score（confidence → 强度分）；rule_only 无该字段时回落 score
    strength = materiality.get("intensity_score")
    if strength is None:
        strength = materiality.get("score", 0)
    intensity = 0.6 + 0.7 * (strength / 100.0)
    factor = transmission_factor(event_type, materiality)
    grade_factor = _GRADE_MAG_FACTOR.get(grade, 1.0)
    u = max(0.0, min(1.0, uncertainty))
    try:
        wf = float(window_factor)
    except (TypeError, ValueError):
        wf = 1.0
    if wf <= 0:
        wf = 1.0
    s = _sign(verdict)
    if s == 0:
        w = 0.3 * (1 + u) * wf
        return [round(-w, 2), round(w, 2)]
    center = mid * intensity * factor * grade_factor * wf * s
    half_near = abs(center) * 0.35
    half_far = abs(center) * 0.4 * (1 + u)
    # 负方向时近/远端翻转，排序保证 [下限, 上限] 语义
    return sorted([round(center - half_near * s, 2), round(center + half_far * s, 2)])


def kb_magnitude(rule_range: list, kb_support: dict) -> list:
    """KB 侧幅度：规则基线经佐证强度校准（佐证弱 → 保守收窄）。

    零命中不校准（f=1.0）：没有证据 ≠ 利空证据，不应无理由收窄幅度。
    知识库无结构化的历史事件实证幅度，故 KB 侧以校准系数参与，
    此局限在 magnitude_basis 中明示，不假装有历史实证。
    """
    if not kb_support.get("count", 0):
        return list(rule_range)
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


def aggregate_magnitude_samples(samples, verdict: str) -> tuple:
    """多次幅度样本 → 中位数聚合（抗 1 个离群样本，兼作主样本非法时的 retry 补位）。

    每样本先过 normalize_llm_magnitude（非法/越界丢弃，符号按 verdict 归一）；
    lo/hi 各自取中位数（n=2 时即两端点均值），保序；
    spread = (max_mid - min_mid) / max(|median_mid|, 0.1)，n<2 → 0.0；
    spread ≥ MAGNITUDE_SAMPLE_DISAGREE_SPREAD → high_disagreement（融合层抬远端不确定度）。

    Returns: (aggregated_range or None, meta)
    meta: {n, samples, spread, high_disagreement, warnings}
    """
    valid, warns = [], []
    for raw in samples or []:
        r, w = normalize_llm_magnitude(raw, verdict)
        warns.extend(w)
        if r is not None:
            valid.append(r)
    if not valid:
        return None, {"n": 0, "samples": [], "spread": 0.0,
                      "high_disagreement": False, "warnings": warns}
    lo = round(statistics.median(v[0] for v in valid), 2)
    hi = round(statistics.median(v[1] for v in valid), 2)
    if lo > hi:
        lo, hi = hi, lo
    spread = 0.0
    if len(valid) >= 2:
        mids = [_mid(v) for v in valid]
        spread = round((max(mids) - min(mids)) / max(abs(_mid([lo, hi])), 0.1), 3)
    return [lo, hi], {
        "n": len(valid), "samples": valid, "spread": spread,
        "high_disagreement": spread >= MAGNITUDE_SAMPLE_DISAGREE_SPREAD,
        "warnings": warns,
    }


def market_term(regime_state) -> dict:
    """市场状态加性项 g(y)：有界、可解释的行情动量延续项（与事件项 α 同为 %，相加）。

    y = market.market_regime() 快照（只读真实 feed；缺失/available=False/unknown → 0，
    诚实缺席不猜，mock 永不参与）。g = clip(coef × 近20交易日涨跌%, ±cap)：默认终局窗
    30 自然日 ≈ 近 20 交易日，系数是动量延续的保守折算而非拟合。
    经验初值、非实测，待台账 by_regime 分桶战绩校准。
    Returns: {pct, regime, change_pct, coefficient, cap_pct, available}
    """
    regime = "unknown"
    change = None
    ok = False
    if isinstance(regime_state, dict):
        regime = regime_state.get("regime") or "unknown"
        raw_change = regime_state.get("change_pct")
        src = str(regime_state.get("data_source") or "").strip().lower()
        if (regime_state.get("available") is True and src != "mock"
                and isinstance(raw_change, (int, float))
                and not isinstance(raw_change, bool)):
            change = float(raw_change)
            ok = True
    elif isinstance(regime_state, str) and regime_state.strip():
        regime = regime_state.strip().lower()
    g = 0.0
    if ok:
        g = round(max(-MARKET_TERM_CAP_PCT,
                      min(MARKET_TERM_CAP_PCT, MARKET_TERM_COEF * change)), 2)
    return {"pct": g, "regime": regime, "change_pct": change,
            "coefficient": MARKET_TERM_COEF, "cap_pct": MARKET_TERM_CAP_PCT,
            "available": ok}


def _mid(r: list) -> float:
    return (r[0] + r[1]) / 2.0


def _blend(a: list, b: list, wa: float) -> list:
    """按权重混合两个区间（端点分别加权）。"""
    return [round(a[0] * wa + b[0] * (1 - wa), 2),
            round(a[1] * wa + b[1] * (1 - wa), 2)]
