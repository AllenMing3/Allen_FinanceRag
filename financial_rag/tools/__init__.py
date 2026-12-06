"""
Tools 包 — 能力注册中心 + 业务工具模块

核心基础设施来自 core.py（原 tools.py），子模块提供可注册的业务能力。
LLM 通过 Function Calling 可直接调起这些能力。

子包（按功能分组，本文件为对外门面，导出名单不变）:
- core:        FunctionDef, FunctionRegistry, ToolExecutor, ToolCallSession 等基础设施
- data/:       数据获取 — news_tools(RSS 新闻) / kline_tools(Tushare K线) / market_tools(指数行情)
- analysis/:   分析研判 — analysis_tools / event_impact_tools / report_tools /
               scoring_tools / conversation_tools / verdict_tools
- extraction/: 信息抽取 — extraction_tools(指标/实体/元数据) / document_parse_tools(PDF/图片)
- kb/:         知识库 — kb_tools(读写持久化) / chunk_tools(文档切分)
"""

# 核心基础设施 — 全部从 core.py 中转导出
from financial_rag.tools.core import (
    # 数据类
    FunctionDef,
    ToolCallRequest,
    ToolCallResult,
    ToolCallStats,
    # 注册中心 + 执行器
    FunctionRegistry,
    ToolExecutor,
    # 会话管理
    ToolCallSession,
    # 工厂函数
    create_financial_registry,
    create_tool_session,
    # 内置能力函数
    calculate_growth_rate,
    calculate_financial_ratio,
    compare_metrics,
    summarize_financials,
    # 常量
    CATEGORIES,
)

# 抽取工具模块
from financial_rag.tools.extraction.extraction_tools import (
    extract_financial_metrics,
    extract_entities,
    extract_document_metadata,
    detect_document_type,
    generate_search_queries,
    EXTRACTION_TOOLS,
    inject_extraction_llm,
)

# 业务工具模块
from financial_rag.tools.data.news_tools import (
    fetch_news_report,
    NEWS_REPORT_TOOL,
)
from financial_rag.tools.data.kline_tools import (
    fetch_etf_kline_report,
    KLINE_REPORT_TOOL,
)
from financial_rag.tools.analysis.event_impact_tools import (
    fetch_date_events,
    fetch_kline_context,
    assess_event_impact,
    inject_event_llm,
    EVENT_IMPACT_TOOLS,
)
from financial_rag.tools.analysis.scoring_tools import (
    evaluate_pipeline_quality,
    check_hallucination,
    generate_score_report,
    score_extraction_quality,
    SCORING_TOOLS,
)
from financial_rag.tools.data.kline_tools import (
    analyze_kline,
    generate_kline_analysis,
    inject_kline_llm,
    KLINE_ANALYSIS_TOOLS,
    STOCK_MAP,
    KLINE_ANALYSIS_SYSTEM,
    KLINE_ANALYSIS_PROMPT,
)
from financial_rag.tools.analysis.report_tools import (
    synthesize_report,
    render_analysis_markdown,
    build_fallback_report,
    inject_report_llm,
    REPORT_TOOLS,
)
from financial_rag.tools.analysis.analysis_tools import (
    analyze_news_deep,
    analyze_topic_deep,
    inject_analysis_deps,
    ANALYSIS_TOOLS,
)
from financial_rag.tools.kb.kb_tools import (
    kb_load,
    kb_save,
    kb_add,
    kb_remove,
    kb_stats,
    KB_TOOLS,
)
from financial_rag.tools.kb.chunk_tools import (
    chunk_document,
    chunk_documents_batch,
    CHUNK_TOOLS,
    STRATEGY_CONFIGS,
)
__all__ = [
    # core
    "FunctionDef",
    "ToolCallRequest",
    "ToolCallResult",
    "ToolCallStats",
    "FunctionRegistry",
    "ToolExecutor",
    "ToolCallSession",
    "create_financial_registry",
    "create_tool_session",
    "calculate_growth_rate",
    "calculate_financial_ratio",
    "compare_metrics",
    "summarize_financials",
    "CATEGORIES",
    # extraction_tools
    "extract_financial_metrics",
    "extract_entities",
    "extract_document_metadata",
    "detect_document_type",
    "generate_search_queries",
    "EXTRACTION_TOOLS",
    "inject_extraction_llm",
    # news_tools
    "fetch_news_report",
    "NEWS_REPORT_TOOL",
    # kline_tools
    "fetch_etf_kline_report",
    "KLINE_REPORT_TOOL",
    "analyze_kline",
    "generate_kline_analysis",
    "inject_kline_llm",
    "KLINE_ANALYSIS_TOOLS",
    "STOCK_MAP",
    "KLINE_ANALYSIS_SYSTEM",
    "KLINE_ANALYSIS_PROMPT",
    # report_tools
    "synthesize_report",
    "render_analysis_markdown",
    "build_fallback_report",
    "inject_report_llm",
    "REPORT_TOOLS",
    # scoring_tools
    "evaluate_pipeline_quality",
    "check_hallucination",
    "generate_score_report",
    "score_extraction_quality",
    "SCORING_TOOLS",
    # analysis_tools
    "analyze_news_deep",
    "analyze_topic_deep",
    "inject_analysis_deps",
    "ANALYSIS_TOOLS",
    # kb_tools
    "kb_load",
    "kb_save",
    "kb_add",
    "kb_remove",
    "kb_stats",
    "KB_TOOLS",
    # chunk_tools
    "chunk_document",
    "chunk_documents_batch",
    "CHUNK_TOOLS",
    "STRATEGY_CONFIGS",
]
