"""
研判闭环（新闻解读 → 验证窗口 → 到期复盘 → 人工裁决）行为锁。

覆盖三层：
- unit：窗口/到期/状态派生/命中率/标的解析/枚举拒绝（纯逻辑，手算 oracle）
- integration：tmp_path 隔离建档→改窗口→裁决→读回；stub K 线算涨跌幅
- 契约：prompt 含 verification 字段、降级不伪造口径、重端点同步 def

诚实性约束在此钉死：涨跌≠对错、拿不到行情就说拿不到、无法判定不进命中率分母。
"""
import inspect
import os
from datetime import date, timedelta

import pandas as pd
import pytest

from financial_rag import prompts
from financial_rag.services import verdict as ledger
from financial_rag.services.analysis import _default_verification, _normalize_verification
from financial_rag.tools.analysis import verdict_tools


def _structured(**kw):
    base = {
        "verdict": "bullish",
        "confidence": "high",
        "verdict_reasoning": "订单落地",
        "verification": {"horizon_days": 5, "horizon_type": "trading",
                         "criteria": "看5个交易日内股价是否上行", "target": "寒武纪", "source": "llm"},
    }
    base.update(kw)
    return base


def _record(path, **kw):
    args = dict(session_id="s1", topic="寒武纪", news_text="寒武纪获大额订单",
                structured=_structured(), path=path)
    args.update(kw)
    return ledger.record(**args)


# ===================== 窗口与到期 =====================

@pytest.mark.unit
class TestVerificationWindow:
    def test_calendar_due_exact(self):
        due, est = ledger.compute_due("2026-11-20 10:00:00",
                                      {"horizon_days": 30, "horizon_type": "calendar"})
        assert due == "2026-12-20" and est is False

    def test_trading_due_is_estimate(self):
        """无交易日历 API：5 交易日 → ceil(5*7/5)+1 = 8 自然日，必须显式标近似。"""
        due, est = ledger.compute_due("2026-11-20", {"horizon_days": 5, "horizon_type": "trading"})
        assert due == "2026-11-28" and est is True

    def test_days_clamped_to_contract(self):
        assert ledger.compute_due("2026-11-20", {"horizon_days": 999, "horizon_type": "calendar"})[0] == "2027-01-19"
        assert ledger.compute_due("2026-11-20", {"horizon_days": 0, "horizon_type": "calendar"})[0] == "2026-11-21"

    def test_normalize_soft_errors_never_raise(self):
        """窗口越界只警告不重试：clamp + 回落，且留痕给用户。"""
        data = {"verification": {"horizon_days": 90, "horizon_type": "week", "criteria": "", "target": "寒武纪"}}
        warns = []
        _normalize_verification(data, "寒武纪获订单", warns)
        v = data["verification"]
        assert v["horizon_days"] == 60 and v["horizon_type"] == "trading" and v["source"] == "llm"
        assert len(warns) >= 3

    def test_missing_verification_gets_honest_default(self):
        data, warns = {}, []
        _normalize_verification(data, "原文", warns)
        assert data["verification"] == _default_verification()
        assert data["verification"]["criteria"] == "" and warns

    def test_target_not_in_source_warns(self):
        data = {"verification": {"horizon_days": 5, "horizon_type": "trading",
                                 "criteria": "看订单", "target": "不存在的公司"}}
        warns = []
        _normalize_verification(data, "寒武纪获订单", warns)
        assert any("未在原文找到" in w for w in warns)


# ===================== 标的解析（不猜代码） =====================

@pytest.mark.unit
class TestResolveTarget:
    @pytest.mark.critical
    def test_ai_sector_target_from_extended_dict(self):
        """AI 板块标的不在内置 STOCK_MAP，必须靠 stocks_extended.json 反查。"""
        assert ledger.resolve_target("寒武纪") == ("688256.SH", "A")

    def test_hk_and_unlisted_and_unknown(self):
        assert ledger.resolve_target("商汤")[1] == "HK"
        assert ledger.resolve_target("华为") == ("", "UNLISTED")
        assert ledger.resolve_target("某某不存在公司") == ("", "UNKNOWN")
        assert ledger.resolve_target("") == ("", "UNKNOWN")


# ===================== 状态派生与命中率 =====================

