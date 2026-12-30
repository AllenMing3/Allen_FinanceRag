"""核心数学口径锁与公式网格（一）：calibration 常量大锁 / rule_magnitude / market_term + 方向保护。

防漂移专项，2026-12 用户要求；纯单元，零 LLM、零网络。
改 calibration.py 或公式必须同步更新测试——有意设置的显式审议点。
"""
import math
from datetime import date, timedelta

import pytest

from financial_rag.chart.market import market_regime
from financial_rag.judge import judgment
from financial_rag.judge.judgment import position as position_mod
from financial_rag.judge.judgment.assets import EVENT_TYPES
from financial_rag.judge.judgment.magnitude import (
    aggregate_magnitude_samples,
    kb_magnitude,
    market_term,
    normalize_llm_magnitude,
)
from financial_rag.judge.judgment.position import _chain_position
from financial_rag.judge.judgment.synthesize import (
    _cap_opposing_market_term,
    _signal_discount,
)
from financial_rag.shared import calibration as cal

pytestmark = pytest.mark.unit

_TEXT = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"


def _view(**over):
    """llm_primary 主链路必需输入：LLM 独立重大性语义视图。"""
    v = {"is_material": True, "confidence": "high", "impact_scope": "sector",
         "basis": "板块级硬事实，影响全产业链"}
    v.update(over)
    return v


def _run(structured_over=None, confidence="high", **kwargs):
    """默认 bullish/moderate/policy_regulation 端到端 synthesize 快跑。"""
    structured = {"verdict": "bullish", "verdict_grade": "moderate",
                  "event_type": "policy_regulation",
                  "materiality_view": _view()}
    if structured_over:
        structured.update(structured_over)
    verdict = structured.get("verdict", "bullish")
    return judgment.synthesize(_TEXT, structured, verdict, confidence, **kwargs)


def _mid(r):
    return (r[0] + r[1]) / 2.0


# ---------------------------------------------------------------------------
# 1. calibration 常量大锁：任何数值改动都必须显式改这里（审议点）
# ---------------------------------------------------------------------------

