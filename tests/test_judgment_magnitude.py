"""
幅度区间语义锁 — 非对称方向区间 + verdict_grade 强度传导。

病根（2026-12 用户实测"波动范围非常生硬"）：
  1. 区间绕中心对称放宽 → 不确定度高时下限塌到 0.2c 贴 0，
     "预期涨 0.15%~1.31%" 读起来像涨跌随缘的波动带，没有方向承诺
  2. 强度系数有效区间仅 0.88~1.3，verdict_grade 完全未参与幅度生成，
     重大利好与轻微利好的区间重度重叠（政策 45 分 [0.60,2.42] vs 85 分 [1.02,2.92]）

契约：
  - rule_magnitude 方向性区间：近端固定 0.65c（不随 u 放宽），远端 0.4c→0.8c 随 u 放宽
  - bearish 镜像两端恒负且有序；neutral 保持对称 ±0.3(1+u)
  - grade 乘数 major 2.0 / moderate 1.0 / minor 0.55；缺失/非法 → 1.0 回落旧行为
  - synthesize 透传 verdict_grade，trace.magnitude 记 grade_factor，
    major/minor 融合区间中心显著分离（≥1.5 倍）
  - 终局口径：window_factor 缺省 1.0 = 短期基线（旧锁不破）；synthesize 按
    fermentation 终局天数算 sqrt(d/7)、封顶 3.0，star50_impact 锚定终局窗
  - NEWS prompt 幅度指引：两端同号禁跨零 / 下限不贴 0 / grade 幅度锚点

纯单元，零 LLM、零网络。
"""
import pytest

from financial_rag.judge import judgment
from financial_rag.prompts.domain import NEWS_ASSESSMENT_SYSTEM

pytestmark = pytest.mark.unit

_MAT = {"score": 45}  # 规则侧裸口径（rule_only / rule_magnitude 直接调用）
_CENTER = 1.65 * (0.6 + 0.7 * 0.45)  # policy 基线 mid × 强度系数（传导满档 1.0）


def _view(**over):
    """llm_primary 主链路必需输入：LLM 独立重大性语义视图（2026-12 拆墙）。"""
    v = {"is_material": True, "confidence": "high", "impact_scope": "sector",
         "basis": "板块级硬事实，影响全产业链"}
    v.update(over)
    return v


def _mid(r):
    return (r[0] + r[1]) / 2.0


class TestAsymmetricBand:
    def test_bullish_floor_commits_direction(self):
        """u=1 时下限仍为 0.65c，不塌到旧口径的 0.2c 贴 0。"""
        lo, hi = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, uncertainty=1.0)
        assert lo == pytest.approx(0.65 * _CENTER, abs=0.01)
        assert lo > 0.9  # 旧口径此时 lo≈0.30，方向承诺消失

    def test_uncertainty_widens_far_end_only(self):
        """不确定度只放宽远端：下限不动，上限随 u 增大。"""
        lo0, hi0 = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, uncertainty=0.0)
        lo1, hi1 = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, uncertainty=1.0)
        assert lo0 == lo1
        assert hi1 > hi0
        assert hi1 == pytest.approx(1.8 * _CENTER, abs=0.01)

    def test_bearish_mirror_negative_ordered(self):
        """利空镜像：两端恒负、有序，近端（绝对值小）在上限侧。"""
        lo, hi = judgment.rule_magnitude("policy_regulation", "bearish", _MAT, uncertainty=0.5)
        assert lo < hi < 0
        assert hi == pytest.approx(-0.65 * _CENTER, abs=0.01)

    def test_neutral_stays_symmetric(self):
        """中性无方向承诺，保持对称口径不变。"""
        lo, hi = judgment.rule_magnitude("policy_regulation", "neutral", _MAT, uncertainty=1.0)
        assert lo == -hi
        assert hi == pytest.approx(0.6, abs=0.001)


