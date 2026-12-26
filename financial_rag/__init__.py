"""
FinRAG — 重大新闻 → 科创50 影响研判

产品主线（按做事的步骤组织的六个包，每个包的 __init__.py 有导览）:
  ① pick_news/  筛选新闻    — hot_news（热门四条：抓取→过滤→分类→选槽）+ rss_fetcher（RSS/门户源）
  ② judge/      判别涨跌幅  — analysis*（研判编排/契约/LLM评估/规则兜底）+ judgment/（重大性/幅度/融合/操作节奏）
                              + intercept（未达门槛拦截观察）
  ③ chart/      出图（供数） — market（指数日线/成交额/交易日历/状态）+ market_sync（同花顺指数日线同步）
  ④ evidence/   依据        — analysis_context（历史佐证/基率/在途前情/市场环境）+ context_builder（grounding 组装）
                              + persistence（KB 存储）
  ⑤ review/     复盘回流    — verdict（建档/到期/裁决/统计/历史回流）
  shared/       共享支撑    — lexicon（词表）· calibration（数值口径）· conversation（追问会话）· data_layer（只读巡检）

技术底座:
  api/ 路由 · agents/ 3 个 Agent · tools/ 工具 · core/ 调度编排 · guard/ L1-L4 护栏 · llm/ DeepSeek
  prompts/ prompt 唯一来源 · retrievers/ 词典 · datasources/ 外部源 · observability/ 追踪 · static/ 前端

架构分层 (core/):
  1. core/base.py        — 基础抽象 (BaseAgent, AgentContext, AgentResult)
  2. core/orchestrator.py — Agent 调度编排 (SEQUENTIAL / PARALLEL / CONDITIONAL)
  3. core/agent_router.py — 意图路由 (AgentRouter)
  4. core/factory.py     — 工厂函数 (create_orchestrator, setup_environment)
  5. guard/reflector.py  — ReAct 反思 + 防幻觉
  6. core/scorer.py      — 全链路打分卡

三个专业化 Agent:
  - IngestionAgent   AI 行业文档摄取 + 元数据提取 (via tool calling)
  - AnalysisAgent    统一分析 (指标抽取 + K线 + 事件 + 报告)
  - ScaffoldAgent    强化脚手架（确定性审计 + 防幻觉校验）

Function Calling 工具系统（tools/ 按功能分子包）:
  - tools/extraction/ — 抽取工具 (LLM-first + regex fallback) + PDF 解析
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
    IngestionAgent, AnalysisAgent, ScaffoldAgent,
)
from financial_rag.tools import (
    FunctionRegistry, FunctionDef, ToolExecutor, ToolCallSession,
    ToolCallStats, ToolCallResult, ToolCallRequest,
    CATEGORIES, create_financial_registry, create_tool_session,
)
from financial_rag.pick_news.rss_fetcher import (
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
    "IngestionAgent", "AnalysisAgent", "ScaffoldAgent",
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