@pytest.mark.unit
class TestStatusAndHitRate:
    def test_status_derived_not_stored(self):
        today = date.today().strftime("%Y-%m-%d")
        past = (date.today() - timedelta(days=3)).strftime("%Y-%m-%d")
        future = (date.today() + timedelta(days=3)).strftime("%Y-%m-%d")
        assert ledger.derive_status({"due_at": past}, today) == "due"
        assert ledger.derive_status({"due_at": today}, today) == "due"   # 当天算到期
        assert ledger.derive_status({"due_at": future}, today) == "pending"
        assert ledger.derive_status({"due_at": past, "review": {"human_verdict": "correct"}}, today) == "reviewed"

    def test_days_left_sign(self):
        future = (date.today() + timedelta(days=4)).strftime("%Y-%m-%d")
        past = (date.today() - timedelta(days=2)).strftime("%Y-%m-%d")
        assert ledger.days_left({"due_at": future}) == 4
        assert ledger.days_left({"due_at": past}) == -2

    @pytest.mark.critical
    def test_hit_rate_excludes_inconclusive(self):
        """命中率 = correct/(correct+wrong)；无法判定单列，不美化数字。

        口径改造后命中率按 caliber 分列（顶层不给跨口径命中率）；
        无 caliber 字段的存量条目读取时推导为 reaction_v1。
        """
        entries = [{"review": {"human_verdict": v}} for v in
                   ("correct", "correct", "wrong", "inconclusive", "inconclusive")]
        s = ledger.summarize(entries)
        assert s["hit_rate"] is None                      # 跨口径不给，统计一律读 by_caliber
        assert s["by_caliber"]["reaction_v1"]["hit_rate"] == round(2 / 3, 4)
        assert s["inconclusive"] == 2 and s["reviewed"] == 5

    def test_hit_rate_none_without_decisive_review(self):
        assert ledger.summarize([])["by_caliber"]["terminal"]["hit_rate"] is None
        s = ledger.summarize([{"review": {"human_verdict": "inconclusive"}}])
        assert s["by_caliber"]["reaction_v1"]["hit_rate"] is None


# ===================== 台账落盘（tmp_path 隔离） =====================