class TestGradeFactor:
    def test_grade_spread_major_vs_minor(self):
        """同重大性下 major/minor 区间中心比 ≈ 2.0/0.55，分层真正传导进温度。"""
        maj = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="major")
        mnr = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="minor")
        assert _mid(maj) / _mid(mnr) == pytest.approx(2.0 / 0.55, rel=0.01)

    def test_grade_missing_or_illegal_fallback(self):
        """缺失/非法 grade → 乘数 1.0，与 moderate 一样回落纯重大性口径。"""
        base = judgment.rule_magnitude("policy_regulation", "bullish", _MAT)
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="") == base
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="bogus") == base
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT, grade="moderate") == base


class TestSynthesizeGradeSeparation:
    def test_major_minor_fused_centers_separate(self):
        """端到端：同类政策新闻 grade=major vs minor，融合区间中心显著分离。"""
        text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

        def run(grade):
            structured = {"verdict": "bullish", "verdict_grade": grade,
                          "event_type": "policy_regulation",
                          "materiality_view": _view()}
            out = judgment.synthesize(text, structured, "bullish", "high")
            assert out["star50_impact"] is not None  # 板块级政策裸命中过门槛
            return out

        maj, mnr = run("major"), run("minor")
        assert _mid(maj["star50_impact"]["magnitude_pct"]) >= 1.5 * _mid(mnr["star50_impact"]["magnitude_pct"])
        assert maj["judgment_trace"]["magnitude"]["grade_factor"] == 2.0
        assert mnr["judgment_trace"]["magnitude"]["grade_factor"] == 0.55
        assert "grade乘数" in maj["star50_impact"]["magnitude_basis"]


class TestWindowFactor:
    def test_default_keeps_short_term_baseline(self):
        """window_factor 缺省 1.0 → 短期规则基线不变（旧锁不破）。"""
        base = judgment.rule_magnitude("policy_regulation", "bullish", _MAT)
        assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT,
                                       window_factor=1.0) == base

    def test_scales_center_and_keeps_shape(self):
        """终局累计 = 短期基线 × 窗口系数：中心线性放大，方向与不对称结构不变。"""
        base = judgment.rule_magnitude("policy_regulation", "bullish", _MAT)
        scaled = judgment.rule_magnitude("policy_regulation", "bullish", _MAT, window_factor=2.0)
        assert scaled[0] == pytest.approx(base[0] * 2.0, abs=0.02)
        assert scaled[1] == pytest.approx(base[1] * 2.0, abs=0.02)
        assert 0 < scaled[0] < scaled[1]
        assert judgment.rule_magnitude("policy_regulation", "bearish", _MAT,
                                       window_factor=2.0) == sorted(
            [-v for v in scaled])   # 利空镜像放大后仍恒负有序

    def test_illegal_falls_back_to_one(self):
        """非数值/非正 → 回落 1.0，不放大也不收窄（降级路径诚实）。"""
        base = judgment.rule_magnitude("policy_regulation", "bullish", _MAT)
        for bad in ("abc", None, 0, -2):
            assert judgment.rule_magnitude("policy_regulation", "bullish", _MAT,
                                           window_factor=bad) == base


class TestTerminalWindowAnchoring:
    def test_synthesize_uses_terminal_window_factor(self):
        """synthesize 按 fermentation 终局天数算窗口系数（sqrt(d/7)、封顶 3.0）并留痕。"""
        text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

        def run(days):
            structured = {"verdict": "bullish", "verdict_grade": "moderate",
                          "event_type": "policy_regulation",
                          "materiality_view": _view(),
                          "fermentation": {"horizon_days": days}}
            out = judgment.synthesize(text, structured, "bullish", "high")
            assert out["star50_impact"] is not None
            return out

        out30, out180 = run(30), run(180)
        m30 = out30["judgment_trace"]["magnitude"]
        assert m30["terminal_days"] == 30
        assert m30["window_factor"] == pytest.approx(2.07, abs=0.001)   # sqrt(30/7)
        assert out180["judgment_trace"]["magnitude"]["window_factor"] == 3.0   # 封顶
        assert out30["star50_impact"]["horizon_days"] == 30
        assert out30["star50_impact"]["horizon_type"] == "calendar"
        assert "窗口系数" in out30["star50_impact"]["magnitude_basis"]
        assert _mid(out180["star50_impact"]["magnitude_pct"]) > _mid(
            out30["star50_impact"]["magnitude_pct"])

    def test_missing_fermentation_falls_back_to_30_days(self):
        """终局天数缺失 → 回落固定 30 自然日（2026-12 用户拍板），不静默当短期窗。"""
        text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"
        out = judgment.synthesize(text, {"verdict": "bullish", "verdict_grade": "moderate",
                                        "event_type": "policy_regulation",
                                        "materiality_view": _view()},
                                  "bullish", "high")
        m = out["judgment_trace"]["magnitude"]
        assert m["terminal_days"] == 30 and m["window_factor"] == pytest.approx(2.07, abs=0.001)
        assert out["star50_impact"]["horizon_days"] == 30


