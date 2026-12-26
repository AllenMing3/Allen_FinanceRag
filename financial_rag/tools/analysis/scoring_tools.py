"""
评分工具（遗留） — 抽取质量评分，仅 report/general 提取链使用

工具:
- score_extraction_quality: 抽取质量评分（指标命中率 + 实体覆盖 + 查询质量）

说明（2026-12 重构）:
- evaluate_pipeline_quality / generate_score_report 已退役（流程分不反映 AI 判断质量）
- check_hallucination 归入 guard 概念，迁至 scaffold_tools.py
- 脚手架审计（audit_analysis_scaffold）在 scaffold_tools.py，供 ScaffoldAgent 调用
"""
import logging
from typing import Dict, Any, List

from financial_rag.tools.core import FunctionDef

logger = logging.getLogger(__name__)


# ===================== 抽取质量评分（从 AnalysisAgent 迁入） =====================

# AI 行业指标体系 (用于质量评分)
AI_METRICS = [
    "revenue", "net_income", "gross_margin", "rd_expense", "arr",
    "gpu_count", "training_cluster_size", "inference_cost_per_token",
    "model_params", "context_window", "api_calls", "customer_count",
]


def score_extraction_quality(metrics: Dict = None, entities: Dict = None, queries: List = None) -> Dict:
    """抽取质量评分：指标命中率 + 实体覆盖度 + 查询生成质量。

    Args:
        metrics: extract_financial_metrics 的返回
        entities: extract_entities 的返回
        queries: generate_search_queries 的返回

    Returns:
        {"extraction": float, "query_rewrite": float} — 0~1 分
    """
    return {
        "extraction": _evaluate_extraction(metrics or {}, entities or {}),
        "query_rewrite": _evaluate_queries(queries or []),
    }


def _evaluate_extraction(metrics: Dict, entities: Dict) -> float:
    metric_hit = sum(1 for m in AI_METRICS if m in metrics)
    metric_rate = metric_hit / max(len(AI_METRICS), 1)
    entity_categories = ["companies", "persons", "ai_models", "chips_hardware",
                         "tech_terms", "financial_figures", "event"]
    entity_hit = sum(
        1 for cat in entity_categories
        if entities.get(cat) and str(entities.get(cat)) not in ("[]", "{}")
    )
    entity_rate = min(entity_hit / 4.0, 1.0)
    return 0.6 * metric_rate + 0.4 * entity_rate


def _evaluate_queries(queries: List[str]) -> float:
    if not queries:
        return 0.0
    count_score = min(1.0, len(queries) / 3)
    lengths = [len(q) for q in queries]
    diversity = 1.0 if len(set(lengths)) > 1 else 0.6
    return 0.4 * count_score + 0.6 * diversity


# ===================== FunctionDef 定义 =====================

SCORE_EXTRACTION_QUALITY_TOOL = FunctionDef(
    name="score_extraction_quality",
    description="对信息抽取结果进行质量评分：AI 行业指标命中率 + 实体类别覆盖度 + 查询生成质量，返回 extraction / query_rewrite 两项 0~1 分。",
    parameters={
        "type": "object",
        "properties": {
            "metrics": {"type": "object", "description": "extract_financial_metrics 的返回"},
            "entities": {"type": "object", "description": "extract_entities 的返回"},
            "queries": {"type": "array", "description": "generate_search_queries 的返回"},
        },
        "required": [],
    },
    callback=score_extraction_quality,
    category="analysis",
    tags=["评分", "抽取", "质量"],
)

SCORING_TOOLS = [SCORE_EXTRACTION_QUALITY_TOOL]
