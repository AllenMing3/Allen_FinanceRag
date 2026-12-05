"""
检索节点测试 — ToolCallSession 行为锁 + 深度分析单发检索集成

离线确定性（无 API / 无网络 / 无 Phoenix）：
- 第一组: ToolCallSession 引擎行为锁（特征化）——轮次语义/预算/未知工具
- 第二组: 深度分析主路径集成（llm=None 降级回归 + 新闻单发检索同源契约）

stub LLM 只测接线行为，不评估生成质量（沿用 test_slot_filler StubLLM 先例）；
ScriptedRetriever 只 mock KB 数据源，不 mock 检索算法本身。

运行: python -m pytest tests/test_agentic_retrieval.py -v
"""
import json
from types import SimpleNamespace

import pytest

from financial_rag.services.analysis import analyze_news_text
from financial_rag.tools.core import (
    FunctionDef, FunctionRegistry, ToolCallSession,
)

# 业务主链行为锁 + 降级静默正确性 → 整文件 critical（判定标准①③，见 pytest.ini）
pytestmark = [pytest.mark.unit, pytest.mark.critical]


# ===================== 确定性 stub =====================

class FCStubLLM:
    """按轮次脚本化 tool_calls：每元素是 query 列表（发起检索）或 None（收工）。

    chat() 返回 canned 研判 JSON，供第三组端到端走 LLMCaller.call_json 主路径。
    """

    def __init__(self, rounds, tool_name="search_financial_data", arg_name="query",
                 assessment_json=None):
        self.rounds = rounds
        self.tool_name = tool_name
        self.arg_name = arg_name
        self.i = 0
        self.fc_calls = []
        self.chat_calls = []
        self.assessment_json = assessment_json or {
            "verdict": "neutral", "confidence": "low", "analysis": "stub 研判",
        }

    def chat_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.fc_calls.append(messages)
        spec = self.rounds[min(self.i, len(self.rounds) - 1)]
        self.i += 1
        if spec is None:
            return SimpleNamespace(content="证据收集完成。", tool_calls=[])
        tcs = [
            {"id": f"call_{self.i}_{j}", "type": "function",
             "function": {"name": self.tool_name,
                          "arguments": json.dumps({self.arg_name: q}, ensure_ascii=False)}}
            for j, q in enumerate(spec)
        ]
        return SimpleNamespace(content="", tool_calls=tcs)

    def chat(self, messages, system=None, **kwargs):
        self.chat_calls.append(messages)
        content = json.dumps(self.assessment_json, ensure_ascii=False)
        return SimpleNamespace(content=content, usage={"total_tokens": len(content)})


def _hit(text, score=0.9, source="kb_test"):
    """检索结果项（与 HybridRetriever 输出同构）"""
    return {"text": text, "meta": {"source": source}, "score": score}


class ScriptedRetriever:
    """脚本化 KB 数据源：query 子串匹配 → 预设结果（只 mock 数据源）。"""

    def __init__(self, by_query=None, default=None):
        self.by_query = by_query or {}
        self.default = default if default is not None else []
        self.queries = []
        self.last_gate_info = None

    def _results(self, query):
        for kw, res in self.by_query.items():
            if kw in query:
                return list(res)
        return list(self.default)

    def search(self, query, top_k=5, **kwargs):
        self.queries.append(query)
        return self._results(query)[:top_k]

    def search_with_scores(self, query, top_k=5, **kwargs):
        self.queries.append(query)
        return self._results(query)[:top_k], None


def _echo_registry():
    reg = FunctionRegistry(name="echo_test")
    reg.add(FunctionDef(
        name="echo", description="回显输入",
        parameters={"type": "object",
                    "properties": {"text": {"type": "string"}}, "required": []},
        callback=lambda text="": {"echo": text},
    ))
    return reg


# ===================== 第一组: ToolCallSession 引擎行为锁 =====================

class TestToolCallSessionBehaviorLock:
    """特征化锁定（此前零覆盖）：轮次语义 / 预算强制 / 未知工具不中断。"""

    def test_single_round_then_stop(self):
        stub = FCStubLLM([["hello"], None], tool_name="echo", arg_name="text")
        session = ToolCallSession(llm=stub, registry=_echo_registry(), max_rounds=5)
        stats = session.run("回显测试")
        assert stats.rounds == 1
        assert len(stats.calls) == 1
        assert stats.succeeded == 1
        assert stats.calls[0].result == {"echo": "hello"}
        # 收工轮也发了一次 LLM 请求（无 tool_call → break）
        assert len(stub.fc_calls) == 2

    def test_budget_enforced(self):
        stub = FCStubLLM([["a"], ["b"], ["c"]], tool_name="echo", arg_name="text")
        session = ToolCallSession(llm=stub, registry=_echo_registry(), max_rounds=2)
        stats = session.run("预算测试")
        assert stats.rounds == 2
        assert len(stats.calls) == 2
        assert len(stub.fc_calls) == 2

    def test_unknown_tool_does_not_break_session(self):
        stub = FCStubLLM([["x"], None], tool_name="no_such_tool")
        session = ToolCallSession(llm=stub, registry=_echo_registry(), max_rounds=3)
        stats = session.run("未知工具")
        assert stats.calls[0].success is False
        assert "未知能力" in stats.calls[0].error
        assert stats.rounds == 1  # 失败调用也计入轮次，会话正常收工


# ===================== 第二组: 深度分析主路径集成 =====================

class TestDeepAnalysisIntegration:

    def test_analyze_news_llm_none_regression(self, ai_news_text):
        """降级不破坏主链：llm=None 输出结构完整，检索走单发。"""
        r = ScriptedRetriever(default=[_hit("Blackwell 背景证据", score=0.9)])
        result = analyze_news_text(ai_news_text, llm=None, retriever=r, kb_built=True)
        assert set(result) >= {
            "assessment", "analysis", "structured",
            "kb_sources", "kb_grounding", "kb_search_info",
        }
        assert result["kb_sources"][0]["text"] == "Blackwell 背景证据"
        assert "agentic_trace" not in result["kb_search_info"]

    def test_analyze_news_single_shot_end_to_end(self, ai_news_text):
        """新闻通路轻量契约：单发检索（不走自主循环）+ grounding 与 sources 同源。"""
        r = ScriptedRetriever(default=[_hit("Blackwell GPU 训练性能较 H100 提升 4 倍。")])
        stub = FCStubLLM([["Blackwell"], None])
        result = analyze_news_text(ai_news_text, llm=stub, retriever=r, kb_built=True)
        info = result["kb_search_info"]
        assert "agentic_trace" not in info   # 新闻通路不再跑多轮循证循环
        assert stub.fc_calls == []           # 零 function-calling 往返
        assert len(r.queries) == 1           # 单发检索
        # 唯一真相源契约：喂 LLM 的 grounding 与 Guard 所见 sources 同源
        assert [g["text"] for g in result["kb_grounding"]] == \
               [s["text"] for s in result["kb_sources"]]
        # stub 研判 JSON 走通 LLMCaller.call_json 主路径
        assert result["structured"].get("verdict") == "neutral"