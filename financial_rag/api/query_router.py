"""
Pipeline endpoint

Endpoints:
- POST /api/pipeline
"""
import logging

from fastapi import APIRouter, HTTPException

from financial_rag.core.scorer import ScoreGrade
from financial_rag.api.app_state import _state, _ensure_init, _ensure_retriever, _ensure_filler
from financial_rag.api.models import QueryRequest

logger = logging.getLogger(__name__)

router = APIRouter()


# ===================== Endpoints =====================


def _serialize_pipeline_hallucination(result):
    """把 pipeline 的防幻觉结果序列化为前端契约（skipped 也显式透出）。

    最终输出不再拼接评分卡，可信度改由此字段透出，前端只讲人话。
    """
    raw = getattr(result, "hallucination_check", None)
    if not raw:
        return None
    try:
        from financial_rag.guard.serializer import serialize_guard_result
        return serialize_guard_result(raw)
    except Exception:
        logger.warning("serialize pipeline hallucination failed", exc_info=True)
        return None


# 重端点用同步 def：FastAPI 自动将其扔进线程池，避免阻塞事件循环。
@router.post("/api/pipeline")
def api_pipeline(req: QueryRequest):
    _ensure_init()
    logger.info(f"[API] /pipeline: query={req.query!r}, template={req.template}, verbose={req.verbose}")
    if not _state["has_key"]:
        raise HTTPException(400, "Pipeline 需要 DASHSCOPE_API_KEY")

    from financial_rag.output.templates import (
        QUICK_QA_TEMPLATE, FINANCIAL_REPORT_TEMPLATE,
        NEWS_BRIEF_TEMPLATE, DEEP_ANALYSIS_TEMPLATE,
    )
    tmpl_map = {
        "quick": QUICK_QA_TEMPLATE, "fin": FINANCIAL_REPORT_TEMPLATE,
        "news": NEWS_BRIEF_TEMPLATE, "deep": DEEP_ANALYSIS_TEMPLATE,
    }
    template = tmpl_map.get(req.template, QUICK_QA_TEMPLATE)
    # scheduler/orchestrator 每请求新建：两者均持实例级可变状态
    # （orchestrator.pipeline/context、scheduler.config.verbose），共享单例并发下互相覆写。
    retriever = _ensure_retriever()
    from financial_rag.core.factory import create_orchestrator
    from financial_rag.core.pipeline import PipelineConfig, create_pipeline_scheduler
    scheduler = create_pipeline_scheduler(
        orchestrator=create_orchestrator(
            retriever=retriever, llm=_state.get("llm")),
        retriever=retriever,
        registry=_state.get("registry"),
        executor=_state.get("executor"),
        llm=_state.get("llm"),
        filler=_ensure_filler(),
        config=PipelineConfig(verbose=req.verbose),
    )

    result = scheduler.run(
        query=req.query, template=template,
        max_fetch_news=req.max_fetch,
        max_retrieve=req.max_retrieve,
    )

    scorecard = None
    if result.scorecard:
        sc = result.scorecard
        scorecard = {
            "overall_score": sc.overall_score(),
            "grade": ScoreGrade.from_score(sc.overall_score()).value,
            "total_elapsed_ms": sc.total_elapsed(),
            "stages": [
                {"name": s.display_name, "score": s.score, "details": str(s.details)}
                for s in sc.stages
            ],
        }

    return {
        "query": result.query,
        "final_output": result.final_output,
        "fetch_ms": round(result.fetch_elapsed_ms),
        "index_ms": round(result.index_elapsed_ms),
        "process_ms": round(result.process_elapsed_ms),
        "output_ms": round(result.output_elapsed_ms),
        "total_ms": round(result.total_elapsed_ms),
        "errors": result.errors,
        "hallucination": _serialize_pipeline_hallucination(result),
        "scorecard": scorecard,
    }