@pytest.mark.integration
class TestLedgerRoundTrip:
    def test_record_review_readback(self, tmp_path):
        p = str(tmp_path / "source" / "verdict_ledger.json")
        e = _record(p)
        assert e["ts_code"] == "688256.SH" and e["market"] == "A"
        assert e["status"] == "pending" and e["price_ref"] is None and e["review"] is None
        assert len(e["news_excerpt"]) <= 300

        got = ledger.get_entry(e["id"], path=p)
        assert got["verification"]["criteria"] == "看5个交易日内股价是否上行"
        assert got["session_id"] == "s1"

        reviewed = ledger.save_review(e["id"], "wrong", "利好出尽反而跌", path=p)
        assert reviewed["status"] == "reviewed"
        assert ledger.get_entry(e["id"], path=p)["review"]["human_verdict"] == "wrong"
        s = ledger.summarize(ledger.list_entries(path=p))
        assert s["by_caliber"]["terminal"]["hit_rate"] == 0.0   # 新条目一律终局口径

    def test_window_edit_keeps_original_and_recomputes_due(self, tmp_path):
        """改过程观察窗（target=observation）：旧行为不变；终局条目默认改的是终局窗。"""
        p = str(tmp_path / "led.json")
        e = _record(p)
        old_due = e["due_at"]
        edited = ledger.update_window(e["id"], horizon_days=10, horizon_type="calendar",
                                      criteria="看订单是否确认收入",
                                      target="observation", path=p)
        assert edited["due_at"] != old_due and edited["due_is_estimate"] is False
        assert edited["window_edited"] is True and edited["verification"]["source"] == "user"
        assert edited["original_verification"]["horizon_days"] == 5

        again = ledger.update_window(e["id"], horizon_days=20, target="observation", path=p)
        assert again["original_verification"]["horizon_days"] == 5   # 原窗口只留第一次的证

    def test_reviewed_entry_rejects_window_edit(self, tmp_path):
        p = str(tmp_path / "led.json")
        e = _record(p)
        ledger.save_review(e["id"], "correct", path=p)
        with pytest.raises(ValueError):
            ledger.update_window(e["id"], horizon_days=9, path=p)

    def test_illegal_review_enum_rejected(self, tmp_path):
        p = str(tmp_path / "led.json")
        e = _record(p)
        with pytest.raises(ValueError):
            ledger.save_review(e["id"], "maybe", path=p)
        assert ledger.get_entry(e["id"], path=p)["review"] is None

    def test_missing_verification_falls_back_to_default(self, tmp_path):
        p = str(tmp_path / "led.json")
        e = _record(p, structured={"verdict": "neutral"})
        assert e["verification"]["source"] == "default" and e["verification"]["criteria"] == ""

    def test_target_falls_back_to_first_entity(self, tmp_path):
        p = str(tmp_path / "led.json")
        e = _record(p, structured={"verdict": "bullish", "verification": {"horizon_days": 5}},
                    entities={"companies": [{"name": "海光信息"}]})
        assert e["target_name"] == "海光信息" and e["ts_code"] == "688041.SH"

    def test_list_filter_and_order(self, tmp_path):
        p = str(tmp_path / "led.json")
        a = _record(p, topic="A", news_text="资料A：寒武纪获大额订单")
        b = _record(p, topic="B", news_text="资料B：海光信息发布新一代芯片")
        ledger.save_review(b["id"], "inconclusive", path=p)
        assert [e["id"] for e in ledger.list_entries("reviewed", path=p)] == [b["id"]]
        assert [e["id"] for e in ledger.list_entries("pending", path=p)] == [a["id"]]
        assert len(ledger.list_entries("all", path=p)) == 2

    def test_same_material_reuses_entry(self, tmp_path):
        """同一份资料去重：重析复用未裁决建档；裁决后重析开新周期。"""
        p = str(tmp_path / "led.json")
        a = _record(p)
        b = _record(p)
        assert b["id"] == a["id"] and b["deduplicated"] is True
        assert b["reanalyze_count"] == 1
        assert len(ledger.list_entries(path=p)) == 1
        ledger.save_review(a["id"], "correct", path=p)
        c = _record(p)
        assert c["id"] != a["id"] and not c.get("deduplicated")
        assert len(ledger.list_entries(path=p)) == 2

    def test_boilerplate_variant_reuses_entry(self, tmp_path):
        """同一资料加标题/网页样板后重析，shingle 包含度仍判同。"""
        p = str(tmp_path / "led.json")
        body = "某公司宣布新一代芯片量产，性能较上代提升四倍，获多家头部客户订单。" * 6
        a = _record(p, news_text=body)
        b = _record(p, news_text="首页 新闻 公告 发布时间 2026-12-03 分类 半导体 " + body)
        assert b["id"] == a["id"] and b["deduplicated"] is True


# ===================== 行情参考（stub K 线，手算 oracle） =====================

