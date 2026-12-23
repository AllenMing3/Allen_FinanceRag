"""重大性量化分不吸收盘面行情涨跌幅 — 2026-12 修复回归锁。

背景：2026-12-23「美国芯片出口管制法案获两院通过」新闻附带的
「12月23日上午…光刻机概念板块以约3%的涨幅领涨」让 score_materiality 计了
「含极小比例（最高 3% <5%）+2」与「抽取到 1 项数值型指标 +10」，
把市场情绪当成事件硬数据。修复：行情句 / 行情类 metric 键不计量化分，
产业量价（报价上调/合约价上涨）照常计分。
"""
import pytest

from financial_rag.judge.judgment.rules import _strip_market_moves, score_materiality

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
        assert "3%" not in joined
        assert "数值型指标" not in joined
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
        industry_metric = score_materiality(
            text, {"gpu_count": {"value": 10000, "unit": "卡"}}, "product_launch")
        assert industry_metric["quant_score"] == 10