class TestCalibrationLedger:
    """数值口径总账：逐项锁值 + 未登记新常量检测。"""

    EXPECTED = {
        # 重大性门槛
        "MATERIALITY_THRESHOLD": 40,
        "MATERIALITY_NON_SECTOR_OFFSET": 5,
        # 行情/流动性分档
        "REGIME_THRESHOLD_PCT": 10.0,
        "TURNOVER_TREND_THRESHOLD_PCT": 10.0,
        "BETA_BENCHMARK_INDEX": "000300.SH",
        "BETA_FACTOR": 2.8,
        # 幅度融合
        "MAGNITUDE_CAP": 20.0,
        "W_KB": 0.2,
        "W_SELF": 0.8,
        "W_RULE_IN_SELF": 0.5,
        "GRADE_MAG_FACTOR": {"major": 2.0, "moderate": 1.0, "minor": 0.55},
        "REGION_MAG_FACTOR": {"domestic": 0.8, "international": 1.1},
        "DOMESTIC_BULLISH_FACTOR": 0.65,
        "TURNOVER_SUSTAINED_DAYS": 5,
        "TURNOVER_BASELINE_DAYS": 20,
        "TURNOVER_BASELINE_MIN_DAYS": 10,
        "LOW_TURNOVER_FACTOR": 0.85,
        "VOLUME_PRICE_RECENT_DAYS": 5,
        "VOLUME_PRICE_BASELINE_DAYS": 20,
        "VOLUME_PRICE_BASELINE_MIN_DAYS": 10,
        "VOLUME_PRICE_PRICE_THRESHOLD_PCT": 1.0,
        # 仓位定标
        "POSITION_FULL_PCT": 70,
        "POSITION_DOWN_REGIME_CAP_PCT": 25,
        "POSITION_RISK_BUDGET_PCT": 3.5,
        "POSITION_ATR_LOOKBACK": 14,
        "POSITION_STOP_ATR_MULT": 1.5,
        "POSITION_STOP_MIN_PCT": 5.0,
        "POSITION_STOP_MAX_PCT": 15.0,
        "POSITION_LOW_VOLUME_FACTOR": 0.7,
        "POSITION_VOLUME_CAUTION_FACTOR": 0.8,
        "POSITION_VOLUME_CAUTION_LABELS": ("缩量反弹", "放量滞涨", "放量杀跌"),
        "POSITION_MA20_LOOKBACK": 20,
        "POSITION_HIGH_POSITION_DEV_PCT": 8.0,
        "POSITION_HIGH_POSITION_RANGE_PCT": 90.0,
        "POSITION_HIGH_POSITION_RANGE_DEV_PCT": 3.0,
        "POSITION_HIGH_POSITION_FACTOR": 0.8,
        "POSITION_STEP_PCT": 5,
        "POSITION_MIN_PCT": 10,
        "POSITION_CHAIN_VOLUME_CONFIRM_LABELS": ("放量上攻", "温和上涨"),
        "POSITION_CHAIN_WEAKEN_REDUCE_RATIO": 0.5,
        # 低置信 / 窗口
        "LOW_CONF_LLM_U": 0.6,
        "LOW_CONF_RULE_IN_SELF": 0.7,
        "SHORT_WINDOW_BASE_DAYS": 7.0,
        "WINDOW_FACTOR_CAP": 3.0,
        "TERMINAL_DEFAULT_DAYS": 30,
        # 多次取样聚合
        "MAGNITUDE_SAMPLE_EXTRA": 2,
        "MAGNITUDE_SAMPLE_TEMPERATURE": 0.5,
        "MAGNITUDE_SAMPLE_MAX_TOKENS": 300,
        "MAGNITUDE_SAMPLE_TEXT_LIMIT": 2000,
        "MAGNITUDE_SAMPLE_DISAGREE_SPREAD": 0.6,
        "MAGNITUDE_SAMPLE_DISAGREE_U": 0.6,
        # 市场项 g 与方向保护
        "MARKET_TERM_COEF": 0.3,
        "MARKET_TERM_CAP_PCT": 4.0,
        "MARKET_TERM_OPPOSING_CAP_RATIO": 0.7,
        # 语义重大性口径
        "MATERIALITY_POLICIES": ("rule_only", "llm_primary"),
        "MATERIALITY_CONF_SCORE": {"high": 85, "medium": 60, "low": 30},
        "MATERIALITY_CONF_UNCERTAINTY": {"high": 0.0, "medium": 0.5, "low": 1.0},
        "IMPACT_SCOPE_TRANSMISSION": {"sector": 1.0, "industry": 0.8, "company": 0.5},
        "IMPACT_SCOPE_DEFAULT": 0.5,
    }
    # 环境变量可选策略（导入期动态决定，不锁值；值域由 MATERIALITY_POLICIES 约束）
    _DYNAMIC = {"MATERIALITY_POLICY"}

    def test_pinned_constants_unchanged(self):
        changed = []
        for name, expected in self.EXPECTED.items():
            actual = getattr(cal, name)
            if actual != expected:
                changed.append(f"{name}: 期望 {expected!r} 实得 {actual!r}")
        assert not changed, (
            "calibration 数值口径漂移（如为有意调整，请同步更新本账本并注明理由）：\n  "
            + "\n  ".join(changed))

    def test_no_new_unlocked_math_constants(self):
        """新增数学常量必须登记进 EXPECTED——防止绕开账本悄悄加参数。"""
        public_upper = {n for n in vars(cal)
                        if n.isupper() and not n.startswith("_")}
        unlocked = sorted(public_upper - set(self.EXPECTED) - self._DYNAMIC)
        assert not unlocked, (
            f"calibration 出现未登记的数学常量 {unlocked}："
            "请登记到 TestCalibrationLedger.EXPECTED（显式审议点）")

    def test_materiality_policy_domain(self):
        assert cal.MATERIALITY_POLICY in cal.MATERIALITY_POLICIES

    def test_normalize_materiality_policy(self):
        assert cal.normalize_materiality_policy(None) == cal.MATERIALITY_POLICY
        assert cal.normalize_materiality_policy("") == cal.MATERIALITY_POLICY
        assert cal.normalize_materiality_policy("   ") == cal.MATERIALITY_POLICY
        assert cal.normalize_materiality_policy("rule_only") == "rule_only"
        assert cal.normalize_materiality_policy(" LLM_PRIMARY ") == "llm_primary"
        assert cal.normalize_materiality_policy("bogus") == cal.MATERIALITY_POLICY


