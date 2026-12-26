"""信息分级：盘面行情不计量化硬分，但保留为二级参考（不一刀切删光）— 2026-12 回归锁。

背景：2026-12-23「美国芯片出口管制法案获两院通过」新闻附带的
「12月23日上午…光刻机概念板块以约3%的涨幅领涨」让 score_materiality 计了
「含极小比例（最高 3% <5%）+2」与「抽取到 1 项数值型指标 +10」，
把市场情绪当成事件硬数据。修复后分三级：
- 一级（硬证据）：事件本体量化 → 计 quant_score，产业量价（报价上调/合约价上涨）照常计分
- 二级（参考）：带数字的盘面行情句 / 行情类 metric 键 → 不计硬分，保留作情绪/已定价参考
- 无效（噪音）：无数字的盘面情绪话 → 忽略
"""
import pytest

from financial_rag.evidence.analysis_context import _build_star50_context
from financial_rag.judge.analysis_contract import _direction_anchor_warning
from financial_rag.judge.judgment.rules import (
    _grade_information, _strip_market_moves, score_materiality)

pytestmark = pytest.mark.unit

NEWS_20261223 = (
    "美国芯片出口管制法案获两院通过，国产替代逻辑再获强化。"
    "当地时间12月21日，美国众议院以331票赞成、0票反对，通过《2026年出口管制现代化法案》。"
    "此前一天，参议院已一致放行。"
    "这部法案将先进AI芯片、境外云算力、浸没式光刻机以及设备售后维保，一并纳入对华出口管制范围。"
    "12月23日上午，截至记者发稿前，光刻机概念板块以约3%的涨幅领涨，"
    "上海微电子、光刻工厂等概念板块也小幅上涨。"
)
INDUSTRY_NEWS = "国内存储芯片厂商集体上调 DDR5 报价，一季度合约价环比上涨 15%。"


class TestStripMarketMoves:
    def test_market_move_sentence_removed(self):
        kept = _strip_market_moves(NEWS_20261223)
        assert "3%" not in kept
        assert "出口管制" in kept

    def test_industry_price_change_kept(self):
        assert "15%" in _strip_market_moves(INDUSTRY_NEWS)

    def test_stock_price_move_removed(self):
        kept = _strip_market_moves("某芯片公司股价今日涨5%，受订单消息影响。")
        assert "5%" not in kept


class TestMaterialityQuantFilter:
    def test_case_20261223_market_move_not_counted(self):
        out = score_materiality(NEWS_20261223, {"涨幅": {"value": 3, "unit": "%"}},
                                "sanction_restrict")
        assert out["quant_score"] == 0
        joined = " ".join(out["reasons"])
        # 不计硬量化分：不再出现比例分/数值指标分
        assert "含极小比例" not in joined
        assert "数值型指标" not in joined
        # 但不删光：二级参考保留（3% 仍在参考层，供 AI 判断情绪/是否已定价）
        assert "二级信息" in joined and "3%" in joined
        assert out["info_tiers"]["tier2_reference"]
        assert "涨幅" in out["info_tiers"]["tier2_metric_keys"]
        # 砍的只是行情数字：白名单事件 + 板块级 + 行业措辞照常，仍过重大门槛
        assert out["score"] == 55
        assert out["is_material"] is True

    def test_industry_ratio_still_scored(self):
        out = score_materiality(INDUSTRY_NEWS, {}, "price_change")
        assert out["quant_score"] >= 8

    def test_market_metric_key_ignored_other_numeric_counts(self):
        text = "某芯片公司发布新一代AI芯片，单卡性能提升明显。"
        market_only = score_materiality(text, {"涨幅": {"value": 3}}, "product_launch")
        assert market_only["quant_score"] == 0
        assert market_only["info_tiers"]["tier2_metric_keys"] == ["涨幅"]
        industry_metric = score_materiality(
            text, {"gpu_count": {"value": 10000, "unit": "卡"}}, "product_launch")
        assert industry_metric["quant_score"] == 10


class TestInformationGrading:
    def test_three_tiers_from_20261223_news(self):
        graded = _grade_information(NEWS_20261223)
        # 一级：事件硬事实留在 tier1
        assert "出口管制" in graded["tier1_text"]
        assert "3%" not in graded["tier1_text"]
        # 二级：带数字的盘面行情句保留为参考
        assert any("3%" in s for s in graded["tier2"])

    def test_noise_sentence_without_numbers(self):
        # 无效：无数字的盘面情绪话归噪音，不进 tier1 也不进 tier2 参考
        graded = _grade_information("受消息影响，相关概念板块也小幅上涨。")
        assert graded["noise_count"] == 1
        assert graded["tier2"] == []
        assert "小幅上涨" not in graded["tier1_text"]

    def test_industry_price_is_tier1_not_tier2(self):
        graded = _grade_information(INDUSTRY_NEWS)
        assert "15%" in graded["tier1_text"]
        assert graded["tier2"] == []

    def test_star50_context_is_semantic_no_rule_score_or_tier2(self):
        """2026-12 拆墙：注入上下文只给语义口径（materiality_view/impact_scope/confidence），
        不再注入旧规则粗筛分、事件类型或二级信息（盘面行情）摘录。"""
        out = score_materiality(NEWS_20261223, {"涨幅": {"value": 3}}, "sanction_restrict")
        ctx = _build_star50_context(out)
        assert "二级信息" not in ctx
        assert "3%" not in ctx
        assert "materiality_view" in ctx and "impact_scope" in ctx and "confidence" in ctx
        assert "不再用关键词词表或规则分" in ctx

    def test_star50_context_ignores_legacy_materiality_arg(self):
        """兼容旧调用签名：传 materiality 也不注入旧规则分/事件类型（上下文与无参恒等）。"""
        out = score_materiality(INDUSTRY_NEWS, {}, "price_change")
        ctx = _build_star50_context(out)
        assert "二级信息" not in ctx
        assert ctx == _build_star50_context()


class TestDirectionAnchorGuard:
    """程序层方向锚定软校验：制裁类判 bullish 且 high/major 才留痕警告，不翻转方向。"""

    def test_sanction_bullish_high_warns(self):
        w = _direction_anchor_warning(
            "sanction_restrict",
            {"verdict": "bullish", "confidence": "high", "verdict_grade": "major"},
        )
        assert "方向锚定校验" in w and "sanction_restrict" in w

    def test_sanction_bullish_major_low_confidence_warns(self):
        w = _direction_anchor_warning(
            "sanction_restrict",
            {"verdict": "bullish", "confidence": "low", "verdict_grade": "major"},
        )
        assert w

    def test_sanction_bearish_no_warning(self):
        assert _direction_anchor_warning(
            "sanction_restrict",
            {"verdict": "bearish", "confidence": "high", "verdict_grade": "major"},
        ) == ""

    def test_sanction_bullish_minor_low_no_warning(self):
        assert _direction_anchor_warning(
            "sanction_restrict",
            {"verdict": "bullish", "confidence": "medium", "verdict_grade": "minor"},
        ) == ""

    def test_other_event_type_no_warning(self):
        assert _direction_anchor_warning(
            "policy_regulation",
            {"verdict": "bullish", "confidence": "high", "verdict_grade": "major"},
        ) == ""
