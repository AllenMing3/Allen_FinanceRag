"""
Financial RAG — AI/科技行业智能分析 RAG 系统

架构分层:
  1. core/base.py        — 基础抽象 (BaseAgent, AgentContext, AgentResult)
  2. core/orchestrator.py — Agent 调度编排 (SEQUENTIAL / PARALLEL / CONDITIONAL)
  3. core/agent_router.py — 意图路由 (AgentRouter)
  4. core/factory.py     — 工厂函数 (create_orchestrator, setup_environment)
  5. guard/reflector.py  — ReAct 反思 + 防幻觉
  6. core/scorer.py      — 全链路打分卡

三个专业化 Agent:
  - IngestionAgent   AI 行业文档摄取 + 元数据提取 (via tool calling)
  - AnalysisAgent    统一分析 (指标抽取 + K线 + 事件 + 报告)
  - ScoringAgent     全链路评分 + 防幻觉

Function Calling 工具系统（tools/ 按功能分子包）:
  - tools/extraction/ — 抽取工具 (LLM-first + regex fallback) + PDF/图片解析
  - tools/data/ — K线获取
  - tools/analysis/ — 深度分析 / 事件影响 / 报告 / 评分 / 追问 / 研判台账

与业务完全脱钩 — 所有核心架构通过抽象接口定义，可替换任意领域
"""
from financial_rag.config import config, AppConfig
from financial_rag.core import (
    AgentOrchestrator, ExecutionMode,
    HallucinationGuard,
    PipelineScoreCard, StageScore, ScoreGrade, create_scorecard,
)
from financial_rag.agents import (
    IngestionAgent, AnalysisAgent, ScoringAgent,
)
from financial_rag.retrievers import HybridRetriever, jieba_tokenizer
from financial_rag.tools import (
    FunctionRegistry, FunctionDef, ToolExecutor, ToolCallSession,
    ToolCallStats, ToolCallResult, ToolCallRequest,
    CATEGORIES, create_financial_registry, create_tool_session,
)
from financial_rag.datasources.rss_fetcher import (
    search_news, fetch_all_news,
    fetch_ths_news, fetch_sina_finance, fetch_eastmoney_search,
)
from financial_rag.datasources.tushare_client import (
    fetch_stock_kline, fetch_etf_kline, compute_kline_stats,
    compute_technical_indicators, search_stock, search_etf,
    fetch_financial_indicators,
)

__version__ = "2.0.0"
__all__ = [
    # 配置
    "config", "AppConfig",
    # Core - Orchestration
    "AgentOrchestrator", "ExecutionMode",
    # Core - Guard
    "HallucinationGuard",
    # Core - Scorer
    "PipelineScoreCard", "StageScore", "ScoreGrade", "create_scorecard",
    # Agents
    "IngestionAgent", "AnalysisAgent", "ScoringAgent",
    # Retrievers
    "HybridRetriever", "jieba_tokenizer",
    # Function Registry & Tool Calling
    "FunctionRegistry", "FunctionDef", "ToolExecutor", "ToolCallSession",
    "ToolCallStats", "ToolCallResult", "ToolCallRequest",
    "CATEGORIES", "create_financial_registry", "create_tool_session",
    # News Fetcher (domestic APIs)
    "search_news", "fetch_all_news",
    "fetch_ths_news", "fetch_sina_finance", "fetch_eastmoney_search",
    # Tushare Client
    "fetch_stock_kline", "fetch_etf_kline", "compute_kline_stats",
    "compute_technical_indicators", "search_stock", "search_etf",
    "fetch_financial_indicators",
]
