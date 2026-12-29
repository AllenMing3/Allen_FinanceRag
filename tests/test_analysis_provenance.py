"""
分析结论可解释性 — 生成路径透出 + 出处声明

离线验证（无 LLM / 无网络）：
- analysis_path：llm_json / llm_freetext / llm_failed / rule 四条路径取值
- _attach_provenance：模型/路径/KB 参考/时间结构、来源去重、cfg 缺失与异常降级

运行: python -m pytest tests/test_analysis_provenance.py -v
"""
from types import SimpleNamespace

import pytest

from financial_rag.judge import analysis as svc

pytestmark = pytest.mark.unit


# ===================== LLMCaller 桩 =====================

class _StubCaller:
    """替代 LLMCaller：call_json / call 按预设返回或抛错"""

    json_result = None
    json_error = None
    text_content = ""
    text_error = None

    def __init__(self, llm):
        pass

    def call_json(self, user, **kwargs):
        if self.json_error:
            raise self.json_error
        if kwargs.get("return_meta"):
            meta = {"elapsed_ms": 0.0, "attempts": 1,
                    "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                    "finish_reason": "stop", "cache_hit": False, "model": "stub"}
            return self.json_result, meta
        return self.json_result

    def call(self, user, **kwargs):
        if self.text_error:
            raise self.text_error
        return SimpleNamespace(content=self.text_content, usage={},
                               finish_reason="stop", model="stub")


@pytest.fixture
def stub_caller(monkeypatch):
    # 重置类属性，避免跨用例状态残留
    _StubCaller.json_result = None
    _StubCaller.json_error = None
    _StubCaller.text_content = ""
    _StubCaller.text_error = None
    monkeypatch.setattr("financial_rag.llm.caller.LLMCaller", _StubCaller)
    return _StubCaller


_NEWS_TEXT = "英伟达发布新一代芯片，营收增长30%，订单额超50亿美元。"


# ===================== analysis_path：新闻路径 =====================

class TestNewsAnalysisPath:
    def test_no_llm_is_rule(self):
        result = svc.analyze_news_text(_NEWS_TEXT, llm=None, retriever=None, kb_built=False)
        assert result["analysis_path"] == "rule"

    def test_json_success_is_llm_json(self, stub_caller):
        stub_caller.json_result = {
            "verdict": "bullish", "confidence": "high",
            "verdict_reasoning": "营收增长30%支撑利好",
            "key_signals": [{"signal": "营收增长", "severity": 4, "type": "positive",
                             "evidence": "营收增长30%"}],
            "analysis": "分析正文",
        }
        result = svc.analyze_news_text(_NEWS_TEXT, llm=object(), retriever=None, kb_built=False)
        assert result["analysis_path"] == "llm_json"
        assert result["structured"]["verdict_reasoning"] == "营收增长30%支撑利好"

    def test_json_fail_freetext_ok_is_llm_freetext(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_content = "【判断】利空\n【置信度】高\n【关键信号】\n- 订单下滑\n【影响分析】\n因果链正文"
        result = svc.analyze_news_text(_NEWS_TEXT, llm=object(), retriever=None, kb_built=False)
        assert result["analysis_path"] == "llm_freetext"
        assert result["assessment"] == "bearish"

    def test_both_fail_is_llm_failed(self, stub_caller):
        stub_caller.json_error = ValueError("bad json")
        stub_caller.text_error = RuntimeError("api down")
        result = svc.analyze_news_text(_NEWS_TEXT, llm=object(), retriever=None, kb_built=False)
        assert result["analysis_path"] == "llm_failed"
        assert result["assessment"] == "unknown"


# ===================== _attach_provenance：出处声明 =====================

class TestAttachProvenance:
    @pytest.fixture
    def router(self, monkeypatch):
        from financial_rag.api import analysis_router
        cfg = SimpleNamespace(llm=SimpleNamespace(model="qwen-test", provider="dashscope"))
        monkeypatch.setattr(analysis_router, "_state", {"cfg": cfg})
        return analysis_router

    def test_full_structure(self, router):
        result = {
            "analysis_path": "llm_json",
            "kb_sources": [
                {"text": "a", "source": "年报.pdf"},
                {"text": "b", "source": "年报.pdf"},
                {"text": "c", "source": "行业报告.pdf"},
            ],
        }
        router._attach_provenance(result)
        prov = result["provenance"]
        assert prov["model"] == "qwen-test"
        assert prov["provider"] == "dashscope"
        assert prov["path"] == "llm_json"
        assert prov["kb_hits"] == 3
        assert prov["kb_documents"] == ["年报.pdf", "行业报告.pdf"]  # 去重保序
        assert prov["generated_at"]

    def test_no_kb_sources(self, router):
        result = {"analysis_path": "rule", "kb_sources": []}
        router._attach_provenance(result)
        assert result["provenance"]["kb_hits"] == 0
        assert result["provenance"]["kb_documents"] == []

    def test_cfg_missing_degrades(self, monkeypatch):
        from financial_rag.api import analysis_router
        monkeypatch.setattr(analysis_router, "_state", {})
        result = {"kb_sources": [{"text": "a", "source": "x.pdf"}]}
        analysis_router._attach_provenance(result)
        prov = result["provenance"]
        assert prov["model"] == ""
        assert prov["kb_hits"] == 1  # KB 信息仍透出

    def test_exception_degrades_to_empty(self, monkeypatch):
        from financial_rag.api import analysis_router

        class _BrokenCfg:
            @property
            def llm(self):
                raise RuntimeError("cfg broken")

        monkeypatch.setattr(analysis_router, "_state", {"cfg": _BrokenCfg()})
        result = {}
        analysis_router._attach_provenance(result)
        assert result["provenance"] == {}


# ===================== Guard passed 透出回归锁 =====================

class TestGuardPassedPassthrough:
    """check_hallucination 丢失 passed 会让高分也显示"未通过"，与及格线解释矛盾"""

    def test_passed_matches_service(self):
        from financial_rag.tools.analysis.scaffold_tools import check_hallucination
        from financial_rag.guard.service import ReliabilityService
        answer = "英伟达营收增长30%，订单额超50亿美元。"
        sources = [{"text": "据报道，英伟达营收增长30%，订单额超50亿美元。"}]
        out = check_hallucination(answer, sources, mode="analysis")
        ref = ReliabilityService().check(answer, sources, mode="analysis")
        assert "passed" in out
        assert out["passed"] == ref["passed"]


# ===================== Agent 链 / 直调路径同形回归锁 =====================

class TestAgentChainResultParity:
    """Agent 链（AnalysisAgent→ScaffoldAgent）与直调 analyze_news_text 的
    result 顶层键必须同形：此前新增返回字段（probabilities/index_volume/news_facts/
    reasoning_plan）漏进 agent 白名单 → 双路径响应静默不同形。"""

    def test_agent_chain_covers_direct_service_keys(self, monkeypatch):
        from financial_rag.api import analysis_router
        monkeypatch.setattr(analysis_router, "_state", {})
        text = "国家发改委宣布设立科创50专项再贷款额度3000亿元，支持半导体设备国产化。"
        chain = analysis_router._run_analysis_via_agent_chain(
            intent="news", raw_input=text,
            metadata={"query": "对科创50影响多大", "source_region": "domestic"},
            parsed_data=[{"text": text}],
        )
        assert chain is not None
        direct = svc.analyze_news_text(
            text, query="对科创50影响多大", llm=None, retriever=None,
            kb_built=False, source_region="domestic",
        )
        missing = set(direct) - set(chain)
        assert missing == set(), f"agent 链丢失直调路径顶层键: {sorted(missing)}"

    def test_error_findings_return_failure(self):
        """带 stage 的链错误 dict（kline/event）必须走错误快速返回，不得落进成功分支"""
        from financial_rag.core.base import AgentContext
        from financial_rag.agents.analysis_agent import AnalysisAgent
        agent = AnalysisAgent()
        ctx = AgentContext(raw_input="看看走势")
        res = agent._generate_report(
            "看看走势",
            {"error": "无法识别股票代码", "stage": "kline_analysis"},
            ctx,
        )
        assert res.success is False
        assert res.message == "无法识别股票代码"