# ---------------------------------------------------------------------------
# 2. rule_magnitude 公式复算网格
# ---------------------------------------------------------------------------

class TestRuleMagnitudeFormula:
    """规则基线幅度：经验基线×强度×传导×grade×窗口系数，近端 0.35c / 远端 0.4c(1+u)。"""

    @staticmethod
    def _expect(etype, verdict, strength, scope, grade, u, wf):
        """独立复算 rule_magnitude 公式（与实现逐表达式镜像，钉公式形状）。"""
        lo, hi = EVENT_TYPES[etype][2]
        mid = (lo + hi) / 2.0
        intensity = 0.6 + 0.7 * (strength / 100.0)
        factor = cal.IMPACT_SCOPE_TRANSMISSION[scope]
        grade_factor = {"major": 2.0, "moderate": 1.0, "minor": 0.55}.get(grade, 1.0)
        s = 1 if verdict == "bullish" else (-1 if verdict == "bearish" else 0)
        if s == 0:
            w = 0.3 * (1 + u) * wf
            return [round(-w, 2), round(w, 2)]
        center = mid * intensity * factor * grade_factor * wf * s
        half_near = abs(center) * 0.35
        half_far = abs(center) * 0.4 * (1 + u)
        return sorted([round(center - half_near * s, 2),
                       round(center + half_far * s, 2)])

    def test_formula_grid_matches_independent_recompute(self):
        for etype in sorted(EVENT_TYPES):
            for verdict in ("bullish", "bearish", "neutral"):
                for strength in (0, 85):
                    for scope in ("sector", "company"):
                        for grade in ("", "major", "minor"):
                            for u in (0.0, 1.0):
                                for wf in (1.0, 2.07):
                                    mat = {"intensity_score": strength,
                                           "impact_scope": scope}
                                    got = judgment.rule_magnitude(
                                        etype, verdict, mat, uncertainty=u,
                                        grade=grade, window_factor=wf)
                                    exp = self._expect(etype, verdict, strength,
                                                       scope, grade, u, wf)
                                    tag = (f"{etype}/{verdict}/s={strength}/{scope}/"
                                           f"{grade!r}/u={u}/wf={wf}")
                                    assert got == exp, f"{tag}: {got} != {exp}"
                                    assert got[0] <= got[1], tag
                                    if verdict == "bullish":
                                        assert got[0] > 0, tag
                                    elif verdict == "bearish":
                                        assert got[1] < 0, tag
                                    else:
                                        assert got[0] == -got[1], tag

    def test_strength_falls_back_to_score_when_no_intensity(self):
        a = judgment.rule_magnitude(
            "policy_regulation", "bullish",
            {"intensity_score": 45, "impact_scope": "sector"})
        b = judgment.rule_magnitude(
            "policy_regulation", "bullish",
            {"score": 45, "impact_scope": "sector"})
        assert a == b

    def test_zero_range_widens_symmetrically_with_u(self):
        mat = {"intensity_score": 85, "impact_scope": "sector"}
        lo0, hi0 = judgment.rule_magnitude("other", "neutral", mat, uncertainty=0.0)
        lo1, hi1 = judgment.rule_magnitude("other", "neutral", mat, uncertainty=1.0)
        assert (lo0, hi0) == (-0.3, 0.3)
        assert (lo1, hi1) == (-0.6, 0.6)


# ---------------------------------------------------------------------------
# 3. market_term 公式 + 方向保护封顶不变量
# ---------------------------------------------------------------------------

