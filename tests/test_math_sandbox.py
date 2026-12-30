"""单条新闻数学层沙盘回归（sandbox.py）：被拦截也能演练、缩放链与 trace 一致。

纯单元，零 LLM、零网络。
"""
import json

import pytest

from financial_rag.judge.judgment.sandbox import format_report, main, run_sandbox

pytestmark = pytest.mark.unit

_STRONG_POLICY_NEWS = "国务院发布人工智能产业新政，部署全产业链补贴与试点。"
_SMALL_NEWS = "某公司召开例行股东大会，审议日常经营议案"

_STEP_KEYS = ["rule", "kb", "llm", "self", "fused",
              "region", "turnover", "signals", "market"]


class TestSandbox:
    def test_intercepted_news_still_walks_full_math_layer(self):
        """llm_primary 无视图 → 真实判定被拦截，但假设放行演练照样走完 9 步。"""
        res = run_sandbox(_SMALL_NEWS, verdict="bullish", grade="minor")
        assert res["real"]["intercepted"] is True
        assert res["real"]["star50_impact"] is None
        assert res["real"]["reference_impact"]["direction"] == "bullish"

        asm = res["assumed"]
        assert [s["key"] for s in asm["steps"]] == _STEP_KEYS
        assert asm["alpha_chain_consistent"] is True
        # 终步区间 = 总幅度 = trace 终局区间；利好区间恒正
        total = asm["magnitude_pct"]
        assert total == asm["steps"][-1]["range"]
        assert total == asm["judgment_trace"]["magnitude"]["fused_range"]
        assert 0 < total[0] < total[1]

        rep = format_report(res)
        assert "真实判定" in rep and "被拦截" in rep
        assert "假设放行" in rep
        assert "① 规则基线" in rep and "⑨ + 市场项 g" in rep
        assert "弱幅度参考" in rep

    def test_full_assumption_stack_walks_expected_math(self):
        """全套假设参数：方向保护封顶 + 地域/低量/信号折扣 + KB + 仓位下跌封顶。"""
        res = run_sandbox(
            _STRONG_POLICY_NEWS, verdict="bullish", grade="major",
            llm_range=[1.5, 3.0], source_region="domestic", turnover_low=True,
            news_meta={"freshness": "recycled"},
            regime={"available": True, "regime": "down", "change_pct": -12.0},
            kb_score=60, anchor_price=1000.0,
            kline={"available": True, "data_source": "user_feed", "atr_pct": 4.0})
        asm = res["assumed"]
        m = asm["judgment_trace"]["magnitude"]
        dec = asm["decomposition"]
        assert asm["alpha_chain_consistent"] is True
        assert m["region_factor"] == 0.65
        assert m["turnover_factor"] == 0.85
        assert m["signal_discount"] == 0.6
        assert m["market_term_raw"] == -3.6 and m["market_term_capped"] is True
        assert dec["market_capped"] is True
        total = asm["magnitude_pct"]
        assert 0 < total[0] < total[1]  # 方向保护：bullish 不因跌市翻负
        plan = asm["position_plan"]
        assert plan["ok"] is True
        assert plan["position_pct"] == 25   # down 硬封顶
        assert plan["stop_basis"] == "atr"
        rep = format_report(res)
        assert "方向保护封顶" in rep and "旧闻重炒" in rep and "假设 KB 佐证分" in rep

    def test_rule_only_real_pass_and_assumed_uses_view(self):
        """rule_only 真实判定可放行；假设放行固定走 llm_primary（假设视图驱动强度）。"""
        res = run_sandbox(_STRONG_POLICY_NEWS, policy="rule_only",
                          verdict="bullish", grade="moderate")
        assert res["real"]["intercepted"] is False
        assert res["real"]["star50_impact"] is not None
        m = res["assumed"]["judgment_trace"]["magnitude"]
        # 假设视图 confidence=high → intensity_score=85 → 强度系数 0.6+0.7×0.85
        assert m["intensity_factor"] == round(0.6 + 0.7 * 0.85, 4)

    def test_bearish_mirror_negative(self):
        res = run_sandbox(_STRONG_POLICY_NEWS, verdict="bearish", grade="moderate",
                          regime={"available": True, "regime": "up", "change_pct": 15.0})
        total = res["assumed"]["magnitude_pct"]
        assert total[0] < total[1] < 0
        assert res["assumed"]["decomposition"]["market_capped"] is True

    def test_invalid_params_raise(self):
        with pytest.raises(ValueError):
            run_sandbox("   ")
        with pytest.raises(ValueError):
            run_sandbox(_SMALL_NEWS, verdict="up")
        with pytest.raises(ValueError):
            run_sandbox(_SMALL_NEWS, confidence="super")
        with pytest.raises(ValueError):
            run_sandbox(_SMALL_NEWS, impact_scope="galaxy")
        with pytest.raises(ValueError):
            run_sandbox(_SMALL_NEWS, event_type="bogus")

    def test_kb_score_inversion_exact_and_clamped(self):
        """--kb-score 反推精确命中可达分；越界（<37 或 >80）截到可达边界。"""
        for req, expected in ((37, 37), (60, 60), (70, 70), (80, 80), (0, 37), (100, 80)):
            res = run_sandbox(_STRONG_POLICY_NEWS, kb_score=req)
            tr = res["assumed"]["judgment_trace"]
            assert tr["kb"]["score"] == expected, (req, tr["kb"]["score"])
            assert res["params"]["kb_score_effective"] == expected

    def test_cli_report_and_json(self, capsys):
        rc = main(["--text", _STRONG_POLICY_NEWS, "--verdict", "bullish",
                   "--grade", "major", "--llm-range", "1.5,3",
                   "--regime", "down:-12", "--news-meta", "freshness=recycled"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "新闻数学层沙盘" in out and "假设放行" in out
        rc2 = main(["--text", _SMALL_NEWS, "--verdict", "bearish", "--json"])
        assert rc2 == 0
        data = json.loads(capsys.readouterr().out)
        assert data["real"]["intercepted"] is True
        assert data["assumed"]["magnitude_pct"][1] < 0
