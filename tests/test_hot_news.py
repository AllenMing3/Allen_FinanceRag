"""热门四条回归锁：兜底地域词典 + L1 边界感（confidence / 灰区出口 / golden 边界样本集）。

2026-12-22 修复：国际投行/机构（巴克莱、高盛等）未收入 intl 词表，兜底时
「巴克莱调查：…」被判成 domestic → 伪「国内·利空」占槽；现收入 intl_strong。
2026-12-23 线 1 试点：LLM 分类加 confidence；neutral / low 置信进灰区不占 4 槽。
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


class TestLLMClassifyConfidence:
    """LLM 分类 confidence 解析：low 保留；缺失/非法回落 medium（不凭空制造灰区）。"""

    def _run(self, monkeypatch, items):
        import financial_rag.llm.hook as hook

        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": items})
        batch = [{"id": i, "title": f"标题{i}", "summary": "", "sources": ["量子位"]}
                 for i in range(len(items))]
        return hot_news._llm_classify_batch(object(), batch)

    def test_confidence_parsed_and_defaulted(self, monkeypatch):
        out = self._run(monkeypatch, [
            {"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": "", "confidence": "low"},
            {"id": 1, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": ""},
            {"id": 2, "is_ai": True, "region": "domestic", "sentiment": "bearish",
             "strength": 3, "terms": [], "reason": "", "confidence": "unknown"},
        ])
        assert out[0]["confidence"] == "low"
        assert out[1]["confidence"] == "medium"
        assert out[2]["confidence"] == "medium"


class TestGrayZoneSlotExit:
    """灰区合法出口：neutral / low 置信不占 4 槽，进 data["gray"] 透出；确定项正常占槽。"""

    def test_gray_items_not_in_slots(self, monkeypatch):
        from datetime import datetime
        from importlib import import_module
        import financial_rag.llm.hook as hook

        cfg_mod = import_module("financial_rag.config")  # 包属性 config 是实例，取模块要 import_module

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        rows = [
            "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
            "台积电 Q1 营收超预期并上调全年资本开支指引",
            "巴克莱调查：73% 投资者预计 AI 资本支出将在未来两年内见顶",
            "英伟达发布新一代推理芯片，但同日遭欧盟启动反垄断调查",
            "中芯国际下调 12 英寸成熟制程代工报价 10%",
            "ASML 获台积电追加 20 台光刻机订单",
        ]
        raw = [{"title": t, "content": t + "。" + "补充说明：该事件影响产业链供需预期。" * 2,
                "source": "量子位", "publish_time": now_str, "url": "https://example.com"}
               for t in rows]
        items = [
            {"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": ["工信部", "算力枢纽", "国产 AI 芯片"],
             "reason": "国内算力政策利好", "confidence": "high"},
            {"id": 1, "is_ai": True, "region": "international", "sentiment": "bullish",
             "strength": 4, "terms": ["台积电", "超预期", "上调"],
             "reason": "海外龙头业绩上修", "confidence": "high"},
            {"id": 2, "is_ai": True, "region": "international", "sentiment": "bearish",
             "strength": 3, "terms": ["巴克莱", "见顶"],
             "reason": "投行调查看空开支", "confidence": "low"},
            {"id": 3, "is_ai": True, "region": "international", "sentiment": "neutral",
             "strength": 3, "terms": ["英伟达", "反垄断调查"],
             "reason": "同一天多空消息对冲", "confidence": "high"},
            {"id": 4, "is_ai": True, "region": "domestic", "sentiment": "bearish",
             "strength": 3, "terms": ["中芯国际", "下调", "代工报价"],
             "reason": "代工报价下调", "confidence": "medium"},
            {"id": 5, "is_ai": True, "region": "international", "sentiment": "bullish",
             "strength": 2, "terms": ["ASML"],
             "reason": "设备订单增加", "confidence": "medium"},
        ]
        monkeypatch.setattr(cfg_mod, "is_mock_enabled", lambda: False)
        monkeypatch.setattr(hot_news, "_collect_live", lambda: raw)
        monkeypatch.setattr(hot_news, "_CACHE", {"ts": 0.0, "data": None})
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": items})

        data = hot_news.fetch_hot_quad(refresh=True, llm=object())
        slots = {s["key"]: s for s in data["slots"]}

        # 确定项正常占槽，并带 confidence
        assert slots["dom_bull"]["item"]["title"].startswith("工信部")
        assert slots["dom_bull"]["item"]["confidence"] == "high"
        assert slots["dom_bear"]["item"]["title"].startswith("中芯国际")
        assert slots["dom_bear"]["item"]["confidence"] == "medium"
        assert slots["intl_bull"]["item"]["title"].startswith("台积电")

        # low 置信 / neutral 不占槽（intl_bear 无其他候选 → 诚实缺席）
        assert slots["intl_bear"]["item"] is None

        # 灰区透出：两条，分别带灰区原因
        assert len(data["gray"]) == 2
        gray_by_title = {g["title"]: g for g in data["gray"]}
        barclays = next(g for t, g in gray_by_title.items() if t.startswith("巴克莱"))
        nvidia = next(g for t, g in gray_by_title.items() if t.startswith("英伟达"))
        assert "low" in barclays["gray_reason"]
        assert barclays["confidence"] == "low"
        assert "neutral" in nvidia["gray_reason"]
        assert nvidia["sentiment"] == "neutral"

        # 分类标签透出：槽位与灰区条目都带 categories（无 LLM categories 时规则兜底）
        assert slots["dom_bull"]["item"]["categories"]
        assert all(isinstance(g.get("categories"), list) for g in data["gray"])


class TestCategoryTags:
    """内容分类标签（2026-12-23）：固定白名单 + LLM 优先/规则兜底，不参与方向与选槽。"""

    def test_rule_fallback(self):
        assert hot_news._classify_categories("台积电 Q1 营收超预期并上调全年资本开支指引")[0] == "营收"
        cats = hot_news._classify_categories("工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片")
        assert "算力" in cats and "芯片" in cats
        assert hot_news._classify_categories("今天天气不错") == []

    def test_normalize_whitelist(self):
        assert hot_news._normalize_categories(["芯片", "模型", "芯片", "乱写", 3]) == ["芯片", "模型"]
        assert hot_news._normalize_categories("政策") == ["政策"]
        assert hot_news._normalize_categories(None) == []
        assert len(hot_news._normalize_categories(list(hot_news.HOT_CATEGORIES))) == 3

    def test_llm_categories_whitelist(self, monkeypatch):
        import financial_rag.llm.hook as hook
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": [
            {"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 3, "terms": [], "reason": "", "categories": ["芯片", "乱写", "芯片"]},
            {"id": 1, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 3, "terms": [], "reason": "", "categories": "模型"},
        ]})
        batch = [{"id": 0, "title": "t0", "summary": "", "sources": []},
                 {"id": 1, "title": "t1", "summary": "", "sources": []}]
        out = hot_news._llm_classify_batch(object(), batch)
        assert out[0]["categories"] == ["芯片"]
        assert out[1]["categories"] == ["模型"]


class TestGoldenBoundarySet:
    """eval/golden 边界样本集：结构合法 + 过滤层与现行为对齐 + 评分函数定位准确。"""

    def test_golden_schema_and_coverage(self):
        from financial_rag.eval.hot_news_eval import load_golden
        cases = load_golden()
        assert len(cases) >= 12
        ids = [c["id"] for c in cases]
        assert len(ids) == len(set(ids))
        cats = {c["category"] for c in cases}
        assert {"cross_border_region", "market_action_filter", "industry_price_signal",
                "gray_zone", "scope_non_ai"} <= cats
        for c in cases:
            assert c["title"] and c["summary"]
            assert c["prefilter"] in ("keep", "filter")
            assert isinstance(c["notes"], str) and c["notes"]
            exp = c["expected"]
            assert "is_ai" in exp
            for key, valid in (("region", {"domestic", "international"}),
                               ("sentiment", {"bullish", "bearish", "neutral"}),
                               ("confidence", {"high", "medium", "low"})):
                if key in exp:
                    vals = exp[key] if isinstance(exp[key], list) else [exp[key]]
                    assert vals and set(vals) <= valid, f"{c['id']} 非法 {key}"
            assert isinstance(exp.get("gray", False), bool)

    def test_golden_prefilter_matches_current_behavior(self):
        from financial_rag.eval.hot_news_eval import load_golden, score_prefilter
        bad = [c["id"] for c in load_golden() if not score_prefilter(c)]
        assert not bad, f"过滤层与 golden 期望不一致: {bad}"

    def test_scoring_gray_and_fields(self):
        from financial_rag.eval.hot_news_eval import is_gray_prediction, score_prediction
        case = {"expected": {"is_ai": True, "region": ["domestic"], "sentiment": ["bearish"],
                             "confidence": ["high", "medium"], "gray": False}}
        ok = {"is_ai": True, "region": "domestic", "sentiment": "bearish", "confidence": "high"}
        assert score_prediction(case, ok) == []
        assert is_gray_prediction(ok) is False
        assert score_prediction(case, {**ok, "region": "international"})
        assert score_prediction(case, {**ok, "confidence": "low"})  # confidence + gray 双重不符
        assert is_gray_prediction({**ok, "confidence": "low"}) is True
        assert is_gray_prediction({"sentiment": "neutral", "confidence": "high"}) is True
        neutral_case = {"expected": {"is_ai": True, "sentiment": ["neutral"], "gray": True}}
        assert score_prediction(
            neutral_case, {"is_ai": True, "sentiment": "neutral", "confidence": "high"}) == []
        assert score_prediction(neutral_case, {**ok, "sentiment": "bullish"})  # gray 不符
