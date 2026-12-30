"""热门四条回归锁：schema 单一源 + LLM 三采样聚合 + 灰区出口 + 五因子排序 + golden 边界样本集。

- 语义判断全交 LLM 分类 schema 字段（is_ai / is_market_action / region / sentiment / confidence）；
- neutral / low 置信进灰区不占 4 槽；无 LLM 或分类全失败 → 诚实空槽（无规则词典降级）；
- 结构性过滤（UGC / 聚合页 / 时间 / 去重 / 聚类 / 事件归并）保留在确定性层。
"""
import math

import pytest

from financial_rag.pick_news import hot_news
from financial_rag.pick_news.hot_news import classify, collect, schema, score, service
from financial_rag.pick_news.hot_news import text as hn_text

pytestmark = pytest.mark.unit


class TestLLMClassifyConfidence:
    """LLM 分类 confidence 解析：low 保留；缺失/非法回落 medium（不凭空制造灰区）。"""

    def _run(self, monkeypatch, items):
        import financial_rag.llm.hook as hook

        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": items})
        batch = [{"id": i, "title": f"标题{i}", "summary": "", "sources": ["量子位"]}
                 for i in range(len(items))]
        return classify.classify_batch(object(), batch)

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
                "source": "量子位", "publish_time": now_str, "url": f"https://example.com/{i}"}
               for i, t in enumerate(rows)]
        items = [
            {"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": ["工信部", "算力枢纽", "国产 AI 芯片"],
             "reason": "国内算力政策利好", "confidence": "high", "categories": ["政策"]},
            {"id": 1, "is_ai": True, "region": "international", "sentiment": "bullish",
             "strength": 4, "terms": ["台积电", "超预期", "上调"],
             "reason": "海外龙头业绩上修", "confidence": "high", "categories": ["营收"]},
            {"id": 2, "is_ai": True, "region": "international", "sentiment": "bearish",
             "strength": 3, "terms": ["巴克莱", "见顶"],
             "reason": "投行调查看空开支", "confidence": "low", "categories": ["政策"]},
            {"id": 3, "is_ai": True, "region": "international", "sentiment": "neutral",
             "strength": 3, "terms": ["英伟达", "反垄断调查"],
             "reason": "同一天多空消息对冲", "confidence": "high", "categories": ["芯片"]},
            {"id": 4, "is_ai": True, "region": "domestic", "sentiment": "bearish",
             "strength": 3, "terms": ["中芯国际", "下调", "代工报价"],
             "reason": "代工报价下调", "confidence": "medium", "categories": ["价格"]},
            {"id": 5, "is_ai": True, "region": "international", "sentiment": "bullish",
             "strength": 2, "terms": ["ASML"],
             "reason": "设备订单增加", "confidence": "medium", "categories": ["合作"]},
        ]
        monkeypatch.setattr(cfg_mod, "is_mock_enabled", lambda: False)
        monkeypatch.setattr(collect, "collect_live", lambda: raw)
        monkeypatch.setattr(service, "_CACHE", {"ts": 0.0, "data": None})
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

        # 分类标签透出：槽位与灰区条目都带 categories（LLM schema 字段，无规则兜底）
        assert slots["dom_bull"]["item"]["categories"] == ["政策"]
        assert all(isinstance(g.get("categories"), list) for g in data["gray"])


class TestEventDedup:
    """事件去重：LLM 给的 event 归并名相同 → 同一事件，最多占 1 槽。"""

    def test_event_parsed(self, monkeypatch):
        import financial_rag.llm.hook as hook

        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": [
            {"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": "", "event": "  美国芯片  出口管制法案 "},
            {"id": 1, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": ""},
            {"id": 2, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": "", "event": 123},
        ]})
        batch = [{"id": i, "title": f"标题{i}", "summary": "", "sources": []} for i in range(3)]
        out = classify.classify_batch(object(), batch)
        assert out[0]["event"] == "美国芯片 出口管制法案"
        assert out[1]["event"] == ""
        assert out[2]["event"] == ""

    def test_same_event_occupies_one_slot_only(self, monkeypatch):
        from datetime import datetime
        from importlib import import_module
        import financial_rag.llm.hook as hook

        cfg_mod = import_module("financial_rag.config")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        titles = [
            "美国芯片出口管制法案获两院通过，国产替代逻辑再获强化",  # 事件 A → dom_bull
            "美国进一步加强针对中国的芯片限制，连特朗普也难以阻止",  # 事件 A → dom_bear
            "美国掀桌子拉西方锁死芯片出口，反击战中国必须打赢",      # 事件 A → intl_bear
            "中芯国际下调 12 英寸成熟制程代工报价 10%",              # 事件 B → dom_bear
            "台积电上调全年资本开支指引并追加先进制程订单",          # 事件 C → intl_bull
        ]
        raw = [{"title": t, "content": t + "。" + "补充说明：该事件影响产业链供需预期。" * 2,
                "source": f"媒体{i}", "publish_time": now_str, "url": f"https://www.example-news.cn/{i}.html"}
               for i, t in enumerate(titles)]
        items = [
            {"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": "", "confidence": "high", "event": "美国芯片出口管制法案"},
            {"id": 1, "is_ai": True, "region": "domestic", "sentiment": "bearish",
             "strength": 4, "terms": [], "reason": "", "confidence": "high", "event": "美国芯片出口管制法案"},
            {"id": 2, "is_ai": True, "region": "international", "sentiment": "bearish",
             "strength": 4, "terms": [], "reason": "", "confidence": "high", "event": "美国芯片出口管制法案"},
            {"id": 3, "is_ai": True, "region": "domestic", "sentiment": "bearish",
             "strength": 3, "terms": [], "reason": "", "confidence": "medium", "event": "中芯国际下调代工报价"},
            {"id": 4, "is_ai": True, "region": "international", "sentiment": "bullish",
             "strength": 4, "terms": [], "reason": "", "confidence": "high", "event": "台积电上调资本开支"},
        ]
        monkeypatch.setattr(cfg_mod, "is_mock_enabled", lambda: False)
        monkeypatch.setattr(collect, "collect_live", lambda: raw)
        monkeypatch.setattr(service, "_CACHE", {"ts": 0.0, "data": None})
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": items})

        data = hot_news.fetch_hot_quad(refresh=True, llm=object())
        slots = {s["key"]: s for s in data["slots"]}

        # 事件 A 先占 dom_bull，其余同事件候选（dom_bear / intl_bear）被跳过
        assert slots["dom_bull"]["item"]["title"].startswith("美国芯片出口管制法案")
        assert slots["dom_bear"]["item"]["title"].startswith("中芯国际")
        assert slots["intl_bull"]["item"]["title"].startswith("台积电")
        assert slots["intl_bear"]["item"] is None  # 同事件 A 已被占 → 空槽