@pytest.mark.integration
class TestPriceRef:
    def _df(self):
        return pd.DataFrame({
            "date": pd.to_datetime(["2026-11-20", "2026-11-23", "2026-11-24"]),
            "close": [100.0, 105.0, 110.0],
        })

    @pytest.mark.critical
    def test_change_pct_oracle(self, monkeypatch):
        """基准价=研判日当天或之前最近交易日收盘；覆盖交易日数以 K 线行数为准。"""
        monkeypatch.setattr("financial_rag.datasources.tushare_client.fetch_stock_kline",
                            lambda ts_code, days=30, period="daily": self._df())
        entry = {"created_at": "2026-11-23 10:00:00", "verdict": "bullish",
                 "target_name": "寒武纪", "market": "A",
                 "verification": {"horizon_days": 5, "horizon_type": "trading"}}
        ref = verdict_tools._fetch_a_share_ref(entry, "688256.SH")
        assert ref["available"] is True
        assert ref["base_date"] == "2026-11-23" and ref["base_close"] == 105.0
        assert ref["last_date"] == "2026-11-24" and ref["last_close"] == 110.0
        assert ref["change_pct"] == 4.76           # (110-105)/105*100
        assert ref["trading_days_covered"] == 1
        assert ref["direction_match"] is True      # 仅参考，不代表判对

    def test_bearish_direction_and_neutral_null(self, monkeypatch):
        monkeypatch.setattr("financial_rag.datasources.tushare_client.fetch_stock_kline",
                            lambda ts_code, days=30, period="daily": self._df())
        entry = {"created_at": "2026-11-20", "verdict": "bearish", "verification": {"horizon_days": 5}}
        assert verdict_tools._fetch_a_share_ref(entry, "688256.SH")["direction_match"] is False
        entry["verdict"] = "neutral"
        assert verdict_tools._fetch_a_share_ref(entry, "688256.SH")["direction_match"] is None

    def test_empty_kline_is_honest_unavailable(self, monkeypatch):
        monkeypatch.setattr("financial_rag.datasources.tushare_client.fetch_stock_kline",
                            lambda ts_code, days=30, period="daily": pd.DataFrame())
        entry = {"created_at": "2026-11-20", "verdict": "bullish", "verification": {}}
        ref = verdict_tools._fetch_a_share_ref(entry, "688256.SH")
        assert ref["available"] is False and "change_pct" not in ref

    def test_kline_not_covering_base_day(self, monkeypatch):
        df = pd.DataFrame({"date": pd.to_datetime(["2026-11-25"]), "close": [100.0]})
        monkeypatch.setattr("financial_rag.datasources.tushare_client.fetch_stock_kline",
                            lambda ts_code, days=30, period="daily": df)
        entry = {"created_at": "2026-11-20", "verdict": "bullish", "verification": {}}
        ref = verdict_tools._fetch_a_share_ref(entry, "688256.SH")
        assert ref["available"] is False and "基准价" in ref["reason"]

    @pytest.mark.parametrize("market,name", [("UNLISTED", "华为"), ("UNKNOWN", ""), ("HK", "商汤")])
    def test_non_a_index_ref_available_no_stock_network(self, monkeypatch, market, name):
        """港股/未上市/未识别：个股不碰网络（boom），但指数主口径验证可用。

        预测目标是科创50指数，验证主口径就用指数——任何标的都能做指数级验证。
        """
        def _boom(*a, **kw):
            raise AssertionError("不该拉个股行情")
        monkeypatch.setattr("financial_rag.datasources.tushare_client.fetch_stock_kline", _boom)
        monkeypatch.setattr("financial_rag.services.market.get_index_kline",
                            lambda index_code="000688.SH", days=120, path=None: (self._df(), "mock"))
        entry = {"id": "vd_x", "ts_code": "00020.HK" if market == "HK" else "",
                 "market": market, "target_name": name,
                 "created_at": "2026-11-23 10:00:00", "verdict": "bullish",
                 "verification": {"horizon_days": 5, "horizon_type": "trading"}}
        monkeypatch.setattr(ledger, "get_entry", lambda vid, **kw: entry)
        monkeypatch.setattr(ledger, "save_price_ref", lambda vid, ref, **kw: entry)
        out = verdict_tools.fetch_verdict_price_ref("vd_x")
        ref = out["price_ref"]
        assert ref["available"] is True and ref["data_source"] == "mock"
        assert ref["index_code"] == "000688.SH" and ref["change_pct"] == 4.76
        assert ref["stock_ref"] is None          # 非 A 股不拉个股辅助
        assert ref["magnitude_check"] is None    # 无 star50_impact 不伪造对照


# ===================== 契约锁 =====================

