"""
评分工具 — 供 ScoringAgent / AnalysisAgent 调用的评分与防幻觉能力

工具:
- evaluate_pipeline_quality: 对 Pipeline 各阶段结果进行全链路打分
- check_hallucination: 对最终输出进行防幻觉校验
- generate_score_report: 生成可读的评分报告
- score_extraction_quality: 抽取质量评分（指标命中率 + 实体覆盖 + 查询质量）
"""
import logging
from typing import Dict, Any, List, Optional

from financial_rag.tools.core import FunctionDef

logger = logging.getLogger(__name__)


# ===================== 工具实现 =====================


def evaluate_pipeline_quality(
    fetched_data: List = None,
    retrieved_items: List = None,
    agent_results: List = None,
    fill_stats: Dict = None,
    fetch_elapsed_ms: float = 0,
    index_elapsed_ms: float = 0,
    process_elapsed_ms: float = 0,
    output_elapsed_ms: float = 0,
) -> Dict:
    """对 Pipeline 各阶段进行全链路打分。

    各阶段评分规则:
    - fetch: 是否成功获取数据
    - index: 检索结果质量
    - process: Agent 分析成功率
    - output: 槽位填充率

    Args:
        fetched_data: Phase 1 获取的原始数据列表
        retrieved_items: Phase 2 检索返回的结果列表
        agent_results: Phase 3 各 Agent 执行结果列表 [{"success": bool, "agent_name": str}, ...]
        fill_stats: Phase 4 槽位填充统计 {"filled_slots": int, "total_slots": int, "template_name": str}
        fetch_elapsed_ms: Phase 1 耗时(ms)
        index_elapsed_ms: Phase 2 耗时(ms)
        process_elapsed_ms: Phase 3 耗时(ms)
        output_elapsed_ms: Phase 4 耗时(ms)
    """
    from financial_rag.core.scorer import PipelineScoreCard

    card = PipelineScoreCard(query="pipeline_evaluation")
    stages = []

    # Phase 1: 数据获取
    if fetched_data is not None:
        score = 0.9 if len(fetched_data) > 0 else 0.3
        card.record("fetch", "数据获取", score, elapsed_ms=fetch_elapsed_ms,
                     details={"item_count": len(fetched_data)})
        stages.append({"stage": "fetch", "score": score, "elapsed_ms": fetch_elapsed_ms})

    # Phase 2: 检索
    if retrieved_items is not None:
        score = 0.85 if len(retrieved_items) > 0 else 0.3
        card.record("index", "RAG检索", score, elapsed_ms=index_elapsed_ms,
                     details={"hit_count": len(retrieved_items)})
        stages.append({"stage": "index", "score": score, "elapsed_ms": index_elapsed_ms})

    # Phase 3: 加工
    if agent_results is not None:
        ok_count = sum(1 for r in agent_results if r.get("success", False))
        total = len(agent_results)
        score = 0.8 if total > 0 and ok_count > 0 else 0.0
        card.record("process", "Multi-Agent加工", score, elapsed_ms=process_elapsed_ms,
                     details={"agents_ok": f"{ok_count}/{total}"})
        stages.append({"stage": "process", "score": score, "elapsed_ms": process_elapsed_ms})

    # Phase 4: 输出
    if fill_stats is not None:
        filled = fill_stats.get("filled_slots", 0)
        total = max(fill_stats.get("total_slots", 1), 1)
        score = filled / total
        card.record("output", "槽位输出", score, elapsed_ms=output_elapsed_ms,
                     details={"template": fill_stats.get("template_name", "unknown")})
        stages.append({"stage": "output", "score": score, "elapsed_ms": output_elapsed_ms})

    # Compute grade from overall score
    from financial_rag.core.scorer import ScoreGrade
    overall = card.overall_score()
    grade = ScoreGrade.from_score(overall).value

    return {
        "stages": stages,
        "summary": card.summary(),
        "grade": grade,
        "total_stages": len(stages),
    }


def check_hallucination(output_text: str, source_items: List = None, mode: str = "rag") -> Dict:
    """对最终输出进行防幻觉校验。

    检查维度:
    - 数值引用是否有来源支撑
    - 关键声明是否与源数据一致
    - 是否存在无源数据的具体数字

    Args:
        output_text: 最终生成的文本
        source_items: 源数据列表 [{"text": "...", ...}, ...]
        mode: Guard 模式 — "rag" 期望 [N] 引用 + # Markdown；"analysis" 期望 【关键信号】等括号段落
    """
    from financial_rag.guard.service import ReliabilityService

    result = ReliabilityService().check(output_text, source_items, mode=mode)

    return {
        "overall_score": result.get("overall_score", 1.0),
        "risk": result.get("risk", "low"),
        # passed 必须透出：丢失会让序列化默认 False，高分也显示"未通过"（与及格线解释矛盾）
        "passed": result.get("passed", False),
        "checks": result.get("checks", {}),
        "report": result.get("report", ""),
        "unverified": result.get("unverified", []),
        "skipped": result.get("skipped", False),
        "skip_reason": result.get("skip_reason", ""),
    }