class TestPromptMagnitudeGuidance:
    def test_news_guidance_same_sign_and_grade_anchor(self):
        """LLM 侧幅度指引与代码侧口径对齐：同号禁跨零 / 下限不贴 0 / grade 锚点。"""
        assert "同号" in NEWS_ASSESSMENT_SYSTEM
        assert "跨零区间" in NEWS_ASSESSMENT_SYSTEM
        assert "不要贴 0" in NEWS_ASSESSMENT_SYSTEM
        assert "verdict_grade 强度拉开差距" in NEWS_ASSESSMENT_SYSTEM


class TestLLMPrimaryDecisionConsistency:
    """llm_primary 纯语义决策口径回归锁（2026-12 拆墙）：
    - 无 materiality_view：诚实降级不做重大性放行（无幅度），不回落规则词表
    - 有 view：is_material/confidence/impact_scope 驱动决策、传导与幅度；gate_mismatch 恒 None
    - rule_only 仅作无 LLM 离线降级（词表仅此路径使用）
    """

    text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

    def test_no_view_honest_degrade_no_rule_fallback(self):
        out = judgment.synthesize(
            self.text, {"event_type": "other"}, "bullish", "high", policy="llm_primary")
        mat, trace = out["materiality"], out["judgment_trace"]
        assert mat["is_material"] is False
        assert mat["decided_by"] == "llm_primary"
        assert mat["impact_scope"] == "unknown"
        assert mat["intensity_score"] == 0
        assert out["star50_impact"] is None
        assert trace["decision"]["source"] == "llm_missing_view"
        assert trace["gate_mismatch"] is None
        assert any("materiality_view" in r for r in mat["reasons"])

    def test_view_drives_materiality_scope_and_magnitude(self):
        structured = {
            "event_type": "policy_regulation",
            "materiality_view": _view(is_material=True, confidence="medium",
                                      impact_scope="industry", basis="板块政策"),
        }
        out = judgment.synthesize(self.text, structured, "bullish", "high", policy="llm_primary")
        mat, trace = out["materiality"], out["judgment_trace"]
        assert mat["is_material"] is True
        assert mat["decided_by"] == "llm_primary"
        assert mat["confidence"] == "medium"
        assert mat["impact_scope"] == "industry"
        assert mat["intensity_score"] == 60          # calibration 语义口径（medium=60）
        assert "score" not in mat and "threshold" not in mat
        assert trace["gate_mismatch"] is None
        assert trace["decision"]["source"] == "llm_primary"
        assert trace["decision"]["final"]["is_material"] is True
        assert trace["decision"]["final"]["impact_scope"] == "industry"
        assert trace["transmission_factor"] == pytest.approx(0.8)   # industry → 0.8
        assert out["star50_impact"] is not None
        assert trace["event"]["source"] == "llm"

    def test_view_not_material_no_magnitude(self):
        structured = {
            "event_type": "other",
            "materiality_view": {"is_material": False, "confidence": "low",
                                 "impact_scope": "company", "basis": "仅例行表态"},
        }
        out = judgment.synthesize(self.text, structured, "bullish", "high", policy="llm_primary")
        mat, trace = out["materiality"], out["judgment_trace"]
        assert mat["is_material"] is False
        assert out["star50_impact"] is None
        assert trace["magnitude"]["skipped"] is True
        assert trace["gate_mismatch"] is None
        assert trace["decision"]["final"]["is_material"] is False
        assert trace["decision"]["final"]["event_type"] == "other"

    def test_view_not_material_directional_weak_reference(self):
        """中间档弱参考（2026-12）：非重大但方向明确 → 给规则侧弱幅度参考，
        正式契约不变（star50_impact 仍 None、skipped 仍 True，不建档不入台账）。"""
        structured = {
            "verdict": "bullish", "verdict_grade": "minor",
            "event_type": "other",
            "materiality_view": {"is_material": False, "confidence": "low",
                                 "impact_scope": "company", "basis": "仅例行表态"},
        }
        out = judgment.synthesize(self.text, structured, "bullish", "high", policy="llm_primary")
        ref, trace = out["reference_impact"], out["judgment_trace"]
        assert out["star50_impact"] is None
        assert trace["magnitude"]["skipped"] is True
        assert ref is not None and ref["direction"] == "bullish"
        assert ref["grade"] == "minor"
        assert ref["label"] == "非重大 · 弱幅度参考"
        lo, hi = ref["magnitude_pct"]
        assert 0 < lo < hi
        assert trace["magnitude"]["reference"] == ref
        assert "仅供参考" in ref["note"]
        # 利空镜像：两端恒负且有序
        out_b = judgment.synthesize(self.text, {**structured, "verdict": "bearish"},
                                    "bearish", "high", policy="llm_primary")
        blo, bhi = out_b["reference_impact"]["magnitude_pct"]
        assert blo < bhi < 0

    def test_reference_respects_grade_and_region(self):
        """弱参考沿用正式路径缩放序：grade 拉开差距、国内利好降档因子生效。"""
        def run(verdict, grade, region=""):
            structured = {
                "verdict": verdict, "verdict_grade": grade, "event_type": "other",
                "materiality_view": {"is_material": False, "confidence": "low",
                                     "impact_scope": "company", "basis": "仅例行表态"},
            }
            return judgment.synthesize(self.text, structured, verdict, "high",
                                       policy="llm_primary", source_region=region)

        maj, mnr = run("bullish", "major"), run("bullish", "minor")
        assert _mid(maj["reference_impact"]["magnitude_pct"]) == pytest.approx(
            _mid(mnr["reference_impact"]["magnitude_pct"]) * (2.0 / 0.55), rel=0.02)
        dom = run("bullish", "minor", "domestic")
        assert dom["reference_impact"]["magnitude_pct"][0] == pytest.approx(
            mnr["reference_impact"]["magnitude_pct"][0] * 0.65, abs=0.02)

    def test_reference_absent_for_neutral(self):
        """方向中性/缺失 → 无方向承诺，不给弱参考（reference_impact None）。"""
        structured = {"verdict": "neutral", "event_type": "other",
                      "materiality_view": {"is_material": False, "confidence": "low",
                                           "impact_scope": "company", "basis": "无方向"}}
        out = judgment.synthesize(self.text, structured, "neutral", "high", policy="llm_primary")
        assert out["reference_impact"] is None
        assert "reference" not in out["judgment_trace"]["magnitude"]

    def test_rule_only_offline_degradation_still_works(self):
        """无 LLM 离线降级：词表只在此路径使用，规则门槛照常出幅度。"""
        out = judgment.synthesize(self.text, {"verdict": "bullish"}, "bullish", "high",
                                  policy="rule_only")
        assert out["materiality"]["is_material"] is True
        assert out["materiality"]["decided_by"] == "rule"
        assert out["star50_impact"] is not None
        assert out["judgment_trace"]["decision"]["policy"] == "rule_only"