@pytest.mark.unit
class TestContracts:
    @pytest.mark.critical
    def test_prompt_has_verification_schema(self):
        tpl = prompts.NEWS_ASSESSMENT_SYSTEM
        for field in ("verification", "horizon_days", "horizon_type", "criteria", "target"):
            assert field in tpl, f"prompt 缺验证窗口字段: {field}"

    def test_fallback_prompt_untouched(self):
        """降级 prompt 的段落标记是解析器契约，不得被验证窗口改动波及。"""
        tpl = prompts.NEWS_ASSESSMENT_FALLBACK_SYSTEM
        assert "verification" not in tpl
        for marker in ("【判断】", "【关键信号】"):
            assert marker in tpl

    def test_degraded_paths_do_not_fabricate_criteria(self):
        from financial_rag.services.analysis import _text_to_structured_news
        s = _text_to_structured_news("【判断】利好\n【关键信号】\n- 订单落地", "bullish", "high")
        assert s["degraded"] is True
        assert s["verification"]["criteria"] == "" and s["verification"]["source"] == "default"

    def test_registry_exposes_three_verdict_tools(self):
        from financial_rag.tools.core import create_financial_registry
        names = set(create_financial_registry().functions)
        assert {"record_news_verdict", "fetch_verdict_price_ref", "review_news_verdict"} <= names

    def test_price_ref_endpoint_is_sync_def(self):
        """重端点必须同步 def（FastAPI 自动进线程池），否则拉行情阻塞事件循环。"""
        from financial_rag.api import verdict_router
        assert not inspect.iscoroutinefunction(verdict_router.api_verdict_price_ref)

    def test_five_endpoints_registered(self):
        from financial_rag.api.verdict_router import router
        paths = {(r.path, tuple(sorted(r.methods))) for r in router.routes}
        assert ("/api/verdicts", ("GET",)) in paths
        assert ("/api/verdicts/{verdict_id}", ("GET",)) in paths
        for sub in ("price-ref", "review", "window"):
            assert (f"/api/verdicts/{{verdict_id}}/{sub}", ("POST",)) in paths

    def test_ledger_registered_in_data_layer_as_source(self):
        from financial_rag.services import data_layer
        store = next(s for s in data_layer.STORE_REGISTRY if s["id"] == "verdict_ledger")
        assert store["layer"] == "source" and store["regenerable"] is False
        assert store["owner"] == "services/verdict.py"


# ===================== 终局结算窗 + 过程观察窗（新旧口径分列） =====================