class TestCategoryTags:
    """内容分类标签：固定白名单（schema.CATEGORIES）+ LLM 输出归一，不参与方向与选槽。"""

    def test_normalize_whitelist(self):
        assert schema.normalize_categories(["芯片", "模型", "芯片", "乱写", 3]) == ["芯片", "模型"]
        assert schema.normalize_categories("政策") == ["政策"]
        assert schema.normalize_categories(None) == []
        assert len(schema.normalize_categories(list(schema.CATEGORIES))) == 3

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
        out = classify.classify_batch(object(), batch)
        assert out[0]["categories"] == ["芯片"]
        assert out[1]["categories"] == ["模型"]


class _FakeWebLLM:
    """带 web_search 的假 LLM（返回真实链接候选池）"""

    def __init__(self, results):
        self.results = results

    def web_search(self, query, **kwargs):
        return list(self.results)


class TestWebSearchCollect:
    """联网搜索主源：原生 search_results 真实链接池 + 过滤去重 + 原文页 meta 丰富 + RSS 回落。"""

    def test_collect_web_filters_and_enriches(self, monkeypatch):
        from datetime import datetime

        now = datetime.now()
        today_pub = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        raw = [
            {"title": "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
             "url": "https://www.example-news.cn/a/100.html", "site_name": "新华网"},
            {"title": "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
             "url": "https://www.example-news.cn/a/100.html?utm_source=x", "site_name": "新华网"},  # 同链去重
            {"title": "热点小时报：今日十大热点新闻速览",
             "url": "https://news.sina.cn/hourly/1.html", "site_name": "新浪"},  # 聚合页
            {"title": "某博主的热门视频",
             "url": "https://www.bilibili.com/video/BV123", "site_name": "B站"},  # 黑名单
            {"title": "站点首页的新闻标题",
             "url": "https://www.example-news.cn/", "site_name": "新华网"},  # 首页路径
            {"title": "长串零链接的新闻标题",
             "url": "https://www.example-news.cn/a/10000000000000000.html", "site_name": "x"},  # 畸形
            {"title": "台积电上调全年资本开支指引并追加先进制程订单",
             "url": "https://www.example-news.cn/b/200.html", "site_name": "路透"},
        ]
        monkeypatch.setattr(collect, "fetch_web_page",
                            lambda url: ("台积电发布公告，上调全年资本开支指引，追加先进制程订单，供应链受益。", today_pub))
        out = collect.collect_web(_FakeWebLLM(raw))
        assert [o["url"] for o in out] == [
            "https://www.example-news.cn/a/100.html",
            "https://www.example-news.cn/b/200.html",
        ]
        assert out[0]["source"] == "新华网"
        assert "台积电" in out[0]["content"]  # meta description 丰富
        assert out[0]["publish_time"].startswith(now.strftime("%Y-%m-%d"))

    def test_collect_web_failure_returns_empty(self, monkeypatch):
        class _BoomLLM:
            def web_search(self, query, **kwargs):
                raise RuntimeError("timeout")

        assert collect.collect_web(_BoomLLM()) == []
        assert collect.collect_web(None) == []
        assert collect.collect_web(object()) == []  # 无 web_search 能力 → 回落 RSS

    def test_hot_quad_joins_live_pool_and_verified_web(self, monkeypatch):
        """主池（直连快讯）优先 + 联网搜索仅补充 time_verified=True 的当天稿。"""
        from datetime import datetime
        from importlib import import_module
        import financial_rag.llm.hook as hook

        cfg_mod = import_module("financial_rag.config")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cls_items = [{"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
                      "strength": 4, "terms": ["工信部"], "reason": "政策利好", "confidence": "high"}]
        fake_llm = _FakeWebLLM([
            {"title": "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
             "url": "https://www.example-news.cn/a/100.html", "site_name": "新华网"},  # 当天验证稿
            {"title": "台积电上调全年资本开支指引并追加先进制程订单",
             "url": "https://www.example-news.cn/b/200.html", "site_name": "路透"},     # 拿不到时间 → 未验证
        ])
        live = [{"title": "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
                 "content": "", "source": "财联社", "publish_time": now_str,
                 "url": "https://www.cls.cn/detail/100"}]
        pages = {
            "https://www.example-news.cn/a/100.html": ("", now_str),
            "https://www.example-news.cn/b/200.html": ("", ""),
        }
        monkeypatch.setattr(cfg_mod, "is_mock_enabled", lambda: False)
        monkeypatch.setattr(collect, "fetch_web_page", lambda url: pages[url])
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": cls_items})
        monkeypatch.setattr(collect, "collect_live", lambda: list(live))
        monkeypatch.setattr(service, "_CACHE", {"ts": 0.0, "data": None})
        data = hot_news.fetch_hot_quad(refresh=True, llm=fake_llm)
        assert data["raw_count"] == 2  # 主池 1 条 + 联网补充 1 条已验证稿（未验证稿被排除）
        slots = {s["key"]: s for s in data["slots"]}
        assert slots["dom_bull"]["item"]["url"] == "https://www.cls.cn/detail/100"

    def test_hot_quad_web_not_called_without_llm(self, monkeypatch):
        from datetime import datetime
        from importlib import import_module

        cfg_mod = import_module("financial_rag.config")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        live = [{"title": "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
                 "content": "", "source": "财联社", "publish_time": now_str,
                 "url": "https://www.cls.cn/detail/100"}]
        called = {"web": False}

        def _no_web(llm):
            called["web"] = True
            return []

        monkeypatch.setattr(cfg_mod, "is_mock_enabled", lambda: False)
        monkeypatch.setattr(collect, "collect_live", lambda: list(live))
        monkeypatch.setattr(collect, "collect_web", _no_web)
        monkeypatch.setattr(service, "_CACHE", {"ts": 0.0, "data": None})
        data = hot_news.fetch_hot_quad(refresh=True, llm=None)
        assert called["web"] is False
        assert data["raw_count"] == 1
        # 无 LLM = 诚实空槽：不占槽、无规则降级
        assert data["classifier"] == "none"
        assert data["llm_classified"] == 0
        assert data["ai_size"] == 0
        assert all(s["item"] is None for s in data["slots"])
        assert all("未配置 LLM" in s["reason"] for s in data["slots"])

    def test_deepseek_client_has_no_web_search_capability(self):
        """DeepSeek 无联网搜索能力：客户端无 web_search 方法 → 联网补充路自动跳过（回落主池）。"""
        from financial_rag.llm.dashscope_client import DeepSeekLLM

        llm = DeepSeekLLM(api_key="test-key")
        assert not hasattr(llm, "web_search")
        assert collect.collect_web(llm) == []

    def test_collect_web_time_verified_and_old_news_not_squeezed(self, monkeypatch):
        """压时间修复：拿不到时间/异常标 time_verified=False；>36h 旧文保留真实时间，不再冒充刚发布。"""
        from datetime import datetime, timedelta

        now = datetime.now()
        old_dt = now - timedelta(hours=72)
        old_pub = old_dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        today_pub = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
        raw = [
            {"title": "旧闻：存储涨价回顾与展望",
             "url": "https://www.example-news.cn/a/old.html", "site_name": "量子位"},
            {"title": "工信部：加快国家算力枢纽建设",
             "url": "https://www.example-news.cn/a/new.html", "site_name": "新华网"},
            {"title": "台积电上调全年资本开支指引",
             "url": "https://www.example-news.cn/a/notime.html", "site_name": "路透"},
        ]
        pages = {
            "https://www.example-news.cn/a/old.html": ("存储芯片价格回顾，前期涨势如何演绎。" * 2, old_pub),
            "https://www.example-news.cn/a/new.html": ("工信部发布通知，加快国家算力枢纽建设。" * 2, today_pub),
            "https://www.example-news.cn/a/notime.html": ("台积电发布公告上调资本开支。" * 2, ""),
        }
        monkeypatch.setattr(collect, "fetch_web_page", lambda url: pages[url])
        out = {o["url"]: o for o in collect.collect_web(_FakeWebLLM(raw))}
        old = out["https://www.example-news.cn/a/old.html"]
        assert old["publish_time"].startswith(old_dt.strftime("%Y-%m-%d"))  # 不再压成 now
        assert old["time_verified"] is False
        new = out["https://www.example-news.cn/a/new.html"]
        assert new["time_verified"] is True
        notime = out["https://www.example-news.cn/a/notime.html"]
        assert notime["publish_time"].startswith(now.strftime("%Y-%m-%d"))
        assert notime["time_verified"] is False

    def test_parse_meta_tags(self):
        page = '<html><head><meta content="某新闻摘要描述，包含关键信息。" name="description">' \
               '<meta property="article:published_time" content="2026-12-23T10:00:00+08:00"></head></html>'
        desc, pub = collect.parse_meta_tags(page)
        assert desc == "某新闻摘要描述，包含关键信息。"
        assert pub == "2026-12-23T10:00:00+08:00"
        assert collect.parse_meta_tags("<html><body>no meta</body></html>") == ("", "")

    def test_clean_title_strips_site_suffix(self):
        assert collect.clean_title("美国芯片出口管制法案获两院通过 _ 东方财富网", "东方财富网") \
            == "美国芯片出口管制法案获两院通过"
        assert collect.clean_title("李建杰：美国对华芯片打压加剧-虎嗅网", "虎嗅网") \
            == "李建杰：美国对华芯片打压加剧"
        assert collect.clean_title("台积电上调资本开支", "路透") == "台积电上调资本开支"