class TestMarketTermAndDirectionGuard:
    """市场项 g = clip(0.3×近20日涨跌%, ±4) round2；反向 g 封顶 = floor(近端×0.7×100)/100 保留 g 符号。"""

    def test_market_term_formula_grid(self):
        for chg in (-100.0, -40.0, -13.33, -12.0, -3.0, 0.0, 3.0, 15.0, 40.0):
            st = {"available": True, "data_source": "user_feed",
                  "regime": "range", "change_pct": chg}
            out = market_term(st)
            exp = round(max(-cal.MARKET_TERM_CAP_PCT,
                            min(cal.MARKET_TERM_CAP_PCT,
                                cal.MARKET_TERM_COEF * float(chg))), 2)
            assert out["pct"] == exp, (chg, out)
            assert out["available"] is True
            assert out["coefficient"] == cal.MARKET_TERM_COEF
            assert out["cap_pct"] == cal.MARKET_TERM_CAP_PCT

    def test_market_term_odd_symmetry(self):
        """g(-x) == -g(x)：反向行情镜像。"""
        for x in (1.5, 3.0, 7.7, 13.33, 15.0, 40.0):
            pos = market_term({"available": True, "change_pct": x})["pct"]
            neg = market_term({"available": True, "change_pct": -x})["pct"]
            assert pos == -neg, x
            assert abs(pos) <= cal.MARKET_TERM_CAP_PCT

    def test_market_term_gating(self):
        """缺席/非法/mock → g=0 诚实缺席不猜。"""
        assert market_term(None)["pct"] == 0.0
        assert market_term("up")["pct"] == 0.0
        assert market_term({})["pct"] == 0.0 and market_term({})["available"] is False
        assert market_term({"available": False, "change_pct": 15.0})["pct"] == 0.0
        assert market_term({"available": True, "change_pct": 15.0,
                            "data_source": "mock"})["pct"] == 0.0
        assert market_term({"available": True, "change_pct": True})["pct"] == 0.0
        assert market_term({"available": True, "change_pct": "15"})["pct"] == 0.0

    def test_opposing_cap_grid_invariants(self):
        """方向保护：反向 g 封顶保留 g 符号、不吃完近端、总区间不翻向。"""
        alphas = ([1.0, 3.0], [0.4, 1.2], [2.5, 6.0],
                  [-3.0, -1.0], [-6.0, -2.5], [-1.2, -0.4])
        gs = (-4.0, -3.6, -0.9, -0.01, 0.0, 0.01, 0.9, 3.6, 4.0)
        for alpha in alphas:
            for verdict in ("bullish", "bearish"):
                s = 1 if verdict == "bullish" else -1
                same_dir = alpha[0] * s > 0 and alpha[1] * s > 0
                for g in gs:
                    applied, capped = _cap_opposing_market_term(g, verdict, alpha)
                    tag = f"{alpha}/{verdict}/g={g}"
                    if g == 0 or g * s >= 0:
                        assert applied == g and capped is False, tag
                    else:
                        near = abs(alpha[0] if s > 0 else alpha[1])
                        cap_abs = math.floor(near * 0.7 * 100) / 100.0
                        if abs(g) <= cap_abs:
                            assert applied == g and capped is False, tag
                        else:
                            assert capped is True, tag
                            # 保留 g 原符号（曾被写成 s*cap_abs 把方向翻反）
                            assert applied == round(math.copysign(cap_abs, g), 2), tag
                            assert applied * g > 0, tag
                            assert abs(applied) < abs(g), tag
                            assert abs(applied) <= 0.7 * near + 1e-9, tag
                    if same_dir and applied:
                        tot = sorted([alpha[0] + applied, alpha[1] + applied])
                        assert tot[0] * s > 0, f"总区间翻向: {tag} → {tot}"

    def test_opposing_cap_sharp_boundary(self):
        """恰好等于封顶值不裁（<=），超出一分钱才裁且向下截断。"""
        g, capped = _cap_opposing_market_term(-0.7, "bullish", [1.0, 3.0])
        assert (g, capped) == (-0.7, False)
        g, capped = _cap_opposing_market_term(-0.71, "bullish", [1.0, 3.0])
        assert capped is True and g == -0.7
        # near=1.01 → 1.01×0.7=0.707 → floor → 0.70（宁少不多）
        g, capped = _cap_opposing_market_term(-0.71, "bullish", [1.01, 3.0])
        assert capped is True and g == -0.7

    def test_neutral_and_illegal_no_cap(self):
        assert _cap_opposing_market_term(-4.0, "neutral", [1.0, 3.0]) == (-4.0, False)
        assert _cap_opposing_market_term(-4.0, "bullish", None) == (-4.0, False)
        assert _cap_opposing_market_term(-4.0, "bullish", [-1.0]) == (-4.0, False)
        assert _cap_opposing_market_term(-4.0, "bullish", ["x", "y"]) == (-4.0, False)
        assert _cap_opposing_market_term(-4.0, "bullish", [0.0, 3.0]) == (-4.0, False)
        assert _cap_opposing_market_term(4.0, "bearish", [-3.0, 0.0]) == (4.0, False)