def generate_score_report(
    pipeline_scores: Dict = None,
    hallucination_check: Dict = None,
    query: str = "",
) -> Dict:
    """生成可读的全链路评分报告。

    Args:
        pipeline_scores: evaluate_pipeline_quality 的返回结果
        hallucination_check: check_hallucination 的返回结果
        query: 原始查询
    """
    lines = []
    lines.append("## 全链路评分报告")
    if query:
        lines.append(f"查询: {query}")
    lines.append("")

    # Pipeline 各阶段评分
    if pipeline_scores:
        stages = pipeline_scores.get("stages", [])
        lines.append("### 各阶段评分")
        for s in stages:
            bar = "█" * int(s["score"] * 10) + "░" * (10 - int(s["score"] * 10))
            lines.append(f"- {s['stage']}: {bar} {s['score']:.0%} ({s['elapsed_ms']:.0f}ms)")
        lines.append("")

    # 防幻觉校验 — 直接使用 guard 生成的格式报告
    if hallucination_check:
        if hallucination_check.get("skipped"):
            # 显式未校验：不印 0% 可信度（未校验 ≠ 校验过且很差）
            from financial_rag.guard.service import SKIP_REASON_LABELS
            reason = hallucination_check.get("skip_reason", "")
            label = SKIP_REASON_LABELS.get(reason, reason or "未知原因")
            lines.append(f"\n### 防幻觉校验\n⚪ 未校验（{label}）")
        else:
            guard_report = hallucination_check.get("report", "")
            if guard_report:
                lines.append(guard_report)
            else:
                # fallback: 旧格式
                lines.append("\n### 防幻觉校验")
                risk = hallucination_check.get("risk", "unknown")
                risk_emoji = {"low": "🟢", "medium": "🟡", "high": "🔴"}.get(risk, "❓")
                lines.append(f"风险等级: {risk_emoji} {risk}")
                score = hallucination_check.get("overall_score", 1.0)
                lines.append(f"可信度: {score:.0%}")

    report_text = "\n".join(lines)
    return {"report": report_text, "pipeline_scores": pipeline_scores, "hallucination_check": hallucination_check}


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

EVALUATE_PIPELINE_TOOL = FunctionDef(
    name="evaluate_pipeline_quality",
    description="对 Pipeline 各阶段（获取/检索/加工/输出）进行全链路打分，返回各阶段评分和汇总。",
    parameters={
        "type": "object",
        "properties": {
            "fetched_data": {"type": "array", "description": "Phase 1 获取的原始数据列表"},
            "retrieved_items": {"type": "array", "description": "Phase 2 检索结果列表"},
            "agent_results": {"type": "array", "description": "Phase 3 Agent 结果列表"},
            "fill_stats": {"type": "object", "description": "Phase 4 槽位填充统计"},
            "fetch_elapsed_ms": {"type": "number", "description": "Phase 1 耗时(ms)", "default": 0},
            "index_elapsed_ms": {"type": "number", "description": "Phase 2 耗时(ms)", "default": 0},
            "process_elapsed_ms": {"type": "number", "description": "Phase 3 耗时(ms)", "default": 0},
            "output_elapsed_ms": {"type": "number", "description": "Phase 4 耗时(ms)", "default": 0},
        },
        "required": [],
    },
    callback=evaluate_pipeline_quality,
    category="analysis",
    tags=["评分", "Pipeline", "质量"],
)

CHECK_HALLUCINATION_TOOL = FunctionDef(
    name="check_hallucination",
    description="对最终输出进行防幻觉校验，检查数值引用是否有来源支撑。支持 rag/analysis 双模式。",
    parameters={
        "type": "object",
        "properties": {
            "output_text": {"type": "string", "description": "最终生成的文本"},
            "source_items": {"type": "array", "description": "源数据列表"},
            "mode": {"type": "string", "description": "Guard 模式: rag 或 analysis", "default": "rag"},
        },
        "required": ["output_text"],
    },
    callback=check_hallucination,
    category="analysis",
    tags=["评分", "防幻觉", "校验"],
)

GENERATE_SCORE_REPORT_TOOL = FunctionDef(
    name="generate_score_report",
    description="生成可读的全链路评分报告，汇总各阶段评分和防幻觉校验结果。",
    parameters={
        "type": "object",
        "properties": {
            "pipeline_scores": {"type": "object", "description": "evaluate_pipeline_quality 的返回"},
            "hallucination_check": {"type": "object", "description": "check_hallucination 的返回"},
            "query": {"type": "string", "description": "原始查询", "default": ""},
        },
        "required": [],
    },
    callback=generate_score_report,
    category="analysis",
    tags=["评分", "报告", "汇总"],
)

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

SCORING_TOOLS = [EVALUATE_PIPELINE_TOOL, CHECK_HALLUCINATION_TOOL, GENERATE_SCORE_REPORT_TOOL,
                 SCORE_EXTRACTION_QUALITY_TOOL]
