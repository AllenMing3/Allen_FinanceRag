"""
研判 prompt 质量三修复 — 截断标记 / 输出校验 / 降级诚实化。

病根：
  1. text[:3000] 硬截断无标记 → LLM 把残文当全文，"信息不足"误判不可见
  2. rubric/verdict 一致性零程序化校验 → 非法 verdict、编造 evidence 静默流过
  3. 降级解析器伪造结构化数据 → impact 四维复制 verdict、severity 固定3、
     watch_next 固定套话，假数据冒充真分析

契约：
  - _truncate_for_prompt: >_PROMPT_TEXT_LIMIT（6000）字截断并追加标记；≤限额恒等
  - _validate_assessment: 硬错（verdict/confidence 非法枚举）→ 重试一次
    （use_cache=False 防缓存命中同一错误响应），仍失败走 free-text 降级；
    高价值软错（evidence 不在原文/概率缺失越界/幅度 basis 空）→ 带违规清单修复一轮
    （上限仍为 2 次 JSON 调用，可修复项减少且总警告不增加才采纳）；其余软错 → stats.validation_warnings
  - 降级 structured: degraded=True，无 impact/watch_next 伪造字段，
    severity 缺失不填假值，无占位信号/套话风险
  - stats 新增 validation_warnings / input_truncated（只增不改）

离线约束：_StubCaller 替代 LLMCaller（同 test_analysis_provenance 模式），
不碰真实 LLM/网络。

按项目四条测试标准组织：① 证明效果 ② 可观测 ③ 一致性 ④ 回归锁定
"""
from types import SimpleNamespace

import pytest

from financial_rag.judge import analysis as svc

pytestmark = pytest.mark.unit


# ===================== LLMCaller 桩（支持多次调用序列） =====================