class TestMarketTermDecomposition:
    """幅度可归因分解：α（事件）+ g（市场状态），加法有界；缺省/行情不足不改旧行为。"""

    text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

    def _run(self, regime):
        structured = {"verdict": "bullish", "verdict_grade": "moderate",
                      "event_type": "policy_regulation",
                      "materiality_view": _view()}
        out = judgment.synthesize(self.text, structured, "bullish", "high",
                                  market_regime=regime)
        assert out["star50_impact"] is not None
        return out

    def test_default_none_keeps_old_behavior(self):
        """缺省 market_regime → g=0，总幅度逐字等于事件项 α，口径文案不追加分解。"""
        out = self._run(None)
        dec = out["star50_impact"]["decomposition"]
        assert dec["market_pct"] == 0.0 and dec["available"] is False
        assert dec["event_pct"] == out["star50_impact"]["magnitude_pct"]
        assert out["judgment_trace"]["magnitude"]["alpha_range"] == dec["event_pct"]
        assert "可归因分解" not in out["star50_impact"]["magnitude_basis"]

    def test_up_regime_adds_bounded_market_term(self):
        """单边上涨（近20日 +15%）→ g=clip(0.3×15, ±4)=+4（同向不封顶），总幅度=α+4，落 trace 与 basis。"""
        out = self._run({"available": True, "regime": "up", "change_pct": 15.0})
        dec = out["star50_impact"]["decomposition"]
        assert dec["market_pct"] == 4.0 and dec["available"] is True
        assert dec["market_raw_pct"] == 4.0 and dec["market_capped"] is False
        total = out["star50_impact"]["magnitude_pct"]
        assert total[0] == pytest.approx(dec["event_pct"][0] + 4.0, abs=0.01)
        assert total[1] == pytest.approx(dec["event_pct"][1] + 4.0, abs=0.01)
        m = out["judgment_trace"]["magnitude"]
        assert m["market_term"] == 4.0 and m["market_regime"] == "up"
        assert m["market_term_raw"] == 4.0 and m["market_term_capped"] is False
        assert m["fused_range"] == total
        assert "可归因分解" in out["star50_impact"]["magnitude_basis"]

    def test_down_regime_opposing_cap_keeps_direction(self):
        """方向保护（2026-12）：下跌市反向 g=clip(0.3×-12)=-3.6 与 bullish 相反 → 封顶为
        -floor(近端α×0.7) 生效、原值落 raw；总区间恒正（方向承诺不翻向），basis/trace 留痕。"""
        out = self._run({"available": True, "regime": "down", "change_pct": -12.0})
        dec = out["star50_impact"]["decomposition"]
        assert dec["market_raw_pct"] == -3.6
        assert dec["market_capped"] is True
        assert -3.6 < dec["market_pct"] < 0
        total = out["star50_impact"]["magnitude_pct"]
        assert 0 < total[0] < total[1]
        assert total[0] == pytest.approx(dec["event_pct"][0] + dec["market_pct"], abs=0.02)
        m = out["judgment_trace"]["magnitude"]
        assert m["market_term"] == dec["market_pct"]
        assert m["market_term_raw"] == -3.6 and m["market_term_capped"] is True
        basis = out["star50_impact"]["magnitude_basis"]
        assert "可归因分解" in basis and "方向保护" in basis

    def test_opposing_cap_keeps_bearish_direction(self):
        """利空镜像：上涨市反向 g=+4 封顶生效，bearish 总区间恒负（上限不翻正）。"""
        structured = {"verdict": "bearish", "verdict_grade": "moderate",
                      "event_type": "policy_regulation",
                      "materiality_view": _view()}
        out = judgment.synthesize(self.text, structured, "bearish", "high",
                                  market_regime={"available": True, "regime": "up",
                                                 "change_pct": 15.0})
        assert out["star50_impact"] is not None
        dec = out["star50_impact"]["decomposition"]
        assert dec["market_raw_pct"] == 4.0 and dec["market_capped"] is True
        assert 0 < dec["market_pct"] < 4.0
        total = out["star50_impact"]["magnitude_pct"]
        assert total[0] < total[1] < 0
        assert total[1] == pytest.approx(dec["event_pct"][1] + dec["market_pct"], abs=0.02)

    def test_opposing_cap_scales_with_small_alpha(self):
        """封顶值随事件项近端缩放：minor 小 α 下跌市仍保方向（|封顶g| 向下截断 ≤ 近端×0.7）。"""
        import math
        structured = {"verdict": "bullish", "verdict_grade": "minor",
                      "event_type": "policy_regulation",
                      "materiality_view": _view()}
        out = judgment.synthesize(self.text, structured, "bullish", "high",
                                  market_regime={"available": True, "regime": "down",
                                                 "change_pct": -12.0})
        assert out["star50_impact"] is not None
        dec = out["star50_impact"]["decomposition"]
        assert dec["market_raw_pct"] == -3.6 and dec["market_capped"] is True
        near = dec["event_pct"][0]
        assert dec["market_pct"] == pytest.approx(
            -math.floor(near * 0.7 * 100) / 100.0, abs=0.001)
        assert dec["market_pct"] > -3.6
        total = out["star50_impact"]["magnitude_pct"]
        assert 0 < total[0] < total[1]

    def test_neutral_direction_not_capped(self):
        """中性无方向承诺 → 不做方向保护：下跌市 g 原样生效（total=α+g，可跨零）。"""
        structured = {"verdict": "neutral", "verdict_grade": "moderate",
                      "event_type": "policy_regulation",
                      "materiality_view": _view()}
        out = judgment.synthesize(self.text, structured, "neutral", "high",
                                  market_regime={"available": True, "regime": "down",
                                                 "change_pct": -12.0})
        assert out["star50_impact"] is not None
        dec = out["star50_impact"]["decomposition"]
        assert dec["market_pct"] == -3.6 and dec["market_capped"] is False
        total = out["star50_impact"]["magnitude_pct"]
        assert total[0] == pytest.approx(dec["event_pct"][0] - 3.6, abs=0.02)
        assert total[1] == pytest.approx(dec["event_pct"][1] - 3.6, abs=0.02)

    def test_unavailable_or_mock_regime_no_term(self):
        """行情不足/缺涨跌/mock 标记 → g=0，诚实缺席不猜。"""
        for bad in ({"available": False, "regime": "unknown"},
                    {"available": True, "regime": "up"},
                    {"available": True, "regime": "up", "change_pct": 20.0,
                     "data_source": "mock"}):
            out = self._run(bad)
            assert out["star50_impact"]["decomposition"]["market_pct"] == 0.0

    def test_cap_and_total_bound(self):
        out = self._run({"available": True, "regime": "range", "change_pct": 3.0})
        assert out["star50_impact"]["decomposition"]["market_pct"] == 0.9
        for v in out["star50_impact"]["magnitude_pct"]:
            assert -judgment.MAGNITUDE_CAP <= v <= judgment.MAGNITUDE_CAP