class TestUgcFilter:
    """UGC/自媒体/聚合域名过滤：只按域名+路径判定。"""

    @pytest.mark.parametrize("url", [
        "https://www.sohu.com/a/123456_789",
        "https://m.sohu.com/a/123456_789",
        "https://www.163.com/dy/article/ABC.html",
        "https://baijiahao.baidu.com/s?id=123",
        "https://mbd.baidu.com/newspage/data/landingsuper?id=1",
        "https://caifuhao.eastmoney.com/news/20261224123",
        "https://user.guancha.cn/main/content?id=1",
        "https://www.toutiao.com/article/123/",
        "https://xueqiu.com/123456/789",
    ])
    def test_ugc_urls_detected(self, url):
        assert collect.is_ugc_url(url) is True

    @pytest.mark.parametrize("url", [
        "https://www.cls.cn/detail/2572212",
        "https://wallstreetcn.com/livenews/3220495",
        "https://www.sohu.com/x/news/1",              # 搜狐非 /a/ 路径
        "https://news.163.com/25/1224/10/XXX.html",   # 网易新闻非 /dy/
        "https://finance.eastmoney.com/a/123.html",
        "https://www.guancha.cn/economy/2026_12_24_1.shtml",
        "https://www.example-news.cn/a/100.html",
        "",
        "/relative/path",
    ])
    def test_non_ugc_urls_pass(self, url):
        assert collect.is_ugc_url(url) is False

    def test_web_result_usable_rejects_ugc_matches(self):
        assert collect.web_result_usable(
            "https://www.sohu.com/a/123456_789.html", "国产 AI 芯片公司发布新一代算力产品") is False
        assert collect.web_result_usable(
            "https://www.cls.cn/detail/2572212", "国产 AI 芯片公司发布新一代算力产品") is True


