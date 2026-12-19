"""
核心架构模块:
- base:           基础抽象 (BaseAgent, AgentContext, AgentResult)
- orchestrator:   Agent 调度编排 (SEQUENTIAL / PARALLEL / CONDITIONAL)
- agent_router:   查询意图分类 + Agent 链路由 (AgentRouter)
- factory:        工厂函数 (create_orchestrator, setup_environment)
- scorer:         全链路打分卡

注: HallucinationGuard 已迁移至 financial_rag.guard
"""
from .base import BaseAgent, AgentContext, AgentResult, AgentStatus, ExecutionMode
from .orchestrator import AgentOrchestrator, CoordinatorConfig, ExecutionResult
from .factory import create_orchestrator, setup_environment
from .agent_router import AgentRouter, RoutingDecision, QueryIntent, create_agent_router
from .scorer import PipelineScoreCard, StageScore, ScoreGrade, StageGroup, create_scorecard

# Backward-compat: reflector 已迁移至 financial_rag.guard
from financial_rag.guard.reflector import HallucinationGuard  # noqa: F401

__all__ = [
    # Base
    "BaseAgent", "AgentContext", "AgentResult", "AgentStatus", "ExecutionMode",
    # Orchestrator
    "AgentOrchestrator", "CoordinatorConfig", "ExecutionResult",
    # Factory
    "create_orchestrator", "setup_environment",
    # Agent Router
    "AgentRouter", "RoutingDecision", "QueryIntent", "create_agent_router",
    # Reflector
    "HallucinationGuard",
    # Scorer
    "PipelineScoreCard", "StageScore", "ScoreGrade", "StageGroup", "create_scorecard",
]