class TestExcessAlphaAlignment:
    """超额裁决与事件项 α 对齐：超额对照取 event_pct，旧条目无分解回落总幅度。"""

    def test_excess_check_uses_event_alpha(self):
        from financial_rag.tools.analysis.verdict_tools import _magnitude_check
        entry = {"verdict": "bullish", "star50_impact": {
            "magnitude_pct": [5.0, 8.0],
            "decomposition": {"event_pct": [1.0, 4.0], "market_pct": 4.0}}}
        raw = _magnitude_check(entry, 6.0)
        assert raw["expected"] == [5.0, 8.0] and raw["basis"] == "total"
        exc = _magnitude_check(entry, 6.0, use_event_alpha=True)
        assert exc["expected"] == [1.0, 4.0] and exc["basis"] == "event_alpha"
        legacy = {"verdict": "bullish", "star50_impact": {"magnitude_pct": [5.0, 8.0]}}
        old = _magnitude_check(legacy, 6.0, use_event_alpha=True)
        assert old["expected"] == [5.0, 8.0] and old["basis"] == "total"


class TestRegionFactor:
    """国内新闻再降档（2026-12-23）：整体 0.8、利好 0.65；国际 1.1 不变；缺省中性。"""

    text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

    def test_domestic_bullish_and_bearish(self):
        assert judgment.region_factor("domestic", "bullish") == 0.65
        assert judgment.region_factor("domestic", "bearish") == 0.8
        assert judgment.region_factor("domestic") == 0.8
        assert judgment.region_factor("international", "bullish") == 1.1
        assert judgment.region_factor("", "bullish") == 1.0

    def test_synthesize_scales_and_traces(self):
        structured = {"verdict": "bullish", "verdict_grade": "moderate",
                      "event_type": "policy_regulation",
                      "materiality_view": _view()}
        dom = judgment.synthesize(self.text, structured, "bullish", "high",
                                  source_region="domestic")
        assert dom["judgment_trace"]["magnitude"]["region_factor"] == 0.65
        assert "国内利好降级" in dom["star50_impact"]["magnitude_basis"]
        none = judgment.synthesize(self.text, structured, "bullish", "high")
        assert dom["star50_impact"]["magnitude_pct"][0] == pytest.approx(
            none["star50_impact"]["magnitude_pct"][0] * 0.65, abs=0.02)