class TestAuthoritativeFeeds:
    """第一手权威快讯解析：newsnow（财联社/华尔街见闻）+ 金十直连。"""

    class _Resp:
        status_code = 200

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    def test_fetch_newsnow_parses_cls_and_wscn(self, monkeypatch):
        from financial_rag.pick_news import rss_fetcher

        payloads = {
            "cls-telegraph": {"items": [
                {"id": "1", "title": "财联社12月24日电，Anthropic制定AI安全事件处理框架",
                 "url": "https://www.cls.cn/detail/2572212", "pubDate": 1798121359000},
                {"id": "2", "title": "  ", "url": "https://www.cls.cn/detail/1"},  # 空标题丢弃
            ]},
            "wallstreetcn": {"items": [
                {"id": "3", "title": "美股开盘：纳斯达克100指数涨0.3%\n半导体指数跌0.7%",
                 "url": "https://wallstreetcn.com/livenews/3220493",
                 "extra": {"extra": {"date": 1798122664000}}},
            ]},
        }
        monkeypatch.setattr(rss_fetcher.httpx, "get",
                            lambda url, **k: self._Resp(payloads[k["params"]["id"]]))
        out_cls = rss_fetcher.fetch_newsnow("财联社", "cls-telegraph")
        assert len(out_cls) == 1
        assert out_cls[0]["source"] == "财联社"
        assert out_cls[0]["url"] == "https://www.cls.cn/detail/2572212"
        assert out_cls[0]["publish_time"] != ""
        out_wscn = rss_fetcher.fetch_newsnow("华尔街见闻", "wallstreetcn")
        assert out_wscn[0]["publish_time"] != ""   # extra.extra.date 嵌套毫秒
        assert "\n" not in out_wscn[0]["title"]    # 多行标题压成单行

    def test_fetch_jin10_flash_parses_and_skips_nontext(self, monkeypatch):
        from financial_rag.pick_news import rss_fetcher

        payload = {"status": 200, "data": [
            {"id": "202612242244", "time": "2026-12-24 22:44:12", "important": 0,
             "data": {"content": "美国联邦航空管理局对肯尼迪国际机场实施地面停飞。", "title": ""}},
            {"id": "202612242230", "time": "2026-12-24 22:30:46", "important": 1,
             "data": {"title": "罗博特科：光电子及半导体业务订单持续向好",
                      "content": "【罗博特科：光电子及半导体业务订单持续向好】金十数据12月24日讯，公司在手订单持续扩张。"}},
            {"id": "202612242238", "time": "2026-12-24 22:38:15", "important": 0,
             "data": {"content": "", "title": ""}},  # 纯图示快讯丢弃
        ]}
        monkeypatch.setattr(rss_fetcher.httpx, "get", lambda *a, **k: self._Resp(payload))
        out = rss_fetcher.fetch_jin10_flash(10)
        assert len(out) == 2
        assert out[0]["publish_time"] == "2026-12-24 22:44:12"
        assert out[0]["url"] == "https://flash.jin10.com/detail/202612242244"
        assert out[1]["important"] is True
        assert out[1]["title"].startswith("罗博特科")


