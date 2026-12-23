"""防幻觉 guard 链路保护 — 2026-12 回归锁。

ScoringAgent 是分析链末端、前端唯一消费的是 check_hallucination（guard）：
- guard 异常/结果缺失 → 不影响主分析返回（不触发 agent chain fallback 重跑）
- 但必须降级为显式 skipped(guard_error)，禁止静默消失
- 旧流程分（evaluate_pipeline_quality）失败不连累 guard，反之亦然
"""
import pytest

from financial_rag.core.base import AgentContext, AgentResult
from financial_rag.guard.service import (
    SKIP_GUARD_ERROR,
    SKIP_REASON_LABELS,
    ReliabilityService,
    skipped_guard_result,
)
from financial_rag.guard.serializer import serialize_guard_result

pytestmark = pytest.mark.unit

SOURCE_TEXT = "商汤科技2024年实现营业收入50.3亿元，同比增长36.4%。"
ANSWER = "商汤科技2024年营收50.3亿元，同比增长36.4%[1]。"


def _boom(msg):
    def _raise(*args, **kwargs):
        raise RuntimeError(msg)
    return _raise


class TestGuardErrorContract:
    def test_skip_reason_registered(self):
        assert SKIP_REASON_LABELS[SKIP_GUARD_ERROR] == "防幻觉校验不可用"

    def test_skipped_guard_result_shape(self):
        out = skipped_guard_result(SKIP_GUARD_ERROR)
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR
        assert out["passed"] is False and out["risk"] == "unknown"
        assert out["checks"] == {} and out["unverified"] == []


class TestSerializerProtection:
    """serialize_guard_result 永不抛异常：异常/非 dict → 显式 skipped(guard_error)。"""

    def test_non_dict_returns_explicit_skipped(self):
        out = serialize_guard_result(None)
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR
        assert out["layers"] == {}
        assert out["passed"] is False

    def test_bad_overall_score_degrades_not_raises(self):
        out = serialize_guard_result({"overall_score": "not-a-number", "checks": {}})
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR

    def test_skipped_input_preserved(self):
        out = serialize_guard_result({"skipped": True, "skip_reason": SKIP_GUARD_ERROR})
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR


class TestScoringAgentGuardIsolation:
    """ScoringAgent：guard 故障不拖垮 agent，旧流程分故障不吞掉 guard。"""

    @staticmethod
    def _agent(monkeypatch, *, guard_raises=False, eval_raises=False):
        from financial_rag.agents.scoring_agent import ScoringAgent
        agent = ScoringAgent()

        def fake_call_tool(tool_name, **kwargs):
            if tool_name == "evaluate_pipeline_quality":
                if eval_raises:
                    raise RuntimeError("eval boom")
                return {"grade": "B", "stages": [], "total_stages": 0, "summary": {}}
            if tool_name == "check_hallucination":
                if guard_raises:
                    raise RuntimeError("guard boom")
                return {
                    "overall_score": 0.9, "risk": "low", "passed": True,
                    "checks": {}, "report": "ok", "unverified": [],
                    "skipped": False, "skip_reason": "",
                }
            if tool_name == "generate_score_report":
                return {"report": "report"}
            raise AssertionError(f"unexpected tool {tool_name}")

        agent.call_tool = fake_call_tool
        return agent

    @staticmethod
    def _ctx():
        return AgentContext(
            raw_input="深度分析",
            final_answer="完整分析文本",
            metadata={
                "scoring_source_items": [{"text": SOURCE_TEXT}],
                "scoring_mode": "analysis",
                "scoring_text": "完整分析文本",
            },
        )

    def test_guard_failure_degrades_to_explicit_skipped(self, monkeypatch):
        agent = self._agent(monkeypatch, guard_raises=True)
        res = agent.process(self._ctx())
        assert res.success is True
        assert res.data["pipeline_scores"]["grade"] == "B"
        hc = res.data["hallucination_check"]
        assert hc["skipped"] is True
        assert hc["skip_reason"] == SKIP_GUARD_ERROR

    def test_eval_failure_does_not_drop_guard(self, monkeypatch):
        agent = self._agent(monkeypatch, eval_raises=True)
        res = agent.process(self._ctx())
        hc = res.data["hallucination_check"]
        assert hc["skipped"] is False
        assert hc["risk"] == "low"
        assert res.data["pipeline_scores"] is None


class TestRouterGuardExtraction:
    """api 层：guard 提取/回退检查异常都不连累主分析，且恒有显式 skipped。"""

    def test_missing_scoring_result_gives_explicit_skipped(self):
        from financial_rag.api.analysis_router import _extract_hallucination
        out = _extract_hallucination(None)
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR

    def test_empty_hallucination_check_gives_explicit_skipped(self):
        from financial_rag.api.analysis_router import _extract_hallucination
        out = _extract_hallucination(AgentResult(success=True, data={"hallucination_check": {}}))
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR

    def test_serialize_exception_does_not_escape(self, monkeypatch):
        from financial_rag.api import analysis_router
        real = analysis_router.serialize_guard_result
        calls = {"n": 0}

        def flaky(gr):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("serialize boom")
            return real(gr)

        monkeypatch.setattr(analysis_router, "serialize_guard_result", flaky)
        out = analysis_router._extract_hallucination(
            AgentResult(success=True, data={"hallucination_check": {"passed": True}}))
        assert out["skipped"] is True
        assert out["skip_reason"] == SKIP_GUARD_ERROR

    def test_normal_hallucination_passthrough(self):
        from financial_rag.api.analysis_router import _extract_hallucination
        hc = ReliabilityService().check(ANSWER, [{"text": SOURCE_TEXT}], mode="analysis")
        out = _extract_hallucination(AgentResult(success=True, data={"hallucination_check": hc}))
        assert out["skipped"] is False
        assert "L1_source_grounding" in out["layers"]

    def test_fallback_check_exception_injects_explicit_skipped(self, monkeypatch):
        from financial_rag.api import analysis_router
        monkeypatch.setattr(ReliabilityService, "check", _boom("guard boom"))
        result = {"analysis": "商汤科技2024年营收50.3亿元。"}
        analysis_router._run_hallucination_check(result, extra_sources=[{"text": SOURCE_TEXT}])
        assert result["hallucination"]["skipped"] is True
        assert result["hallucination"]["skip_reason"] == SKIP_GUARD_ERROR
