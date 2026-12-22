"""热门四条：规则词典兜底的地域判定回归锁（LLM 批次失败/无 LLM 时的兜底口径）。

2026-12-22 修复：国际投行/机构（巴克莱、高盛等）未收入 intl 词表，兜底时
「巴克莱调查：…」被判成 domestic → 伪「国内·利空」占槽；现收入 intl_strong。
"""
import pytest

from financial_rag.pick_news import hot_news

pytestmark = pytest.mark.unit


class TestRegionFallbackLexicon:
    def _region(self, title: str) -> str:
        return hot_news._classify_region(
            hot_news._strip_short_quotes(hot_news._squash(title)))

    def test_intl_institutions_not_domestic(self):
        for title in (
            "巴克莱调查：73% 投资者预计 AI 资本支出将在未来两年内见顶",
            "高盛：AI 资本开支仍未见顶",
            "摩根士丹利下调半导体板块评级",
            "瑞银预计明年 AI 服务器出货增速放缓",
        ):
            assert self._region(title) == "international", title

    def test_domestic_theme_still_domestic(self):
        assert self._region("豆包工作接入 Kimi K3.2 Flash 模型，面向高频任务场景") == "domestic"