class TestTodayPaging:
    """快讯翻页：波次并发翻到今日 0 点停；全空 / 上限 / 预算用尽安全停。"""

    def test_fetch_today_pages_stops_after_crossing_midnight(self):
        from datetime import datetime
        cutoff = datetime(2026, 12, 30, 0, 0)
        pages = {
            1: [{"publish_time": "2026-12-30 11:50:00"}, {"publish_time": "2026-12-30 11:00:00"}],
            2: [{"publish_time": "2026-12-30 09:50:00"}, {"publish_time": "2026-12-30 09:00:00"}],
            3: [{"publish_time": "2026-12-30 01:50:00"}, {"publish_time": "2026-12-30 00:30:00"}],
            4: [{"publish_time": "2026-12-30 00:10:00"}, {"publish_time": "2026-12-29 23:50:00"}],
            5: [{"publish_time": "2026-12-29 22:00:00"}],
        }
        called = []

        def fetch_page(p):
            called.append(p)
            return pages.get(p, [])

        out = collect._fetch_today_pages(fetch_page, max_pages=20, cutoff=cutoff, wave=2, budget=5.0)
        assert len(out) == 8  # page 1-4；跨过 0 点那一波取完即停（page 5 不翻）
        assert max(called) == 4

    def test_fetch_today_pages_stops_on_empty_wave(self):
        from datetime import datetime
        cutoff = datetime(2026, 12, 30, 0, 0)
        pages = {1: [{"publish_time": "2026-12-30 11:50:00"}]}
        out = collect._fetch_today_pages(lambda p: pages.get(p, []), max_pages=20,
                                         cutoff=cutoff, wave=1, budget=5.0)
        assert len(out) == 1

    def test_fetch_today_pages_respects_max_pages(self):
        from datetime import datetime
        cutoff = datetime(2026, 12, 30, 0, 0)
        called = []

        def fetch_page(p):
            called.append(p)
            return [{"publish_time": "2026-12-30 12:00:00"}]

        out = collect._fetch_today_pages(fetch_page, max_pages=3, cutoff=cutoff, wave=6, budget=5.0)
        assert len(out) == 3
        assert max(called) == 3

    def test_sina_fetchers_accept_page(self, monkeypatch):
        from financial_rag.pick_news import rss_fetcher

        class _RollResp:
            status_code = 200

            def json(self):
                return {"result": {"data": []}}

        captured = {}

        def fake_get(url, **kwargs):
            captured[url] = kwargs.get("params")
            return _RollResp()

        monkeypatch.setattr(rss_fetcher.httpx, "get", fake_get)
        assert rss_fetcher.fetch_sina_finance(30, page=3) == []
        assert next(v for k, v in captured.items() if "feed.mix.sina" in k)["page"] == 3

        class _ZhiboResp:
            status_code = 200

            def json(self):
                return {"result": {"data": {"feed": {"list": []}}}}

        captured2 = {}

        def fake_zget(url, **kwargs):
            captured2[url] = kwargs.get("params")
            return _ZhiboResp()

        monkeypatch.setattr(rss_fetcher.httpx, "get", fake_zget)
        assert rss_fetcher.fetch_sina_zhibo(100, page=7) == []
        p2 = next(v for k, v in captured2.items() if "zhibo.sina" in k)
        assert p2["page"] == 7 and p2["page_size"] == 100


