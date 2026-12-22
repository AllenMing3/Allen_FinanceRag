"""
深度分析工具 — 封装 judge/analysis.py 供 Agent 链调用

解决 agent 链和 service 层深度断裂问题:
- analyze_news_deep: 封装 analyze_news_text，返回结构化多维分析
"""
import logging
from typing import Dict, Any, Optional

from financial_rag.tools.core import FunctionDef
from financial_rag.llm.hook import bind_llm, bound_llm

logger = logging.getLogger(__name__)

# 依赖注入引用（llm 走 llm.hook 全局绑定）
_analysis_refs = {"retriever": None, "kb_built": False}


def inject_analysis_deps(llm=None, retriever=None, kb_built: bool = False):
    """注入 Retriever 供深度分析工具使用；LLM 经 llm.hook 全局绑定（llm 参数保留兼容）"""
    if llm is not None:
        bind_llm(llm)
    _analysis_refs["retriever"] = retriever
    _analysis_refs["kb_built"] = kb_built


def analyze_news_deep(
    text: str = "",
    query: str = "",
    source_region: str = "",
) -> Dict[str, Any]:
    """对新闻文本进行深度结构化分析: 多维影响评估 + 关键信号 + 风险提示。

    Args:
        text: 新闻文本内容
        query: 用户查询（可选，用于聚焦分析方向）
        source_region: 新闻来源地域 domestic/international（透传幅度地域因子，缺省中性）
    """
    if not text:
        return {"error": "新闻文本为空", "structured": {}}

    from financial_rag.judge.analysis import analyze_news_text

    try:
        result = analyze_news_text(
            text,
            query=query,
            llm=bound_llm(),
            retriever=_analysis_refs.get("retriever"),
            kb_built=_analysis_refs.get("kb_built", False),
            source_region=source_region,
        )
        return result
    except Exception as e:
        logger.error(f"[analyze_news_deep] 失败: {e}")
        return {"error": str(e), "structured": {}, "analysis": f"分析失败: {e}"}


# 工具定义
ANALYSIS_TOOLS = [
    FunctionDef(
        name="analyze_news_deep",
        description="对新闻文本进行深度结构化分析，返回多维影响评估(行业/公司/技术/市场)、关键信号(含严重度)、风险提示、后续关注。",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "新闻文本内容"},
                "query": {"type": "string", "description": "用户查询(可选)", "default": ""},
                "source_region": {"type": "string", "description": "新闻来源地域 domestic/international(可选，影响幅度地域因子)", "default": ""},
            },
            "required": ["text"],
        },
        callback=analyze_news_deep,
        category="analysis",
        tags=["新闻", "深度分析", "结构化", "影响评估"],
    ),
]