@pytest.mark.unit
class TestDualPhaseObservation:
    def test_new_review_enums_accepted(self, tmp_path):
        p = str(tmp_path / "led.json")
        e = _record(p)
        for hv in ("unfermented", "superseded"):
            reviewed = ledger.save_review(e["id"], hv, path=p)
            assert reviewed["review"]["human_verdict"] == hv

    def test_unfermented_superseded_outside_hit_rate(self, tmp_path):
        """未发酵/被覆盖与无法判定一样不进命中率分母（不美化数字）。"""
        p = str(tmp_path / "led.json")
        a = _record(p, news_text="资料A：寒武纪获大额订单")
        b = _record(p, news_text="资料B：海光信息发布新一代芯片")
        c = _record(p, news_text="资料C：中芯国际产能扩张")
        ledger.save_review(a["id"], "correct", path=p)
        ledger.save_review(b["id"], "unfermented", path=p)
        ledger.save_review(c["id"], "superseded", path=p)
        s = ledger.summarize(ledger.list_entries(path=p))
        assert s["by_caliber"]["terminal"]["hit_rate"] == 1.0
        assert s["unfermented"] == 1 and s["superseded"] == 1

    def test_ferment_due_default_calendar_30(self, tmp_path):
        """终局窗缺失补诚实默认 30 自然日（固定窗，不编造兑现判据），到期精确（calendar 不需交易日历）。"""
        from datetime import datetime, timedelta
        p = str(tmp_path / "led.json")
        e = _record(p)
        assert e["caliber"] == "terminal"
        assert e["fermentation"]["source"] == "default"
        assert e["fermentation"]["horizon_days"] == 30
        assert e["fermentation"]["horizon_type"] == "calendar"
        assert e["fermentation"]["criteria"] == "" and e["fermentation"]["basis"] == ""
        base = datetime.strptime(e["created_at"], "%Y-%m-%d %H:%M:%S")
        assert e["ferment_due_at"] == (base + timedelta(days=30)).strftime("%Y-%m-%d")
        assert e["ferment_due_is_estimate"] is False
        assert e["ferment_price_ref"] is None
        assert isinstance(e["ferment_days_left"], int)
        # 裁决窗 = 终局窗（不是过程观察窗）
        assert e["terminal_due_at"] == e["ferment_due_at"]
        assert e["terminal_days_left"] == e["ferment_days_left"]

    def test_terminal_window_edit_clamps_and_keeps_original(self, tmp_path):
        """终局口径默认改终局窗：固定自然日、固定 30（越界 clamp）、只留第一次的原窗作证。"""
        from datetime import datetime, timedelta
        p = str(tmp_path / "led.json")
        e = _record(p)
        edited = ledger.update_window(e["id"], horizon_days=999, horizon_type="trading",
                                      criteria="看到终局日订单是否转化为收入", path=p)
        base = datetime.strptime(edited["created_at"], "%Y-%m-%d %H:%M:%S")
        assert edited["fermentation"]["horizon_days"] == 30
        assert edited["fermentation"]["horizon_type"] == "calendar"   # 传入 trading 被忽略
        assert edited["fermentation"]["source"] == "user"
        assert edited["original_fermentation"]["horizon_days"] == 30
        assert edited["ferment_due_at"] == (base + timedelta(days=30)).strftime("%Y-%m-%d")

        again = ledger.update_window(e["id"], horizon_days=5, path=p)
        assert again["fermentation"]["horizon_days"] == 30               # 下限 clamp
        assert again["original_fermentation"]["horizon_days"] == 30     # 原窗只留第一次的证

    def test_normalize_fermentation_clamps_and_forces_calendar(self):
        from financial_rag.services.analysis_contract import _normalize_fermentation
        data = {"fermentation": {"horizon_days": 15, "criteria": "", "horizon_type": "trading"}}
        warns = []
        _normalize_fermentation(data, warns)
        f = data["fermentation"]
        assert f["horizon_days"] == 30 and f["horizon_type"] == "calendar" and f["source"] == "llm"
        assert f["basis"] == "" and len(warns) >= 2      # 越界 clamp + criteria 为空
        data_hi = {"fermentation": {"horizon_days": 999, "criteria": "看到终局日累计兑现"}}
        _normalize_fermentation(data_hi, [])
        assert data_hi["fermentation"]["horizon_days"] == 30
        data2 = {"fermentation": "非法结构"}
        _normalize_fermentation(data2, [])
        assert data2["fermentation"] is None

    def test_caliber_split_and_terminal_due_derivation(self, tmp_path):
        """新旧口径分列统计 + 终局裁决窗派生；旧条目零迁移（caliber 读取时推导，不回写）。"""
        p = str(tmp_path / "led.json")
        new = _record(p, news_text="新口径资料：寒武纪获大额订单")
        data = ledger.load_ledger(p)
        legacy = dict(data["entries"][new["id"]])
        legacy.pop("caliber", None)              # 存量条目没有 caliber 字段
        legacy["id"] = "vd_legacy"
        legacy["news_fingerprint"] = "legacy_fp"
        legacy["news_shingles"] = ["legacy_shingle"]
        data["entries"]["vd_legacy"] = legacy
        ledger._save_ledger(data, p)

        got_new = ledger.get_entry(new["id"], path=p)
        got_old = ledger.get_entry("vd_legacy", path=p)
        assert got_new["caliber"] == "terminal"
        assert got_old["caliber"] == "reaction_v1"
        assert got_new["terminal_due_at"] == got_new["ferment_due_at"] != ""
        assert got_old["terminal_due_at"] == "" and got_old["terminal_days_left"] is None

        ledger.save_review(new["id"], "correct", path=p)
        ledger.save_review("vd_legacy", "wrong", path=p)
        s = ledger.summarize(ledger.list_entries(path=p))
        assert s["hit_rate"] is None and s["calibration"] is None and s["magnitude"] is None
        assert s["by_caliber"]["terminal"]["hit_rate"] == 1.0
        assert s["by_caliber"]["reaction_v1"]["hit_rate"] == 0.0
        assert "by_caliber" in s["note"]