class TestHourQuota:
    """时段配额：3h 一桶，桶内 ≤36 名额按源条数占比分配（每源保底 1），名额内时间均匀抽样。

    白天只有新浪快讯独供（全天量）→ 拿满 36 条/桶，不被晚间多源密集稿淹没。
    """

    def _item(self, hh, mm, src, i):
        return {"title": f"标题{src}{hh}:{mm}-{i}", "source": src,
                "publish_time": f"2026-12-30 {hh:02d}:{mm:02d}:00",
                "url": f"https://x.example.com/{src}/{hh}/{i}"}

    def test_even_sample_covers_span(self):
        s = service._even_sample(list(range(20)), 8)
        assert len(s) == 8 and s[0] == 0 and s[-1] == 19 and len(set(s)) == 8
        assert service._even_sample([], 5) == []
        assert service._even_sample(list(range(5)), 0) == []

    def test_bucket_allocation_proportional(self):
        alloc = service._bucket_allocation({"a": 200, "b": 5, "c": 5, "d": 5}, 36)
        assert sum(alloc.values()) == 36
        assert alloc["a"] == 33 and alloc["b"] == 1 and alloc["c"] == 1 and alloc["d"] == 1
        assert service._bucket_allocation({"a": 3, "b": 2}, 36) == {"a": 3, "b": 2}  # 未超额全保留
        many = service._bucket_allocation({f"s{i}": 1 for i in range(40)}, 36)
        assert sum(many.values()) == 36  # 源数 > 名额：各 1 条截断

    def test_morning_not_flooded_by_evening_burst(self):
        from datetime import datetime
        rows = []
        for i in range(200):  # 晚间桶：新浪 200 条（模拟 7x24 夜间高密度）
            rows.append(self._item(21 + (i % 3), i % 60, "新浪财经", i))
        for j, src in enumerate(["财联社", "华尔街见闻", "金十数据"]):
            for i in range(5):
                rows.append(self._item(21, 10 + i, src, i))
        for i in range(6):   # 上午桶：只有 6 条
            rows.append(self._item(9, 10 * i, "新浪财经", i))
        raw_count, pool, window = service._build_pool(rows, datetime(2026, 12, 30, 22, 30))
        assert window.startswith("今日")
        assert raw_count == len(rows)
        assert len([x for x in pool if x["_dt"].hour < 12]) == 6   # 上午稿全保留
        late_sina = [x for x in pool if x["source"] == "新浪财经" and x["_dt"].hour >= 21]
        assert len(late_sina) == 33  # 晚间桶按条数占比：大头归高量源，不超桶名额
        late_other = {x["source"] for x in pool if x["_dt"].hour >= 21 and x["source"] != "新浪财经"}
        assert late_other == {"财联社", "华尔街见闻", "金十数据"}  # 小源保底 1 条
        assert len([x for x in pool if x["_dt"].hour >= 21]) == 36

    def test_single_source_bucket_fills_quota_span(self):
        """白天单源独供：拿满每桶 36 名额（原固定单源 8 条上限已废除），且抽样覆盖桶首尾。"""
        from datetime import datetime
        rows = [self._item(9 + i // 100, i % 60, "新浪财经", i) for i in range(300)]
        raw_count, pool, window = service._build_pool(rows, datetime(2026, 12, 30, 15, 0))
        assert raw_count == 300 and len(pool) == 36
        assert min(x["_dt"].hour for x in pool) == 9
        assert max(x["_dt"].hour for x in pool) == 11

    def test_bucket_total_cap_round_robin(self):
        from datetime import datetime
        rows = []
        for src in [f"源{i}" for i in range(6)]:
            for i in range(10):
                rows.append(self._item(14, i, src, i))
        raw_count, pool, window = service._build_pool(rows, datetime(2026, 12, 30, 15, 0))
        assert raw_count == 60 and len(pool) == 36
        by_src = {}
        for x in pool:
            by_src[x["source"]] = by_src.get(x["source"], 0) + 1
        assert len(by_src) == 6 and set(by_src.values()) == {6}  # 多源均量时按占比均分

    def _kw_item(self, hh, mm, i, hit):
        kw = "AI 芯片算力" if hit else "原油库存"
        return {"title": f"{kw}动态{hh}:{mm}-{i}", "source": "新浪财经",
                "publish_time": f"2026-12-30 {hh:02d}:{mm:02d}:00",
                "url": f"https://x.example.com/{hh}/{i}"}

    def test_recall_prioritizes_ai_hits_within_bucket(self):
        """白天桶 200 条泛稿 + 10 条 AI 命中稿：命中稿全部进候选（盲抽期望仅 ~1.8 条）。"""
        from datetime import datetime
        rows = [self._kw_item(9, i % 60, i, hit=(i % 20 == 0)) for i in range(200)]
        raw_count, pool, window = service._build_pool(rows, datetime(2026, 12, 30, 15, 0))
        assert len(pool) == 36
        assert len([x for x in pool if "AI 芯片算力" in x["title"]]) == 10

    def test_recall_ratio_caps_hit_priority(self):
        from datetime import datetime
        rows = [self._kw_item(14, i % 60, i, hit=(i < 100)) for i in range(150)]
        raw_count, pool, window = service._build_pool(rows, datetime(2026, 12, 30, 15, 0))
        hits = [x for x in pool if "AI 芯片算力" in x["title"]]
        assert len(pool) == 36 and len(hits) == math.ceil(36 * 0.7)  # 26 条命中，余 10 条时间兜底

    def test_agg_titles_filtered_narrowly(self):
        """主池聚合 / 盘点标题进池前丢弃；「经济日报金观平」「交易日报8.5亿」等正常标题不误杀。"""
        from datetime import datetime
        assert collect.is_agg_title("12月30日东方财富财经晚报（附新闻联播）")
        assert collect.is_agg_title("科创板晚报|奥来德拟2.48亿元收购")
        assert collect.is_agg_title("12月30日增减持汇总")
        assert collect.is_agg_title("12月30日隔夜要闻一览")
        assert collect.is_agg_title("伊朗扩大海上管控范围| Plus日报")
        assert collect.is_agg_title("今天《人民日报》头版的主要内容有：")
        assert not collect.is_agg_title("经济日报金观平：做强先进制造业这个骨干")
        assert not collect.is_agg_title("上个交易日报8.5亿美元，得标利率4.985%（11月25 日报4.708%）")
        rows = [
            {"title": "12月30日东方财富财经晚报（附新闻联播）", "source": "东方财富",
             "publish_time": "2026-12-30 21:00:00", "url": "https://x.example.com/1"},
            {"title": "工信部：加快国家算力枢纽建设", "source": "财联社",
             "publish_time": "2026-12-30 10:00:00", "url": "https://x.example.com/2"},
        ]
        raw_count, pool, window = service._build_pool(rows, datetime(2026, 12, 30, 22, 30))
        assert raw_count == 1 and [x["title"] for x in pool] == ["工信部：加快国家算力枢纽建设"]


class TestRankScore:
    """五因子综合排序分：符合度/影响度/实时性/权威度/二手扣分（权重取 schema.py）。

    语义枚举（权威层级/内容性质/旧闻重炒）来自 LLM 分类，程序只做纯数学加权。
    """

    def _rank(self, **kw):
        from datetime import datetime
        now = datetime(2026, 12, 24, 12, 0)
        p = {"strength": 4, "terms_n": 3, "categories": ["芯片"], "sources": ["新华网"],
             "latest": now, "now": now, "time_verified": True, "conf": "high",
             "authority": "official", "content_type": "primary", "recycled": False}
        p.update(kw)
        return score.rank_candidate(**p)

    def test_full_score_components(self):
        rank, parts, why = self._rank()
        assert parts["relevance"] == 30.0
        assert parts["impact"] == 20.0
        assert parts["recency"] == 15.0
        assert parts["authority"] == 15.0
        assert parts["penalty"] == 0.0
        assert rank == 80.0
        assert "符合" in why and "official" in why

    def test_conf_and_terms_modulate_relevance(self):
        _, p_low, _ = self._rank(conf="low", terms_n=0, categories=[])
        assert p_low["relevance"] == 8.1  # 30×0.45×0.6
        _, p_med, _ = self._rank(conf="medium", terms_n=1, categories=["芯片"])
        assert p_med["relevance"] == 18.0  # 30×0.75×(0.6+0.1+0.1)

    def test_impact_sources_and_hard_category(self):
        _, base, _ = self._rank(strength=3, categories=["芯片"], sources=["量子位"])
        assert base["impact"] == 15.0  # 5×3，无硬类别无多源
        _, hard, _ = self._rank(strength=3, categories=["政策"], sources=["量子位"])
        assert hard["impact"] == 17.0  # +2 硬事件类别
        _, multi, _ = self._rank(strength=3, categories=["芯片"],
                                sources=["量子位", "IT之家", "36氪", "财联社", "路透"])
        assert multi["impact"] == 21.0  # 多源 +6 封顶
        _, capped, _ = self._rank(strength=5, categories=["价格"],
                                 sources=["a", "b", "c", "d", "e"])
        assert capped["impact"] == 30.0  # 25+6+2=33 → 封顶 30

    def test_recency_same_day_flat_and_old_decay(self):
        from datetime import datetime, timedelta
        now = datetime(2026, 12, 24, 12, 0)
        _, p_morning, _ = self._rank(latest=now - timedelta(hours=11), now=now)  # 当天 01:00 稿
        assert p_morning["recency"] == 15.0  # 今日内平权：凌晨/上午稿与刚发布同分
        _, p_yest, _ = self._rank(latest=now - timedelta(hours=24), now=now)
        assert p_yest["recency"] == round(15.0 * math.exp(-2.0), 1)  # 昨天稿按 12h 半衰衰减
        _, p48, _ = self._rank(latest=now - timedelta(hours=48), now=now)
        assert p48["recency"] < p_yest["recency"]
        _, p_unv, _ = self._rank(latest=now, now=now, time_verified=False)
        assert p_unv["recency"] == 7.5  # 时间不可信固定半档，不按 now 满分
        _, p_rec, _ = self._rank(recycled=True)
        assert p_rec["recency"] == 9.0  # 旧闻重炒 15×0.6

    def test_authority_and_secondhand_penalty(self):
        _, off, _ = self._rank(authority="official")
        _, unk, _ = self._rank(authority="unknown")
        assert off["authority"] == 15.0 and unk["authority"] == 4.5
        _, com, why = self._rank(content_type="commentary")
        assert com["penalty"] == 6.0 and "二手 -6" in why
        _, rum, _ = self._rank(content_type="rumor")
        assert rum["penalty"] == 6.0
        _, click, _ = self._rank(content_type="clickbait")
        assert click["penalty"] == 4.0
        assert self._rank(content_type="commentary")[0] < self._rank(content_type="primary")[0]


class TestLLMClassifyRankFields:
    """LLM 排序语义字段白名单解析：authority / content_type / recycled（缺失非法 → 中性默认）。"""

    def _base(self, i):
        return {"id": i, "is_ai": True, "region": "domestic", "sentiment": "bullish",
                "strength": 3, "terms": [], "reason": "", "confidence": "high"}

    def test_whitelist_and_defaults(self, monkeypatch):
        import financial_rag.llm.hook as hook
        items = [
            {**self._base(0), "authority": " OFFICIAL ", "content_type": "Commentary", "recycled": True},
            {**self._base(1), "authority": "乱写", "content_type": "???", "recycled": "yes"},
            self._base(2),
        ]
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": items})
        batch = [{"id": i, "title": f"标题{i}", "summary": "", "sources": []} for i in range(3)]
        out = classify.classify_batch(object(), batch)
        assert out[0]["authority"] == "official"
        assert out[0]["content_type"] == "commentary"
        assert out[0]["recycled"] is True
        assert out[1]["authority"] == "unknown"
        assert out[1]["content_type"] == "primary"
        assert out[1]["recycled"] is False
        assert out[2]["authority"] == "unknown"
        assert out[2]["content_type"] == "primary"
        assert out[2]["recycled"] is False


class TestTwoStageFilter:
    """两阶段分类压耗时：一阶段极短输出粗筛 ids → 二阶段只对入选候选完整分类（每批 3 次采样聚合）。"""

    def _clusters(self, n=41):
        from datetime import datetime
        now = datetime.now()
        titles = {
            0: "台积电上调全年资本开支指引并追加先进制程订单",
            1: "巴克莱调查：投资者预计AI资本支出将见顶",
            2: "工信部：加快国家算力枢纽建设，新增专项资金支持国产 AI 芯片",
        }
        out = []
        for i in range(n):
            title = titles.get(i, f"产业动态条目{i}：企业发布季度经营情况")
            out.append({
                "norm": hn_text.norm(title), "big": hn_text.bigrams(hn_text.norm(title)),
                "title": title, "content": title, "sources": {"财联社"}, "latest": now,
                "url": f"https://www.cls.cn/detail/{i}", "time_verified": True,
            })
        return out

    def _run(self, monkeypatch, fake_llm_json, n=41):
        from datetime import datetime
        from importlib import import_module
        import financial_rag.llm.hook as hook

        cfg_mod = import_module("financial_rag.config")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        live = [{"title": "占位", "content": "", "source": "财联社",
                 "publish_time": now_str, "url": "https://www.cls.cn/detail/0"}]
        monkeypatch.setattr(cfg_mod, "is_mock_enabled", lambda: False)
        monkeypatch.setattr(collect, "collect_live", lambda: list(live))
        monkeypatch.setattr(service, "cluster", lambda pool: self._clusters(n))
        monkeypatch.setattr(service, "_CACHE", {"ts": 0.0, "data": None})
        monkeypatch.setattr(hook, "llm_json", fake_llm_json)
        return hot_news.fetch_hot_quad(refresh=True, llm=object())

    def test_filter_ids_parse_and_defaults(self, monkeypatch):
        import financial_rag.llm.hook as hook
        batch = [{"id": i, "title": f"t{i}"} for i in range(3)]
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"ids": [0, 2, 2, 99, "x", True, 1.5]})
        assert classify.filter_ids(object(), batch) == {0, 2}
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: {"items": []})  # 缺 ids → 保留整批
        assert classify.filter_ids(object(), batch) is None
        monkeypatch.setattr(hook, "llm_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        assert classify.filter_ids(object(), batch) is None

    def test_stage1_dropped_not_fallback(self, monkeypatch):
        """粗筛明确剔除的候选直接丢弃；只对入选 id 做完整分类（每批 3 次独立采样）。"""
        calls = {"filter": 0, "classify_ids": []}

        def fake_llm_json(*a, **k):
            system = k.get("system") or ""
            if "初筛" in system:
                calls["filter"] += 1
                return {"ids": [0, 1]}
            items_arg = (a[0] if a else "") or ""
            import json as _json
            payload = _json.loads(items_arg.split("\n", 1)[1] if "\n" in items_arg else items_arg)
            ids = [p["id"] for p in payload]
            calls["classify_ids"].extend(ids)
            out = []
            for idx in ids:
                if idx == 0:
                    out.append({"id": 0, "is_ai": True, "region": "domestic", "sentiment": "bullish",
                                "strength": 4, "terms": [], "reason": "", "confidence": "high"})
                elif idx == 1:
                    out.append({"id": 1, "is_ai": True, "region": "international", "sentiment": "bearish",
                                "strength": 3, "terms": [], "reason": "", "confidence": "medium"})
            return {"items": out}

        data = self._run(monkeypatch, fake_llm_json)
        assert calls["filter"] >= 1
        assert sorted(set(calls["classify_ids"])) == [0, 1]   # 仅入选 id 进入二阶段
        assert calls["classify_ids"].count(0) == 3            # 每批 3 次独立采样
        assert data["ai_size"] == 2                           # 被粗筛剔除的 idx=2 不回落任何规则
        slots = {s["key"]: s for s in data["slots"]}
        assert slots["dom_bull"]["item"]["title"].startswith("台积电")
        assert slots["intl_bear"]["item"]["title"].startswith("巴克莱")

    def test_stage1_failure_keeps_all_candidates(self, monkeypatch):
        """粗筛失败/输出非法 → 保留全部候选进二阶段；二阶段全空 → 诚实空槽（无规则兜底）。"""
        seen_ids = set()

        def fake_llm_json(*a, **k):
            if "初筛" in (k.get("system") or ""):
                raise RuntimeError("timeout")
            items_arg = (a[0] if a else "") or ""
            import json as _json
            payload = _json.loads(items_arg.split("\n", 1)[1] if "\n" in items_arg else items_arg)
            seen_ids.update(p["id"] for p in payload)
            return {"items": []}

        data = self._run(monkeypatch, fake_llm_json)
        assert seen_ids == set(range(41))  # 粗筛失败保留全部候选进入二阶段
        assert data["llm_classified"] == 0
        assert data["ai_size"] == 0
        assert data["classifier"] == "none"
        assert all(s["item"] is None for s in data["slots"])


class TestGoldenBoundarySet:
    """eval/golden 边界样本集：结构合法 + 评分函数定位准确。"""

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
            assert "prefilter" not in c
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