class _StubCaller:
    """call_json 按 json_results 序列逐次返回；记录每次收到的 user prompt。"""

    json_results = []
    json_error = None
    text_content = ""
    text_error = None
    prompts = []
    json_calls = 0

    def __init__(self, llm):
        pass

    def call_json(self, user, **kwargs):
        # 事件预分类（轻量小调用）：短路返回，不占用研判调用序列、不计 prompts/json_calls
        if "金融新闻事件分类器" in (kwargs.get("system") or ""):
            return {"event_type": "other"}
        _StubCaller.prompts.append(user)
        _StubCaller.json_calls += 1
        if self.json_error:
            raise self.json_error
        idx = min(_StubCaller.json_calls - 1, len(self.json_results) - 1)
        data = self.json_results[idx] if self.json_results else None
        if kwargs.get("return_meta"):
            meta = {"elapsed_ms": 0.0, "attempts": 1,
                    "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                    "finish_reason": "stop", "cache_hit": False, "model": "stub"}
            return data, meta
        return data

    def call(self, user, **kwargs):
        if self.text_error:
            raise self.text_error
        return SimpleNamespace(content=self.text_content, usage={},
                               finish_reason="stop", model="stub")


@pytest.fixture
def stub_caller(monkeypatch):
    _StubCaller.json_results = []
    _StubCaller.json_error = None
    _StubCaller.text_content = ""
    _StubCaller.text_error = None
    _StubCaller.prompts = []
    _StubCaller.json_calls = 0
    monkeypatch.setattr("financial_rag.llm.caller.LLMCaller", _StubCaller)
    return _StubCaller


def _valid_data(**over):
    """合法主路径输出基线（evidence 逐字来自 _NEWS_TEXT）。"""
    data = {
        "verdict": "bullish", "confidence": "high",
        # verdict_grade 是 schema 必填字段（verdict=neutral 时为 null）；基线补齐防误报
        "verdict_grade": "moderate",
        "verdict_reasoning": "营收增长30%支撑利好",
        "key_signals": [
            {"signal": "营收增长", "severity": 4, "type": "positive",
             "evidence": "营收增长30%"},
            {"signal": "订单充足", "severity": 3, "type": "positive",
             "evidence": "订单额超50亿美元"},
        ],
        "analysis": "分析正文",
        # 验证窗口已进主路径契约（缺失会补默认并留软警告）
        "verification": {"horizon_days": 5, "horizon_type": "trading",
                         "criteria": "看5个交易日内股价是否上行", "target": "英伟达"},
        # 下一个重要节点已进主路径契约（缺失会回落系统兜底并留软警告；
        # 2026-12 内容校验：空转节点/与验证窗口同窗同型会被判无效，基线用真实事件；
        # 2026-12 依据脚手架：dimension/basis 必填，news_stated 需原文逐字 evidence）
        "next_node": {"dimension": "type_norm", "in_days": 10, "horizon_type": "trading",
                      "event": "Q3财报披露", "criteria": "看营收是否兑现30%增长",
                      "basis": "业绩兑现是本次判断能否成立的最直接验证", "evidence": ""},
        # 概率输出层（2026-12 P0）：缺失只留软警告，不阻断主链路
        "probabilities": {"p_hit": 0.72, "p_big_move": 0.4},
    }
    data.update(over)
    return data


_NEWS_TEXT = "英伟达发布新一代芯片，营收增长30%，订单额超50亿美元。"
_FREETEXT = "【判断】利空\n【置信度】高\n【关键信号】\n- 订单下滑\n【影响分析】\n因果链正文"


# ======================================================================
# ① 截断标记：超长输入不再静默硬切
# ======================================================================

class TestTruncationMarker:
    def test_short_text_identity(self):
        assert svc._truncate_for_prompt("短文本") == "短文本"

    def test_boundary_limit_identity(self):
        text = "字" * svc._PROMPT_TEXT_LIMIT
        assert svc._truncate_for_prompt(text) == text

    def test_long_text_has_marker(self):
        limit = svc._PROMPT_TEXT_LIMIT
        out = svc._truncate_for_prompt("字" * (limit + 1000))
        assert out.startswith("字" * limit)
        assert "截断" in out[limit:]

    def test_news_prompt_carries_marker(self, stub_caller):
        stub_caller.json_results = [_valid_data()]
        svc.analyze_news_text("长" * (svc._PROMPT_TEXT_LIMIT + 1000) + _NEWS_TEXT, llm=object(),
                              retriever=None, kb_built=False)
        # 长文先触发事实压缩（prompts[0]），研判 prompt 是最后一次调用
        assert "截断" in stub_caller.prompts[-1]

    def test_news_stats_input_truncated(self, stub_caller):
        stub_caller.json_results = [_valid_data()]
        r = svc.analyze_news_text("长" * (svc._PROMPT_TEXT_LIMIT + 1000), llm=object(),
                                  retriever=None, kb_built=False)
        assert r["assessment_stats"]["input_truncated"] is True

    def test_short_input_not_truncated(self, stub_caller):
        stub_caller.json_results = [_valid_data()]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["assessment_stats"]["input_truncated"] is False
        assert "截断" not in stub_caller.prompts[0]


# ======================================================================
# ②④ 输出校验：硬错重试 + 软错警告（回归锁定）
# ======================================================================

class TestValidationHardRetry:
    def test_illegal_verdict_retries_then_succeeds(self, stub_caller):
        stub_caller.json_results = [
            _valid_data(verdict="maybe"),   # 硬错 → 重试
            _valid_data(),                  # 第二次合法
        ]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_json"
        assert r["assessment"] == "bullish"
        assert stub_caller.json_calls == 2
        assert r["assessment_stats"]["attempts"] == 2

    def test_illegal_verdict_twice_falls_to_freetext(self, stub_caller):
        stub_caller.json_results = [_valid_data(verdict="maybe")]
        stub_caller.text_content = _FREETEXT
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_freetext"
        assert r["assessment"] == "bearish"
        assert stub_caller.json_calls == 2   # 重试有界：最多 2 次 JSON 调用

    def test_illegal_confidence_is_hard_error(self, stub_caller):
        stub_caller.json_results = [_valid_data(confidence="very-high")]
        stub_caller.text_content = _FREETEXT
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_freetext"

    def test_retry_tokens_accumulated(self, stub_caller):
        stub_caller.json_results = [_valid_data(verdict="x"), _valid_data()]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["assessment_stats"]["tokens"]["total_tokens"] == 30  # 15×2


class TestValidationSoftWarnings:
    def test_fabricated_evidence_triggers_repair_round(self, stub_caller):
        """幻觉 evidence 属高价值软错：带违规清单修复一轮；修复轮没改好则保留首轮结果。"""
        stub_caller.json_results = [_valid_data(key_signals=[
            {"signal": "编造信号", "severity": 4, "type": "positive",
             "evidence": "原文中不存在的话"},
        ])]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_json"      # 修复轮不改变路径
        assert stub_caller.json_calls == 2           # 上限仍为 2 次调用
        assert "<repair>" in stub_caller.prompts[1]  # 违规清单回灌给模型
        warns = r["assessment_stats"]["validation_warnings"]
        assert any("evidence" in w for w in warns)   # 修复轮没改好 → 首轮警告仍然透出
        assert any("evidence" in w for w in r["assessment_stats"]["repair_warnings"])

    def test_kb_evidence_prefix_rejected(self, stub_caller):
        """KB 检索已摘除：'知识库:' 前缀不再豁免逐字核验，按未在原文处理（升触发修复轮）。"""
        stub_caller.json_results = [_valid_data(key_signals=[
            {"signal": "KB信号", "severity": 3, "type": "positive",
             "evidence": "知识库: 某背景事实"},
            {"signal": "订单充足", "severity": 3, "type": "positive",
             "evidence": "订单额超50亿美元"},
        ])]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert any("evidence" in w
                   for w in r["assessment_stats"]["validation_warnings"])

    def test_empty_evidence_exempt(self, stub_caller):
        data = _valid_data()
        data["key_signals"][0]["evidence"] = ""   # prompt 允许无依据填空
        stub_caller.json_results = [data]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["assessment_stats"]["validation_warnings"] == []

    def test_severity_out_of_range_warns(self, stub_caller):
        data = _valid_data()
        data["key_signals"][0]["severity"] = 9
        stub_caller.json_results = [data]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_json"
        assert any("severity" in w for w in r["assessment_stats"]["validation_warnings"])

    def test_valid_output_zero_warnings(self, stub_caller):
        stub_caller.json_results = [_valid_data()]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["assessment_stats"]["validation_warnings"] == []


# ======================================================================
# ③④ 降级诚实化：不伪造结构化数据（回归锁定）
# ======================================================================

class TestDegradedHonesty:
    def test_fallback_marks_degraded(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = _FREETEXT
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["structured"]["degraded"] is True

    def test_fallback_no_fake_impact(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = _FREETEXT
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert "impact" not in r["structured"]   # 不再复制 verdict 伪造四维

    def test_fallback_no_boilerplate_watch_next(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = _FREETEXT
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert not r["structured"].get("watch_next")

    def test_fallback_no_placeholder_signal(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = "【判断】中性\n【影响分析】正文无信号段"
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        sigs = r["structured"]["key_signals"]
        assert all(s["signal"] != "见分析正文" for s in sigs)

    def test_fallback_signal_no_fake_severity(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = _FREETEXT
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        for sig in r["structured"]["key_signals"]:
            assert sig.get("severity") is None   # 未解析出就不填假值

    def test_fallback_no_boilerplate_risk(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = "【判断】中性\n【影响分析】正文无风险段"
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert "信息不足，需进一步观察" not in r["structured"]["risks"]

    def test_json_path_not_degraded(self, stub_caller):
        stub_caller.json_results = [_valid_data()]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert not r["structured"].get("degraded")


# ======================================================================
# ③ 一致性：stats 新字段全路径存在（只增不改）
# ======================================================================

class TestStatsContract:
    def test_rule_path_has_new_fields(self):
        r = svc.analyze_news_text(_NEWS_TEXT, llm=None, retriever=None, kb_built=False)
        stats = r["assessment_stats"]
        assert stats["validation_warnings"] == []
        assert stats["input_truncated"] is False


# ======================================================================
# ④ 回归锁定：verdict_grade 强度分层（additive 字段，全软错不重试）
# ======================================================================

class TestVerdictGrade:
    def test_schema_declares_grade(self):
        from financial_rag import prompts
        sys_prompt = prompts.NEWS_ASSESSMENT_SYSTEM
        assert "verdict_grade" in sys_prompt
        assert "<verdict_grading>" in sys_prompt

    def test_illegal_grade_soft_ignored(self, stub_caller):
        stub_caller.json_results = [_valid_data(verdict_grade="huge")]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_json"      # 软错不重试
        assert stub_caller.json_calls == 1
        assert r["structured"]["verdict_grade"] is None
        assert any("verdict_grade 非法枚举" in w
                   for w in r["assessment_stats"]["validation_warnings"])

    def test_neutral_grade_nulled(self, stub_caller):
        stub_caller.json_results = [_valid_data(verdict="neutral", verdict_grade="major")]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["structured"]["verdict_grade"] is None
        assert any("应为 null" in w for w in r["assessment_stats"]["validation_warnings"])

    def test_major_without_severity_warns(self, stub_caller):
        data = _valid_data(verdict_grade="major")
        for s in data["key_signals"]:
            s["severity"] = 2
        stub_caller.json_results = [data]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_json"
        assert any("强度与证据脱节" in w
                   for w in r["assessment_stats"]["validation_warnings"])

    def test_valid_major_zero_grade_warnings(self, stub_caller):
        stub_caller.json_results = [_valid_data(verdict_grade="major")]
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["structured"]["verdict_grade"] == "major"
        assert not any("verdict_grade" in w
                       for w in r["assessment_stats"]["validation_warnings"])

    def test_no_rule_anchor_warning_after_wall_removal(self, stub_caller):
        """2026-12 拆墙：不再有「规则锚点不一致」告警（无 materiality_view 时诚实降级仅留日志）。"""
        stub_caller.json_results = [_valid_data(verdict_grade="major")]
        r = svc.analyze_news_text("某公司宣布例行合作。", llm=object(),
                                  retriever=None, kb_built=False)
        assert r["materiality"]["is_material"] is False
        assert r["judgment_trace"]["decision"]["source"] == "llm_missing_view"
        assert not any("规则锚点" in w
                       for w in r["assessment_stats"]["validation_warnings"])

    def test_parse_grade_labels(self):
        pg = svc._parse_verdict_grade
        assert pg("【判断】重大利好") == "major"
        assert pg("【判断】温和利空") == "moderate"
        assert pg("【判断】轻微利好") == "minor"
        assert pg("【判断】中性") == ""
        assert pg("无标签文本") == ""
        assert pg("先说轻微利好，后改重大利空") == "major"   # 取最后一次

    def test_freetext_grade_passthrough(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = "【判断】重大利好\n【置信度】高\n【影响分析】正文"
        r = svc.analyze_news_text(_NEWS_TEXT, llm=object(),
                                  retriever=None, kb_built=False)
        assert r["analysis_path"] == "llm_freetext"
        assert r["structured"]["verdict_grade"] == "major"

    def test_heuristic_grade_tiers(self):
        a, s = svc._heuristic_assessment("增长 突破 融资 超预期 获批 盈利", "新闻", {}, {})
        assert a == "bullish" and s["verdict_grade"] == "major"
        a, s = svc._heuristic_assessment("增长 突破", "新闻", {}, {})
        assert a == "bullish" and s["verdict_grade"] == "moderate"

    def test_heuristic_neutral_no_grade(self):
        a, s = svc._heuristic_assessment("例行公告", "新闻", {}, {})
        assert a == "neutral" and "verdict_grade" not in s


# ======================================================================
# 语义语境 + 影响面：拆墙后不再用词表扫原文
# ======================================================================

class TestSemanticContextAndScope:
    """语境未落地改由 news_meta 语义字段判定；impact_scope 进 materiality_view 契约。"""

    def test_rumor_news_meta_triggers_unconfirmed_warnings(self):
        data = _valid_data(confidence="high", verdict_grade="major",
                           news_meta={"freshness": "rumor", "claim_type": "rumor"})
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert any("未正式落地语境" in w for w in warns)

    def test_plain_speculative_words_no_longer_wordlist_unconfirmed(self):
        """原文含「传闻/拟议」等词但 news_meta 未标 rumor/expectation → 不触发语境警告。"""
        data = _valid_data(confidence="high", verdict_grade="major",
                           news_meta={"freshness": "new", "source_grade": "media",
                                      "claim_type": "fact"})
        _, warns = svc._validate_assessment(data, "传闻公司拟议合作。" + _NEWS_TEXT)
        assert not any("未正式落地语境" in w for w in warns)

    def test_materiality_view_impact_scope_normalized(self):
        data = _valid_data(materiality_view={
            "is_material": True, "confidence": "high", "impact_scope": "SECTOR",
            "basis": "政策覆盖全板块", "key_terms": [], "key_numbers": []})
        svc._validate_assessment(data, _NEWS_TEXT)
        assert data["materiality_view"]["impact_scope"] == "sector"

    def test_materiality_view_invalid_scope_falls_back_unknown(self):
        data = _valid_data(materiality_view={
            "is_material": False, "confidence": "low", "impact_scope": "galaxy",
            "basis": "", "key_terms": [], "key_numbers": []})
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert data["materiality_view"]["impact_scope"] == "unknown"
        assert any("impact_scope" in w for w in warns)


# ======================================================================
# ④ 回归锁定：schema 契约一致性（2026-12-29 健康度 review 修复）
# ======================================================================

class TestSchemaContractConsistency:
    """兜底节点自洽 / verification 窗口契约 3-10 / 结构校验补齐 / verdict_grade 缺失留痕。"""

    def test_fallback_next_node_reaudit_idempotent(self):
        """合法 null 输出→兜底节点；终态复核（脚手架审计同路径）不再产生假警告。"""
        data = _valid_data(next_node=None)
        _, warns1 = svc._validate_assessment(data, _NEWS_TEXT)
        assert data["next_node"]["dimension"] == "fallback"
        _, warns2 = svc._validate_assessment(data, _NEWS_TEXT)
        assert not [w for w in warns2 if w not in warns1]

    def test_verification_horizon_contract_3_10(self):
        data = _valid_data()
        data["verification"]["horizon_days"] = 12
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert data["verification"]["horizon_days"] == 10
        assert any("horizon_days 越界" in w and "3-10" in w for w in warns)

    def test_verdict_grade_missing_warns(self):
        data = _valid_data()
        data.pop("verdict_grade")   # schema 必填、方向非中性
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert any("verdict_grade 缺失" in w for w in warns)

    def test_impact_structure_warns(self):
        data = _valid_data(impact={
            "industry": {"direction": "UP", "summary": 123},
            "company": {"direction": "bullish", "summary": "订单增厚"},
        })
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert any("impact.industry.direction" in w for w in warns)
        assert any("impact.industry.summary" in w for w in warns)
        assert any("impact.tech" in w for w in warns)   # 四维须齐备

    def test_signal_type_enum_warns(self):
        data = _valid_data(key_signals=[
            {"signal": "营收增长", "severity": 4, "type": "POSITIVE", "evidence": "营收增长30%"},
            {"signal": "订单充足", "severity": 3, "type": "positive", "evidence": "订单额超50亿美元"},
        ])
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert any("key_signals[0] type" in w for w in warns)

    def test_risks_watch_next_must_be_list(self):
        data = _valid_data(risks="不是数组", watch_next="也不是数组")
        _, warns = svc._validate_assessment(data, _NEWS_TEXT)
        assert any("risks 非数组" in w for w in warns)
        assert any("watch_next 非数组" in w for w in warns)