"""
信息减法层锁 — 批内转载合并 + 台账旧闻剔除（数学先做减法，不做精度）。

病根（2026-12 用户拍板）：话题调研抓 20 条零过滤全喂 LLM，同一事件 N 家转载
被误当 N 条独立证据，重复内容吃掉 combined_text 6000 字预算挤出独立信息。

契约：
  - 同稿转载（含标题/样板变体）合并为一条代表，coverage_count = 簇大小
  - 代表选取：量化信息多 > 内容更长 > publish_time 更早
  - 不同事件不误合并；短文本无 shingle 原样保留（不误杀）
  - known_shingles（台账）命中 → 整簇 stale 剔除；台账空 → 仅批内去重
  - stats 恒等式 raw = kept + merged + stale；kept 保持原始相对顺序

纯单元，零 LLM、零网络。包含度阈值 0.55 与台账同一资料判定同口径。
"""
import pytest

from financial_rag.services.info_filter import filter_news_batch
from financial_rag.services.verdict import news_shingles

pytestmark = pytest.mark.unit

_BASE = "工信部发布人工智能产业新政，明确三年补贴规划，首批试点覆盖十家龙头企业，量化目标清晰。"
_OTHER = "某芯片公司发布新一代推理加速卡，性能提升两倍，已获得多家云厂商订单，预计下半年量产。"


def _item(title, content, source="src", publish_time="2026-12-01"):
    return {"title": title, "content": content, "source": source, "publish_time": publish_time}


class TestMerge:
    def test_reprints_merged_with_coverage(self):
        """同稿 + 标题/样板变体合并为一条，coverage_count 记同报热度。"""
        items = [
            _item("工信部发布AI新政", _BASE, source="A"),
            _item("【重磅】工信部发布AI新政_财经频道", _BASE + "责任编辑：张三 免责声明：本文仅代表作者观点。", source="B"),
            _item("工信部发布AI新政", _BASE, source="C"),
        ]
        kept, stats = filter_news_batch(items)
        assert len(kept) == 1
        assert kept[0]["coverage_count"] == 3
        assert stats == {"raw": 3, "kept": 1, "merged": 2, "stale": 0}

    def test_distinct_events_not_merged(self):
        kept, stats = filter_news_batch([_item("新政", _BASE), _item("加速卡", _OTHER)])
        assert len(kept) == 2
        assert stats["merged"] == 0

    def test_short_text_kept_as_is(self):
        """归一化不足 10 字无 shingle：不参与合并、原样保留。"""
        kept, stats = filter_news_batch([_item("短讯", "利好"), _item("新政", _BASE)])
        assert len(kept) == 2
        assert stats["kept"] == 2

    def test_representative_prefers_quant(self):
        a = "工信部发布人工智能产业新政，明确补贴规划，首批试点覆盖龙头企业。"
        b = a + "补贴500亿元，同比增长30%，首批十家。"
        kept, _ = filter_news_batch([_item("新政", a), _item("新政详版", b)])
        assert len(kept) == 1
        assert "500亿" in kept[0]["content"]

    def test_original_order_preserved(self):
        items = [_item("加速卡", _OTHER), _item("新政", _BASE),
                 _item("新政转载", _BASE), _item("短讯", "利好")]
        kept, _ = filter_news_batch(items)
        assert [k["title"] for k in kept] == ["加速卡", "新政", "短讯"]


class TestStale:
    def test_known_material_excluded(self):
        """台账已建档资料命中 → 整簇剔除（含转载），不再计 merged。"""
        known = [news_shingles(f"新政 {_BASE}")]
        items = [_item("新政", _BASE), _item("新政转载", _BASE), _item("加速卡", _OTHER)]
        kept, stats = filter_news_batch(items, known)
        assert len(kept) == 1 and kept[0]["title"] == "加速卡"
        assert stats == {"raw": 3, "kept": 1, "merged": 0, "stale": 2}

    def test_empty_ledger_only_dedup(self):
        kept, stats = filter_news_batch([_item("新政", _BASE), _item("新政转载", _BASE)], [])
        assert len(kept) == 1
        assert stats["stale"] == 0


class TestStats:
    def test_identity_and_empty_batch(self):
        kept, stats = filter_news_batch([])
        assert kept == []
        assert stats == {"raw": 0, "kept": 0, "merged": 0, "stale": 0}
        items = [_item("新政", _BASE), _item("新政转载", _BASE), _item("加速卡", _OTHER),
                 _item("旧闻", _OTHER + "补充背景。")]
        known = [news_shingles(f"加速卡 {_OTHER}")]
        kept, stats = filter_news_batch(items, known)
        assert stats["raw"] == stats["kept"] + stats["merged"] + stats["stale"]