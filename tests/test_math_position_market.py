"""核心数学口径锁与公式网格（三）：仓位定标 / 事件链仓位 / 行情分档边界 / 多样本幅度聚合。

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
# 5. 仓位定标 build_position_plan 公式网格与不变量
# ---------------------------------------------------------------------------

def _kline(atr=4.0, ma20_dev=None, range_pos=None):
    d = {"available": True, "data_source": "user_feed", "atr_pct": atr}
    if ma20_dev is not None:
        d["ma20_dev_pct"] = ma20_dev
    if range_pos is not None:
        d["range_pos_pct"] = range_pos
    return d


def _plan(**over):
    kw = dict(structured={"verdict": "bullish", "verdict_grade": "major"},
              impact={"direction": "bullish", "magnitude_pct": [1.0, 2.0]},
              confidence="high", anchor_price=1000.0, anchor_date="2026-12-30",
              anchor_source="user_feed", regime="")
    kw.update(over)
    structured = kw.pop("structured")
    impact = kw.pop("impact")
    return judgment.build_position_plan(structured, impact, **kw)


def _round5(x):
    return int(x / 5 + 0.5) * 5


def _tier_of(p):
    return "全仓" if p >= 70 else "重仓" if p >= 50 else "中仓" if p >= 25 else "轻仓试探"


class TestPositionMath:
    """建议仓位：风险预算÷止损（3.5%/stop）受 70×强度×置信度 软上限；修正 ×0.7/×0.8；封顶 70/25。"""

    def test_grade_and_conf_factor_dicts_locked(self):
        assert position_mod.POS_GRADE_FACTOR == {"major": 1.0, "moderate": 0.5, "minor": 0.25}
        assert position_mod.POS_CONF_FACTOR == {"high": 1.0, "medium": 0.7, "low": 0.4}

    def test_formula_grid(self):
        for grade in ("major", "moderate", "minor", "", "bogus"):
            for conf in ("high", "medium", "low", "", "bogus"):
                for direction in ("bullish", "bearish"):
                    for atr in (None, 2.0, 4.0, 20.0):
                        kline = None if atr is None else _kline(atr=atr)
                        plan = _plan(
                            structured={"verdict": direction, "verdict_grade": grade},
                            impact={"direction": direction, "magnitude_pct": [1.0, 2.0]},
                            confidence=conf, kline=kline)
                        tag = f"{grade!r}/{conf!r}/{direction}/atr={atr}"
                        assert plan and plan["ok"] is True, tag
                        gf = {"major": 1.0, "moderate": 0.5, "minor": 0.25}.get(grade, 0.5)
                        cf = {"high": 1.0, "medium": 0.7, "low": 0.4}.get(conf, 0.7)
                        soft = max(10, _round5(70 * gf * cf))
                        if atr is None:
                            stop = 5.0
                        else:
                            stop = round(min(15.0, max(5.0, 1.5 * atr)), 1)
                        risk_pos = 100.0 * 3.5 / stop
                        raw = min(float(soft), risk_pos)
                        exp_pos = max(10, min(70, _round5(raw)))
                        assert plan["base_soft_cap"] == soft, tag
                        assert plan["stop_pct"] == stop, tag
                        assert plan["stop_basis"] == ("fixed" if atr is None else "atr"), tag
                        assert plan["risk_position_pct"] == round(risk_pos, 1), tag
                        assert plan["position_pct"] == exp_pos, tag
                        assert plan["position_pct"] % 5 == 0, tag
                        assert 10 <= plan["position_pct"] <= 70, tag
                        assert plan["cap_pct"] == 70 and plan["down_regime_capped"] is False
                        assert plan["tier"] == _tier_of(plan["position_pct"]), tag
                        sign = 1.0 if direction == "bullish" else -1.0
                        assert plan["target_pct"] == round(sign * 2.0, 2), tag
                        assert plan["far_pct"] == 2.0, tag
                        assert plan["target_price"] == round(1000.0 * (1 + sign * 2.0 / 100), 2)
                        assert plan["stop_price"] == round(1000.0 * (1 - sign * stop / 100), 2)
                        if direction == "bullish":
                            assert plan["stop_price"] < 1000.0 < plan["target_price"], tag
                        else:
                            assert plan["target_price"] < 1000.0 < plan["stop_price"], tag

    def test_down_regime_hard_cap_25(self):
        plan = _plan(regime="down")
        assert plan["cap_pct"] == 25 and plan["down_regime_capped"] is True
        assert plan["position_pct"] == 25
        assert plan["tier"] == "中仓"
        # 下跌封顶是硬上限：即便 raw 很小也取 min(cap, ...) 后再下限 10
        small = _plan(regime="down", confidence="low", structured={
            "verdict": "bullish", "verdict_grade": "minor"})
        assert 10 <= small["position_pct"] <= 25

    def test_modifiers_compound_in_order(self):
        base = _plan(kline=_kline(atr=4.0))
        assert base["position_pct"] == _round5(100.0 * 3.5 / 6.0) == 60
        assert base["modifiers"] == []
        # 长期低量 ×0.7：58.333×0.7=40.833 → 40
        low = _plan(kline=_kline(atr=4.0),
                    turnover={"available": True, "data_source": "user_feed",
                              "sustained_low": True})
        assert [m["key"] for m in low["modifiers"]] == ["sustained_low"]
        assert low["position_pct"] == _round5(100.0 * 3.5 / 6.0 * 0.7) == 40
        # 量价谨慎标签 ×0.8：58.333×0.8=46.667 → 45
        vp = _plan(kline=_kline(atr=4.0),
                   volume_price={"available": True, "data_source": "user_feed",
                                 "label": "放量滞涨"})
        assert [m["key"] for m in vp["modifiers"]] == ["volume_price"]
        assert vp["position_pct"] == _round5(100.0 * 3.5 / 6.0 * 0.8) == 45
        # 追高位（利好且 ma20_dev>=8）×0.8
        hp = _plan(kline=_kline(atr=4.0, ma20_dev=9.0))
        assert [m["key"] for m in hp["modifiers"]] == ["high_position"]
        assert hp["position_pct"] == 45
        # 20日区间 >=90 且 ma20_dev>=3 同样触发；dev<3 不触发
        hp2 = _plan(kline=_kline(atr=4.0, ma20_dev=3.5, range_pos=95.0))
        assert [m["key"] for m in hp2["modifiers"]] == ["high_position"]
        ok = _plan(kline=_kline(atr=4.0, ma20_dev=2.0, range_pos=95.0))
        assert ok["modifiers"] == []
        # 利空不追高：bearish 不触发 high_position
        bear = _plan(structured={"verdict": "bearish", "verdict_grade": "major"},
                     impact={"direction": "bearish", "magnitude_pct": [-2.0, -1.0]},
                     kline=_kline(atr=4.0, ma20_dev=9.0))
        assert bear["modifiers"] == []
        # 三修正连乘：58.333×0.7×0.8×0.8=26.133 → 25
        all3 = _plan(kline=_kline(atr=4.0, ma20_dev=9.0),
                     turnover={"available": True, "data_source": "user_feed",
                               "sustained_low": True},
                     volume_price={"available": True, "data_source": "user_feed",
                                   "label": "放量滞涨"})
        assert len(all3["modifiers"]) == 3
        assert all3["position_pct"] == _round5(
            100.0 * 3.5 / 6.0 * 0.7 * 0.8 * 0.8) == 25
        assert all3["degraded"] is False

    def test_mock_snapshots_never_modify(self):
        plan = _plan(kline=_kline(atr=4.0),
                     turnover={"available": True, "data_source": "mock",
                               "sustained_low": True},
                     volume_price={"available": True, "data_source": "mock",
                                   "label": "放量滞涨"})
        assert plan["modifiers"] == []
        assert plan["factors"]["sustained_low"] is None
        assert plan["factors"]["volume_label"] is None

    def test_degraded_flags(self):
        no_kline = _plan()
        assert no_kline["degraded"] is True and "固定 5%" in no_kline["degraded_reason"]
        mock_anchor = _plan(anchor_source="mock", kline=_kline(atr=4.0))
        assert mock_anchor["degraded"] is True and "模拟数据" in mock_anchor["degraded_reason"]
        assert _plan(kline=_kline(atr=4.0))["degraded"] is False

    def test_honest_absence(self):
        assert judgment.build_position_plan(
            {"verdict": "neutral"}, {"direction": "neutral", "magnitude_pct": [1, 2]},
            anchor_price=1000.0) is None
        assert judgment.build_position_plan(
            {"verdict": "bullish"}, {"direction": "bullish"}, anchor_price=1000.0) is None
        bad_anchor = _plan(anchor_price=0.0)
        assert bad_anchor and bad_anchor["ok"] is False
        bad_mag = _plan(impact={"direction": "bullish", "magnitude_pct": ["x", 1]})
        assert bad_mag and bad_mag["ok"] is False


# ---------------------------------------------------------------------------
# 6. 事件链仓位 _chain_position 复算
# ---------------------------------------------------------------------------

class TestChainPositionMath:
    """事件链：链上限 70（低量×0.7 / 谨慎×0.8 / 下跌封顶 25）；reinforce 增量不超 headroom。"""

    @staticmethod
    def _ctx(pos=30, verdict="bullish", vid="v1"):
        return {"found": True,
                "entries": [{"id": vid, "verdict": verdict, "position_pct": pos}]}

    def _call(self, relation="reinforce", plan_pos=20, direction="bullish",
              pos=30, verdict="bullish", **over):
        kw = dict(sustained_low=False, volume_label=None, is_down=False)
        kw.update(over)
        return _chain_position(
            plan_pos, direction,
            {"relation": relation, "related_verdict_id": "v1"},
            self._ctx(pos=pos, verdict=verdict), **kw)

    def test_reinforce_add_confirm(self):
        out = self._call(volume_label="放量上攻")
        assert out["action"] == "add"
        assert out["chain_cap_pct"] == 70
        assert out["existing_position_pct"] == 30
        assert out["headroom_pct"] == 40
        assert out["incremental_pct"] == 20
        assert out["recommended_total_pct"] == 50
        assert out["volume_confirm"] == "confirm"

    def test_volume_states_and_caps(self):
        # 量能缺席（None）→ unknown 不惩罚，可加仓
        unk = self._call(volume_label=None)
        assert unk["volume_confirm"] == "unknown" and unk["action"] == "add"
        # 谨慎标签「缩量反弹」→ 非确认 + 链上限 ×0.8 → round5(56)=55
        warn = self._call(volume_label="缩量反弹")
        assert warn["volume_confirm"] == "unconfirmed"
        assert warn["chain_cap_pct"] == 55
        assert warn["action"] == "hold" and warn["incremental_pct"] == 0
        assert warn["recommended_total_pct"] == 30
        # 低量环境下即便「放量上攻」也非确认，链上限 ×0.7 → round5(49)=50
        low = self._call(volume_label="放量上攻", sustained_low=True, pos=20)
        assert low["volume_confirm"] == "unconfirmed"
        assert low["chain_cap_pct"] == 50
        assert low["action"] == "hold"

    def test_reinforce_headroom_and_full_cap(self):
        # 已有 60，上限 70 → 本次最多加 10（即使 plan_pos=50）
        out = self._call(plan_pos=50, pos=60, volume_label="放量上攻")
        assert out["headroom_pct"] == 10
        assert out["incremental_pct"] == 10
        assert out["recommended_total_pct"] == 70
        # 满仓 → hold
        full = self._call(plan_pos=20, pos=70, volume_label="放量上攻")
        assert full["action"] == "hold" and full["incremental_pct"] == 0
        assert full["recommended_total_pct"] == 70

    def test_weaken_halves_existing(self):
        out = self._call(relation="weaken", pos=30)
        assert out["action"] == "reduce"
        assert out["incremental_pct"] == 0
        assert out["recommended_total_pct"] == _round5(30 * 0.5) == 15
        out2 = self._call(relation="weaken", pos=55)
        assert out2["recommended_total_pct"] == _round5(55 * 0.5) == 30

    def test_override_resets_to_new_plan(self):
        out = self._call(relation="override", plan_pos=40, pos=30)
        assert out["action"] == "reset"
        assert out["incremental_pct"] == 40
        assert out["recommended_total_pct"] == 40
        # 新事件超过链上限 → 按上限
        big = self._call(relation="override", plan_pos=90, pos=30)
        assert big["incremental_pct"] == 70 and big["recommended_total_pct"] == 70

    def test_down_regime_cap_and_over_limit(self):
        out = self._call(pos=30, volume_label="放量上攻", is_down=True)
        assert out["chain_cap_pct"] == 25
        assert out["existing_raw_pct"] == 30
        assert out["existing_position_pct"] == 25
        assert out["headroom_pct"] == 0
        assert out["action"] == "hold"
        assert "已超上限" in out["note"]

    def test_legacy_context_without_entries(self):
        out = _chain_position(
            20, "bullish",
            {"relation": "reinforce", "related_verdict_id": "v1"},
            {"found": True, "count": 2, "existing_position_pct": 20},
            sustained_low=False, volume_label="温和上涨", is_down=False)
        assert out["existing_count"] == 2
        assert out["existing_position_pct"] == 20
        assert out["incremental_pct"] == 20
        assert out["recommended_total_pct"] == 40

    def test_guard_returns_none(self):
        kw = dict(sustained_low=False, volume_label=None, is_down=False)
        assert _chain_position(20, "bullish", None, self._ctx(), **kw) is None
        assert _chain_position(20, "bullish",
                               {"relation": "bogus", "related_verdict_id": "v1"},
                               self._ctx(), **kw) is None
        assert _chain_position(20, "bullish",
                               {"relation": "reinforce", "related_verdict_id": "v1"},
                               {"found": False}, **kw) is None
        assert _chain_position(20, "bullish",
                               {"relation": "reinforce", "related_verdict_id": "v1"},
                               {"found": True, "count": 0}, **kw) is None
        # reinforce 方向不匹配（在途是 bullish，新研判 bearish）→ 无同向链
        assert _chain_position(
            20, "bearish", {"relation": "reinforce", "related_verdict_id": "v1"},
            self._ctx(verdict="bullish"), **kw) is None


# ---------------------------------------------------------------------------
# 7. 行情分档 market_regime ±10% 边界数学
# ---------------------------------------------------------------------------

class TestRegimeBoundaryMath:
    """market_regime：近 20 交易日涨跌 round2 后 >=+10 up / <=-10 down / else range；满 21 行才判。"""

    @staticmethod
    def _write(tmp_path, closes, code="000688.SH"):
        import json
        base = date(2026, 1, 1)
        rows = [{"date": (base + timedelta(days=i)).isoformat(), "close": c}
                for i, c in enumerate(closes)]
        p = tmp_path / "feed.json"
        p.write_text(json.dumps({code: rows}), encoding="utf-8")
        return str(p)

    def test_threshold_boundaries(self, tmp_path):
        cases = (([100.0] * 20 + [110.0], "up", 10.0),
                 ([100.0] * 20 + [109.99], "range", 9.99),
                 ([100.0] * 20 + [90.0], "down", -10.0),
                 ([100.0] * 20 + [90.01], "range", -9.99))
        for closes, regime, change in cases:
            st = market_regime("000688.SH", path=self._write(tmp_path, closes))
            assert st["regime"] == regime, (closes[-1], st)
            assert st["available"] is True
            assert st["data_source"] == "user_feed"
            assert st["change_pct"] == change
            assert st["lookback_days"] == 20

    def test_round_before_classify_float_noise(self, tmp_path):
        """先 round(2) 再判档：(3.3/3.0-1) 浮点误差不得把 +10% 甩进 range。"""
        st = market_regime("000688.SH",
                           path=self._write(tmp_path, [3.0] * 20 + [3.3]))
        assert st["change_pct"] == 10.0
        assert st["regime"] == "up"

    def test_insufficient_rows_honest_unknown(self, tmp_path):
        st = market_regime("000688.SH", path=self._write(tmp_path, [100.0] * 20))
        assert st["regime"] == "unknown"
        assert st["available"] is False
        assert st["data_source"] == "absent"

    def test_as_of_cutoff_recomputes_window(self, tmp_path):
        # 前 21 天横盘（as_of 当日 → range），随后 21 天爬坡（全量 → up）
        closes = [100.0] * 21 + [100.0 + 5.0 * i for i in range(1, 22)]
        p = self._write(tmp_path, closes)
        full = market_regime("000688.SH", path=p)
        assert full["regime"] == "up"
        early = market_regime("000688.SH", path=p,
                              as_of=(date(2026, 1, 1) + timedelta(days=20)).isoformat())
        assert early["regime"] == "range" and early["change_pct"] == 0.0
        # as_of 前不足 21 行 → unknown
        too_early = market_regime(
            "000688.SH", path=p,
            as_of=(date(2026, 1, 1) + timedelta(days=19)).isoformat())
        assert too_early["regime"] == "unknown"


# ---------------------------------------------------------------------------
# 8. 多次幅度取样聚合 aggregate_magnitude_samples / 区间校验
# ---------------------------------------------------------------------------

class TestAggregateSamples:
    """聚合：每样本先校验归一（符号按 verdict、>±20 丢弃），lo/hi 取中位数，spread≥0.6 高分歧。"""

    def test_outlier_resistant_median_and_spread(self):
        agg, meta = aggregate_magnitude_samples(
            [[1.0, 3.0], [1.2, 3.2], [10.0, 15.0]], "bullish")
        assert agg == [1.2, 3.2]
        assert meta["n"] == 3
        # mids: 2.0 / 2.2 / 12.5 → spread=(12.5-2.0)/2.2=4.7727… → round3
        assert meta["spread"] == round((12.5 - 2.0) / 2.2, 3) == 4.773
        assert meta["high_disagreement"] is True

    def test_small_spread_no_disagreement(self):
        agg, meta = aggregate_magnitude_samples(
            [[1.0, 3.0], [1.5, 3.5], [1.2, 3.2]], "bullish")
        assert agg == [1.2, 3.2]
        assert meta["spread"] == round((2.5 - 2.0) / 2.2, 3) == 0.227
        assert meta["high_disagreement"] is False

    def test_disagreement_flag_matches_threshold(self):
        for samples in ([[1.0, 3.0], [1.5, 3.5], [1.2, 3.2]],
                        [[1.0, 3.0], [1.2, 3.2], [10.0, 15.0]]):
            _, meta = aggregate_magnitude_samples(samples, "bullish")
            assert meta["high_disagreement"] == (
                meta["spread"] >= cal.MAGNITUDE_SAMPLE_DISAGREE_SPREAD)

    def test_bearish_symbol_normalization(self):
        agg, meta = aggregate_magnitude_samples([[1.0, 3.0]], "bearish")
        assert agg == [-3.0, -1.0]
        assert meta["n"] == 1 and meta["spread"] == 0.0
        assert meta["high_disagreement"] is False

    def test_mixed_sign_and_reversed_bounds_normalized(self):
        # [-2,-4] → 颠倒交换 [-4,-2] → bullish 符号归一 [2,4]
        r, _ = normalize_llm_magnitude([-2.0, -4.0], "bullish")
        assert r == [2.0, 4.0]
        agg, _ = aggregate_magnitude_samples([[-2.0, -4.0], [1.0, 3.0]], "bullish")
        assert agg == [1.5, 3.5]
        # 整体负向区间 [-7,-5] 在 bullish 下归一为 [5,7]
        agg2, _ = aggregate_magnitude_samples([[-7.0, -5.0]], "bullish")
        assert agg2 == [5.0, 7.0]

    def test_invalid_samples_dropped(self):
        agg, meta = aggregate_magnitude_samples(
            [[0.0, 25.0], "bad", None, [1.0]], "bullish")
        assert agg is None and meta["n"] == 0
        assert meta["high_disagreement"] is False and meta["spread"] == 0.0
        agg2, meta2 = aggregate_magnitude_samples(
            [[0.0, 25.0], [1.0, 2.0]], "bullish")
        assert agg2 == [1.0, 2.0] and meta2["n"] == 1
        assert aggregate_magnitude_samples([], "bullish")[0] is None

    def test_normalize_llm_magnitude_contract(self):
        assert normalize_llm_magnitude([0.0, 20.0], "bullish")[0] == [0.0, 20.0]
        assert normalize_llm_magnitude([0.0, 20.01], "bullish")[0] is None
        assert normalize_llm_magnitude([-20.0, 20.0], "neutral")[0] == [-20.0, 20.0]
        r, w = normalize_llm_magnitude([-5.0, -1.0], "bullish")
        assert r == [1.0, 5.0] and w  # 符号与方向不一致 → 归一 + 留 warning
        r2, _ = normalize_llm_magnitude([1.0, 5.0], "bearish")
        assert r2 == [-5.0, -1.0]
        r3, w3 = normalize_llm_magnitude([3.2, 1.2], "bullish")
        assert r3 == [1.2, 3.2] and w3
        assert normalize_llm_magnitude(None, "bullish")[0] is None
        assert normalize_llm_magnitude("bad", "bullish")[0] is None

    def test_kb_magnitude_zero_hit_no_calibration(self):
        """KB 零命中 f=1.0 恒等；有命中 f=0.6+0.6×score/100。"""
        base = [1.0, 3.0]
        assert kb_magnitude(base, {"count": 0, "score": 5}) == base
        assert kb_magnitude(base, {"count": 2, "score": 50}) == [
            round(1.0 * 0.9, 2), round(3.0 * 0.9, 2)]
        assert kb_magnitude(base, {"count": 1, "score": 100}) == [
            round(1.0 * 1.2, 2), round(3.0 * 1.2, 2)]