@pytest.mark.integration
class TestFermentPriceRef:
    def test_ferment_phase_calendar_deadline(self, monkeypatch):
        """终局窗按自然日截止：数据未越过截止日→窗口未走完；旧口径条目幅度锚在 reaction 窗，此处不对照。"""
        df = pd.DataFrame({
            "date": pd.to_datetime(["2026-11-20", "2026-11-23", "2026-11-24"]),
            "close": [100.0, 105.0, 110.0],
        })
        monkeypatch.setattr("financial_rag.services.market.get_index_kline",
                            lambda index_code="000688.SH", days=120, path=None: (df, "mock"))
        entry = {"created_at": "2026-11-20", "verdict": "bullish",
                 "verification": {"horizon_days": 5, "horizon_type": "trading"},
                 "fermentation": {"horizon_days": 15, "horizon_type": "calendar"}}
        ref = verdict_tools._fetch_index_ref(entry, phase="fermentation")
        assert ref["available"] is True and ref["phase"] == "fermentation"
        assert ref["window_complete"] is False      # 数据只到 11-24，未到 15 自然日截止
        assert ref["change_pct"] == 10.0            # (110-100)/100*100
        assert ref["magnitude_check"] is None       # 旧口径（无 caliber）不在此窗做幅度对照

    def test_terminal_phase_does_magnitude_check(self, monkeypatch):
        """终局口径：幅度预期锚定终局窗，fermentation 出 magnitude_check；过程观察窗降级不对照。"""
        df = pd.DataFrame({
            "date": pd.to_datetime(["2026-11-20", "2026-11-23", "2026-11-24"]),
            "close": [100.0, 105.0, 110.0],
        })
        monkeypatch.setattr("financial_rag.services.market.get_index_kline",
                            lambda index_code="000688.SH", days=120, path=None: (df, "mock"))
        entry = {"created_at": "2026-11-20", "verdict": "bullish", "caliber": "terminal",
                 "verification": {"horizon_days": 5, "horizon_type": "trading"},
                 "fermentation": {"horizon_days": 15, "horizon_type": "calendar"},
                 "star50_impact": {"magnitude_pct": [2.0, 8.0]}}
        ref = verdict_tools._fetch_index_ref(entry, phase="fermentation")
        mc = ref["magnitude_check"]
        assert mc["expected"] == [2.0, 8.0] and mc["actual"] == 10.0
        assert mc["in_range"] is False and mc["deviation_pp"] == 2.0
        assert "终局结算窗" in ref["note"]
        # 过程观察窗降级：只看是否即时定价，不做幅度对照
        obs = verdict_tools._fetch_index_ref(entry, phase="reaction")
        assert obs["magnitude_check"] is None and "过程观察窗" in obs["note"]


# ===================== 事件链（在途前情注入 + 台账关联） =====================

@pytest.mark.integration
class TestEventChain:
    def _chain(self, rid, relation="reinforce"):
        return {"related_verdict_id": rid, "relation": relation,
                "reason": "细则强化前事件", "combined_view": "利好放大"}

    def test_chain_record_and_backlink(self, tmp_path):
        p = str(tmp_path / "led.json")
        a = _record(p, topic="前情", news_text="前情事件：国家级补贴政策落地，量化规模超预期")
        b = _record(p, topic="后续", news_text="后续事件：政策细则发布，补贴范围扩大",
                    structured=_structured(chain_relation=self._chain(a["id"])))
        assert b["chain"]["related_verdict_id"] == a["id"]
        assert b["chain"]["relation"] == "reinforce"
        got_a = ledger.get_entry(a["id"], path=p)
        assert got_a["chain_links"][0]["id"] == b["id"]
        assert got_a["chain_links"][0]["relation"] == "reinforce"

    def test_invalid_related_id_dropped_not_blocking(self, tmp_path):
        """编造/不存在的前情 id：丢弃关联但建档不受影响（软错）。"""
        p = str(tmp_path / "led.json")
        b = _record(p, structured=_structured(chain_relation=self._chain("vd_不存在的id")))
        assert b["id"] and b["chain"] is None
        bad = _record(p, news_text="另一份资料：行业价格战爆发",
                      structured=_structured(chain_relation={"related_verdict_id": b["id"], "relation": "非法枚举"}))
        assert bad["chain"] is None

    def test_override_does_not_auto_close_old_entry(self, tmp_path):
        """覆盖不自动关闭旧条目：机器给证据，人裁决 superseded。"""
        p = str(tmp_path / "led.json")
        a = _record(p, news_text="前情事件：某龙头获大额订单")
        _record(p, news_text="后续事件：订单取消公告",
                structured=_structured(chain_relation=self._chain(a["id"], "override")))
        got_a = ledger.get_entry(a["id"], path=p)
        assert got_a["review"] is None and got_a["status"] != "reviewed"

    def test_find_active_related_full_injection_and_exclusions(self, tmp_path):
        """全量注入不预筛：类型/措辞/标的不同的在途事件也能被看到（相关性交 LLM 判）。"""
        p = str(tmp_path / "led.json")
        mat = {"event_type": "policy_regulation", "score": 70, "is_material": True}
        a = _record(p, news_text="政策A：国家级算力补贴政策正式落地", materiality=mat)
        b = _record(p, news_text="完全不相干措辞：海外推理架构新品发布，显存占用大降",
                    materiality={"event_type": "capacity_production", "score": 60, "is_material": True})
        hits = ledger.find_active_related(news_text="新新闻：另一件重大事件", path=p)
        assert {c["id"] for c in hits} == {a["id"], b["id"]}
        # 同一份资料排除（去重层口径不变）
        hits2 = ledger.find_active_related(news_text="政策A：国家级算力补贴政策正式落地", path=p)
        assert [c["id"] for c in hits2] == [b["id"]]
        # 已裁决排除
        ledger.save_review(a["id"], "correct", path=p)
        hits3 = ledger.find_active_related(news_text="新新闻：另一件重大事件", path=p)
        assert [c["id"] for c in hits3] == [b["id"]]
        # limit 上限按创建时间倒序
        assert len(ledger.find_active_related(news_text="新新闻", limit=1, path=p)) == 1


