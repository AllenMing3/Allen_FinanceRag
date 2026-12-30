"""核心数学口径锁与公式网格（二）：synthesize 融合法则、不确定性、置信度、信号折扣、缩放链与窗口系数。

防漂移专项，2026-12 用户要求；纯单元，零 LLM、零网络。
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
# 4. synthesize 融合法则：权重 / 混合 / 不确定性 / 置信度 / 信号折扣 / 缩放序
# ---------------------------------------------------------------------------

class TestSynthesizeFusionLaws:
    """融合总装：KB 20%（零命中弃权）+ 自研/LLM 80%（侧内各半）；缩放严格按序。"""

    def test_no_kb_abstains_and_half_half_blend(self):
        out = _run({"star50_impact": {"magnitude_pct": [1.5, 3.0]}})
        tr, m = out["judgment_trace"], out["judgment_trace"]["magnitude"]
        impact = out["star50_impact"]
        assert tr["weights"] == {"kb": 0.0, "self": 1.0,
                                 "rule_in_self": 0.5, "kb_abstain": True}
        r, l, s = m["rule_range"], m["llm_range"], m["self_range"]
        assert l == [1.5, 3.0]
        assert s == [round(r[0] * 0.5 + l[0] * 0.5, 2),
                     round(r[1] * 0.5 + l[1] * 0.5, 2)]
        # 无 KB、无地域/低量/信号折扣、无市场项 → 融合即 α 即最终
        assert m["alpha_range"] == s
        assert m["fused_range"] == s
        assert impact["magnitude_pct"] == m["fused_range"]
        assert impact["decomposition"]["event_pct"] == m["alpha_range"]

    def test_kb_weight_and_blend_law(self):
        out = _run({"star50_impact": {"magnitude_pct": [1.5, 3.0]}},
                   kb_sources=[{"score": 0.9, "content": "x"}],
                   kb_search_info={"threshold": 1.0, "top_scores": [0.9]})
        tr, m = out["judgment_trace"], out["judgment_trace"]["magnitude"]
        assert tr["weights"]["kb"] == 0.2 and tr["weights"]["self"] == 0.8
        assert tr["weights"]["kb_abstain"] is False
        # KB 佐证分公式：30 + round(15×min(2, top/threshold)) + round(20×min(1, n/3))
        ratio = min(2.0, 0.9 / 1.0)
        exp_kb_score = 30 + round(15 * ratio) + round(20 * min(1.0, 1 / 3.0))
        assert tr["kb"]["score"] == exp_kb_score
        # KB 侧幅度 = 规则基线 × (0.6 + 0.6×kb_score/100)
        f = 0.6 + 0.6 * (exp_kb_score / 100.0)
        r, k, s = m["rule_range"], m["kb_range"], m["self_range"]
        assert k == [round(r[0] * f, 2), round(r[1] * f, 2)]
        assert m["fused_range"] == [round(k[0] * 0.2 + s[0] * 0.8, 2),
                                    round(k[1] * 0.2 + s[1] * 0.8, 2)]

    def test_low_confidence_downgrades_rule_in_self(self):
        out = _run({"star50_impact": {"magnitude_pct": [1.5, 3.0]},
                    "materiality_view": _view(confidence="low",
                                              key_numbers=[{"value": "100", "why": "x"}])},
                   confidence="low")
        tr, m = out["judgment_trace"], out["judgment_trace"]["magnitude"]
        assert tr["weights"]["rule_in_self"] == 0.7
        assert m["low_conf_adjusted"] is True
        r, l, s = m["rule_range"], m["llm_range"], m["self_range"]
        assert s == [round(r[0] * 0.7 + l[0] * 0.3, 2),
                     round(r[1] * 0.7 + l[1] * 0.3, 2)]
        # low 且给了幅度 → margin_u=1.0, quant_u=0（有 key_numbers）, llm_u=0.6
        assert m["uncertainty"] == round(0.5 * 1.0 + 0.2 * 0.0 + 0.3 * 0.6, 3) == 0.68

    def test_uncertainty_formula_grid(self):
        """不确定度 = round(0.5×margin_u + 0.2×quant_u + 0.3×llm_u, 3)。"""
        conf_u = {"high": 0.0, "medium": 0.5, "low": 1.0}
        nums = [{"value": "100", "why": "x"}]
        # (view_conf, has_numbers, has_range)
        for conf in ("high", "medium", "low"):
            for has_nums in (True, False):
                for has_range in (True, False):
                    over = {"materiality_view": _view(
                        confidence=conf, key_numbers=nums if has_nums else [])}
                    if has_range:
                        over["star50_impact"] = {"magnitude_pct": [1.5, 3.0]}
                    out = _run(over, confidence=conf)
                    margin_u = conf_u[conf]
                    quant_u = 0.0 if has_nums else 1.0
                    if not has_range:
                        llm_u = 1.0
                    else:
                        llm_u = 0.6 if conf == "low" else 0.0
                    exp = round(0.5 * margin_u + 0.2 * quant_u + 0.3 * llm_u, 3)
                    got = out["judgment_trace"]["magnitude"]["uncertainty"]
                    tag = f"conf={conf} nums={has_nums} range={has_range}"
                    assert got == exp, f"{tag}: {got} != {exp}"

    def test_high_disagreement_raises_far_uncertainty(self):
        out = _run({"star50_impact": {
            "magnitude_pct": [1.5, 3.0],
            "magnitude_sampling": {"n": 3, "spread": 0.9,
                                   "high_disagreement": True}},
            "materiality_view": _view(confidence="high",
                                      key_numbers=[{"value": "100", "why": "x"}])})
        m = out["judgment_trace"]["magnitude"]
        assert m["high_disagreement_adjusted"] is True
        assert m["uncertainty"] == round(0.5 * 0.0 + 0.2 * 0.0 + 0.3 * 0.6, 3) == 0.18

    def test_confidence_formula_and_missing_range_penalty(self):
        # 有幅度：conf = w_kb×kb + w_self×(0.5×rule_q + 0.5×llm_conf)，无惩罚
        out = _run({"star50_impact": {"magnitude_pct": [1.5, 3.0]}})
        tr = out["judgment_trace"]
        exp = round(1.0 * (0.5 * tr["rule"]["score"] + 0.5 * 85), 1)
        assert tr["confidence_score"] == exp
        # 重大但无幅度：额外 -10
        out2 = _run()
        tr2 = out2["judgment_trace"]
        exp2 = round(max(0.0, 1.0 * (0.5 * tr2["rule"]["score"] + 0.5 * 85) - 10), 1)
        assert tr2["confidence_score"] == exp2
        assert out2["judgment_trace"]["magnitude"]["degraded"] is True

    def test_confidence_label_and_llm_score_boundaries(self):
        assert judgment.confidence_label(80) == "high"
        assert judgment.confidence_label(79.9) == "medium"
        assert judgment.confidence_label(55) == "medium"
        assert judgment.confidence_label(54.9) == "low"
        assert judgment.llm_confidence_score("high") == 85
        assert judgment.llm_confidence_score("medium") == 60
        assert judgment.llm_confidence_score("low") == 30
        assert judgment.llm_confidence_score("bogus") == 40
        assert judgment.llm_confidence_score("") == 40

    def test_signal_discount_table_and_floor(self):
        assert _signal_discount(None) == (1.0, [])
        assert _signal_discount({}) == (1.0, [])
        assert _signal_discount({"freshness": "recycled"}) == (0.6, [("旧闻重炒", 0.6)])
        assert _signal_discount({"freshness": "rumor"}) == (0.5, [("传闻未证实", 0.5)])
        assert _signal_discount({"source_grade": "anonymous"}) == (0.6, [("匿名/未具名信源", 0.6)])
        assert _signal_discount({"claim_type": "rumor"}) == (0.6, [("待证实传闻", 0.6)])
        assert _signal_discount({"hedge_level": "mild"}) == (0.85, [("疑似对冲式投放", 0.85)])
        assert _signal_discount({"hedge_level": "strong"}) == (0.6, [("明显对冲式投放", 0.6)])
        # 多信号乘积，下限 0.3
        assert _signal_discount({"freshness": "recycled",
                                 "source_grade": "anonymous"})[0] == 0.36
        assert _signal_discount({"freshness": "rumor", "source_grade": "anonymous",
                                 "claim_type": "rumor",
                                 "hedge_level": "strong"})[0] == 0.3
        assert _signal_discount({"freshness": "unknown",
                                 "source_grade": "unknown"}) == (1.0, [])

    def test_signal_discount_scales_alpha_and_confidence(self):
        base = _run()["judgment_trace"]
        disc = _run({"news_meta": {"freshness": "recycled"}})["judgment_trace"]
        assert disc["magnitude"]["signal_discount"] == 0.6
        for b, d in zip(base["magnitude"]["alpha_range"],
                        disc["magnitude"]["alpha_range"]):
            assert d == round(b * 0.6, 2)
        delta = base["confidence_score"] - disc["confidence_score"]
        assert delta == pytest.approx((1 - 0.6) * 40.0, abs=0.11)

    def test_scaling_order_region_then_turnover_then_signals(self):
        """缩放严格按序：融合 → 地域 rf → 低量 tf → 信号折扣 sig（每步 round2 + 逆序排序）。"""
        base = _run()["judgment_trace"]["magnitude"]["alpha_range"]
        low = {"available": True, "data_source": "user_feed", "sustained_low": True}
        out = _run({"news_meta": {"freshness": "recycled"}},
                   source_region="domestic", market_turnover=low)
        m = out["judgment_trace"]["magnitude"]
        assert m["region_factor"] == 0.65
        assert m["turnover_factor"] == 0.85
        assert m["signal_discount"] == 0.6
        exp = base
        for fac in (0.65, 0.85, 0.6):
            exp = sorted(round(v * fac, 2) for v in exp)
        assert m["alpha_range"] == exp

    def test_alpha_capped_by_magnitude_cap(self):
        """极端参数：地域/窗口放大后 α 仍受 ±MAGNITUDE_CAP 硬封顶且保序。"""
        out = _run({"verdict_grade": "major",
                    "fermentation": {"horizon_days": 500}},
                   source_region="international")
        impact = out["star50_impact"]
        for v in impact["magnitude_pct"]:
            assert -cal.MAGNITUDE_CAP <= v <= cal.MAGNITUDE_CAP
        assert impact["magnitude_pct"][0] <= impact["magnitude_pct"][1]

    def test_window_factor_formula(self):
        for days, exp in ((30, round(math.sqrt(30 / 7.0), 3)),
                          (7, 1.0),
                          (1, round(math.sqrt(1 / 7.0), 3)),
                          (180, 3.0),
                          (100000, 3.0)):
            out = _run({"fermentation": {"horizon_days": days}})
            m = out["judgment_trace"]["magnitude"]
            assert m["terminal_days"] == days
            assert m["window_factor"] == exp, days




# ---------------------------------------------------------------------------
# 4b. 缩放链单一来源 + 随机组合不变量
# ---------------------------------------------------------------------------

class TestScaleChainAndRandomizedInvariants:
    """trace.scale_chain 是缩放链单一真相源；随机组合下方向/上下界/区间不倒挂。"""

    def test_trace_exposes_scale_chain_single_source(self):
        out = _run({"star50_impact": {"magnitude_pct": [1.5, 3.0]},
                    "news_meta": {"freshness": "recycled"}},
                   source_region="domestic",
                   market_turnover={"available": True, "data_source": "user_feed",
                                    "sustained_low": True})
        m = out["judgment_trace"]["magnitude"]
        chain = m["scale_chain"]
        assert [c["key"] for c in chain] == ["fused", "region", "turnover", "signals"]
        assert chain[-1]["range"] == m["alpha_range"]
        assert out["star50_impact"]["decomposition"]["event_pct"] == m["alpha_range"]
        assert m["fused_range"] == out["star50_impact"]["magnitude_pct"]

    def test_randomized_invariants(self):
        import random
        rng = random.Random(20261230)
        for _ in range(150):
            verdict = rng.choice(("bullish", "bearish", "neutral"))
            grade = rng.choice(("major", "moderate", "minor", ""))
            conf = rng.choice(("high", "medium", "low"))
            scope = rng.choice(("sector", "industry", "company", "unknown"))
            lo, hi = sorted([round(rng.uniform(0.2, 10), 2), round(rng.uniform(0.2, 10), 2)])
            mag = [-hi, -lo] if verdict == "bearish" else ([0.0, hi] if verdict == "neutral" else [lo, hi])
            is_mat = rng.choice((True, True, True, False))
            structured = {
                "verdict": verdict, "verdict_grade": grade,
                "event_type": rng.choice(sorted(EVENT_TYPES)),
                "materiality_view": _view(confidence=conf, impact_scope=scope, is_material=is_mat),
                "star50_impact": {"magnitude_pct": mag},
            }
            if rng.random() < 0.3:
                structured["news_meta"] = {
                    "freshness": rng.choice(("new", "recycled", "rumor")),
                    "claim_type": rng.choice(("fact", "expectation", "rumor")),
                    "hedge_level": rng.choice(("none", "mild", "strong")),
                }
            regime = None
            if rng.random() < 0.8:
                regime = {"available": True, "data_source": "user_feed", "regime": "range",
                          "change_pct": round(rng.uniform(-25, 25), 2)}
            turnover = None
            if rng.random() < 0.4:
                turnover = {"available": True, "data_source": "user_feed",
                            "sustained_low": rng.choice((True, False))}
            out = judgment.synthesize(
                _TEXT, structured, verdict, conf,
                source_region=rng.choice(("", "domestic", "international")),
                market_regime=regime, market_turnover=turnover)
            impact = out["star50_impact"]
            if not is_mat:
                assert impact is None
                continue
            assert impact is not None
            rng2 = impact["magnitude_pct"]
            assert -cal.MAGNITUDE_CAP <= rng2[0] <= rng2[1] <= cal.MAGNITUDE_CAP
            if verdict == "bullish":
                assert rng2[0] > 0, (structured, rng2)
            elif verdict == "bearish":
                assert rng2[1] < 0, (structured, rng2)
            m = out["judgment_trace"]["magnitude"]
            assert [c["key"] for c in m["scale_chain"]] == ["fused", "region", "turnover", "signals"]
            assert m["scale_chain"][-1]["range"] == m["alpha_range"]
            assert impact["decomposition"]["event_pct"] == m["alpha_range"]