class TestTurnoverFactor:
    """长期低量环境折扣（2026-12-23）：利好利空对称 0.85；缺席/mock/未触发 → 1.0。"""

    text = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"

    def test_factor_gating(self):
        assert judgment.turnover_factor(None) == 1.0
        assert judgment.turnover_factor({}) == 1.0
        low = {"available": True, "data_source": "user_feed", "sustained_low": True}
        assert judgment.turnover_factor(low) == 0.85
        assert judgment.turnover_factor({**low, "data_source": "mock"}) == 1.0
        assert judgment.turnover_factor({**low, "sustained_low": False}) == 1.0
        assert judgment.turnover_factor({"available": True, "sustained_low": True}) == 0.85

    def test_synthesize_symmetric_discount(self):
        low = {"available": True, "data_source": "user_feed", "sustained_low": True,
               "sustained_days": 5, "sustained_ratio_pct": -17.8}
        for verdict in ("bullish", "bearish"):
            structured = {"verdict": verdict, "verdict_grade": "major",
                          "event_type": "policy_regulation",
                          "materiality_view": _view()}
            base = judgment.synthesize(self.text, structured, verdict, "high")
            out = judgment.synthesize(self.text, structured, verdict, "high",
                                      market_turnover=low)
            assert out["judgment_trace"]["magnitude"]["turnover_factor"] == 0.85
            assert "低量环境折扣" in out["star50_impact"]["magnitude_basis"]
            for b, o in zip(base["star50_impact"]["magnitude_pct"],
                            out["star50_impact"]["magnitude_pct"]):
                assert o == pytest.approx(b * 0.85, abs=0.03)