@pytest.mark.integration
class TestManualChainLink:
    """人工关联/解除事件链：机器漏连时人补上（双向落盘，不影响裁决与命中率）。"""

    def test_link_and_unlink_bidirectional(self, tmp_path):
        p = str(tmp_path / "led.json")
        a = _record(p, news_text="前情事件：国家级补贴政策落地")
        b = _record(p, news_text="后续事件：补贴细则发布")
        out = ledger.link_chain(b["id"], a["id"], "weaken", "细则力度不及预期", path=p)
        assert out["chain"]["related_verdict_id"] == a["id"]
        assert out["chain"]["relation"] == "weaken" and out["chain"]["reason"] == "细则力度不及预期"
        assert ledger.get_entry(a["id"], path=p)["chain_links"][0]["id"] == b["id"]
        ledger.unlink_chain(b["id"], path=p)
        assert ledger.get_entry(b["id"], path=p)["chain"] is None
        assert ledger.get_entry(a["id"], path=p)["chain_links"] == []

    def test_link_invalid_self_missing(self, tmp_path):
        p = str(tmp_path / "led.json")
        a = _record(p, news_text="前情事件：某龙头获大额订单")
        b = _record(p, news_text="后续事件：行业价格战爆发")
        with pytest.raises(ValueError):
            ledger.link_chain(b["id"], a["id"], "非法枚举", path=p)
        with pytest.raises(ValueError):
            ledger.link_chain(b["id"], b["id"], "reinforce", path=p)
        with pytest.raises(ValueError):
            ledger.link_chain(b["id"], "vd_不存在", "reinforce", path=p)
        assert ledger.link_chain("vd_不存在", a["id"], "reinforce", path=p) == {}
        assert ledger.get_entry(b["id"], path=p)["chain"] is None

    def test_relink_removes_old_backlink(self, tmp_path):
        """换链先摘旧目标的反向链接，不残留（_apply_chain 旧链读取修复锁）。"""
        p = str(tmp_path / "led.json")
        a = _record(p, news_text="前情A：国家级补贴政策落地")
        b = _record(p, news_text="前情B：大基金三期注册成立")
        c = _record(p, news_text="后续事件：补贴细则发布")
        ledger.link_chain(c["id"], a["id"], "reinforce", path=p)
        ledger.link_chain(c["id"], b["id"], "override", path=p)
        assert ledger.get_entry(a["id"], path=p)["chain_links"] == []
        assert ledger.get_entry(b["id"], path=p)["chain_links"][0]["id"] == c["id"]
        assert ledger.get_entry(c["id"], path=p)["chain"]["related_verdict_id"] == b["id"]

    def test_link_reviewed_entry_keeps_hit_rate(self, tmp_path):
        """已裁决条目也可关联（链是观测事实），命中率不受影响。"""
        p = str(tmp_path / "led.json")
        a = _record(p, news_text="前情事件：某龙头获大额订单")
        b = _record(p, news_text="后续事件：订单取消公告")
        ledger.save_review(a["id"], "correct", path=p)
        ledger.link_chain(b["id"], a["id"], "override", path=p)
        assert ledger.get_entry(a["id"], path=p)["chain_links"][0]["id"] == b["id"]
        s = ledger.summarize(ledger.list_entries(path=p))
        assert s["by_caliber"]["terminal"]["hit_rate"] == 1.0 and s["correct"] == 1