class TestTurnoverSustainedState:
    """market.market_turnover_state 长期低量判定：近5日均额较此前基线（最多20日）< -10%。"""

    @staticmethod
    def _feed(tmp_path, amounts):
        import json
        rows = [{"date": f"2026-10-{i + 1:02d}", "amount": a} for i, a in enumerate(amounts)]
        p = tmp_path / "turnover.json"
        p.write_text(json.dumps({"turnover": rows}), encoding="utf-8")
        return str(p)

    def test_sustained_low_detected(self, tmp_path):
        from financial_rag.chart.market import market_turnover_state
        st = market_turnover_state(path=self._feed(tmp_path, [16000] * 19 + [13000] * 5))
        assert st["available"] is True and st["data_source"] == "user_feed"
        assert st["sustained_available"] is True and st["sustained_low"] is True
        assert st["recent_avg_amount"] == 13000 and st["baseline_avg_amount"] == 16000
        assert st["sustained_ratio_pct"] == pytest.approx(-18.8, abs=0.1)
        assert st["lookback_days"] == 20

    def test_short_history_honest_absent(self, tmp_path):
        from financial_rag.chart.market import market_turnover_state
        st = market_turnover_state(path=self._feed(tmp_path, [16000] * 5 + [8000] * 5))
        assert st["sustained_available"] is False and st["sustained_low"] is False
        assert st["sustained_ratio_pct"] is None