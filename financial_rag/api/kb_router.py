"""
KB management endpoints

Endpoints:
- GET  /api/kb/status
- POST /api/kb-query
- POST /api/build
- POST /api/kb/clear
- DELETE /api/kb/source/{source_name}
- GET  /api/kb/search
- DELETE /api/kb/keyword/{keyword}
- GET  /api/kb/history

Also contains _save_analysis_to_kb helper used by analysis_router.
"""
import asyncio
import os
import time
import logging

from fastapi import APIRouter, HTTPException

from financial_rag.core.scorer import ScoreGrade
from financial_rag.services.persistence import make_doc_id
from financial_rag.api.app_state import (
    _state, _state_lock, _ensure_init, _ensure_retriever, _ensure_filler,
    _KB_PATH, _INDEX_PATH,
    _load_kb, _save_kb, _load_learning_history, _append_learning_record,
    _load_stats, _update_stats,
    _assign_doc_ids, _dedup_docs,
)
from financial_rag.api.models import (
    QueryRequest, BuildRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter()


# ===================== Internal helper =====================


def _save_analysis_to_kb(topic: str, assessment: str, analysis: str, analysis_type: str, confidence: str = ""):
    """Save analysis conclusion to KB and record in learning history.

    Also updates KB statistics (analysis counter, verdict breakdown).
    """
    from datetime import datetime
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    # Build a concise KB doc from analysis result
    text = (
        f"[{analysis_type}结论] {topic}\n"
        f"研判: {assessment}\n\n"
        f"{analysis}"
    )
    doc = {
        "text": text[:2000],  # cap to avoid bloating KB
        "meta": {
            "source": f"analysis:{analysis_type}:{topic[:20]}",
            "title": topic,
            "doc_type": "analysis",
            "date_added": now[:10],
            "timestamp": now,
            "type": "analysis_result",
            "assessment": assessment,
            "confidence": confidence,
        },
    }
    # 身份证出生即齐全（此前 title/doc_type/doc_id/date_added 全空，检索过滤/溯源无法消费）
    doc["meta"]["doc_id"] = make_doc_id(doc)
    with _state_lock:
        # Deduplicate: remove previous analysis for same topic+type (prefix match)
        prefix = f"analysis:{analysis_type}:{topic[:20]}"
        _state["kb_docs"] = [
            d for d in _state["kb_docs"]
            if not d.get("meta", {}).get("source", "").startswith(prefix)
        ]
        _state["kb_docs"].append(doc)
        _save_kb(_state["kb_docs"])
        # Incremental index: add single doc instead of full rebuild
        if _state.get("kb_built"):
            try:
                _state["retriever"].add([doc], use_chunker=True)
            except Exception:
                # Fallback: full rebuild if incremental fails
                try:
                    _state["retriever"].clear()
                    _state["retriever"].index(_state["kb_docs"], precompute_embeddings=True)
                    _state["retriever"].save_index(_INDEX_PATH)
                except Exception:
                    pass
    # Record in learning history (append-only log)
    record = _append_learning_record(
        topic=topic, assessment=assessment,
        analysis_type=analysis_type, confidence=confidence, kb_saved=True,
    )
    # Update stats
    _update_stats(kb_docs=_state["kb_docs"], analysis_record=record)
    logger.info(f"[KB] 分析结论已存入知识库: {analysis_type}:{topic!r} ({assessment})")


# ===================== Endpoints =====================


@router.get("/api/kb/status")
async def api_kb_status():
    """KB status: path, doc count, built state"""
    await asyncio.to_thread(_ensure_init)
    docs = _state.get("kb_docs", [])
    # Source breakdown
    sources = {}
    for d in docs:
        src = d.get("meta", {}).get("source", "unknown")
        sources[src] = sources.get(src, 0) + 1
    # Count analyzed docs
    analyzed = sum(1 for d in docs if d.get("meta", {}).get("analyzed"))
    meta_count = len(_state.get("meta_store", []))
    # retriever 懒加载：未建实例不算失败，docs 存在且无 kb_build 错误即按可用上报
    kb_built = _state.get("kb_built", False)
    if not kb_built and docs and not any(
        e.get("component") == "kb_build" for e in _state.get("init_errors", [])
    ):
        kb_built = True
    return {
        "kb_path": _KB_PATH,
        "doc_count": len(docs),
        "analyzed_count": analyzed,
        "meta_count": meta_count,
        "kb_built": kb_built,
        "sources": sources,
        "file_exists": os.path.exists(_KB_PATH),
        "file_size_kb": round(os.path.getsize(_KB_PATH) / 1024, 1) if os.path.exists(_KB_PATH) else 0,
    }


# 重端点用同步 def：FastAPI 自动将其扔进线程池，避免阻塞事件循环。
@router.post("/api/kb-query")
def api_kb_query(req: QueryRequest):
    """Query against the built KB with full source citation"""
    _ensure_init()
    r = _ensure_retriever()
    logger.info(f"[API] /kb-query: query={req.query!r}, top_k={req.top_k}")
    from financial_rag.core.scorer import PipelineScoreCard, ScoreGrade
    from financial_rag.guard.service import ReliabilityService
    from financial_rag.guard.serializer import serialize_guard_result

    if not _state.get("kb_built"):
        # Auto-build if docs exist but not indexed
        docs = _state.get("kb_docs", [])
        if not docs:
            raise HTTPException(400, "知识库为空，请先导入数据")
        try:
            r.clear()
            r.index(docs, precompute_embeddings=True)
            _state["kb_built"] = True
        except Exception as e:
            raise HTTPException(500, f"自动构建索引失败: {e}")

    card = PipelineScoreCard(query=req.query)
    results, ret_card = r.search_with_scores(req.query, top_k=req.top_k)
    card.stages.extend(ret_card.stages)

    # Build retrieval list with source info and score breakdown
    retrieval = []
    for item in results[:req.top_k]:
        retrieval.append({
            "retriever": item.get("retriever", "?"),
            "score": round(item.get("score", 0), 4),
            "text": item.get("text", ""),
            "source": item.get("meta", {}).get("source", ""),
            "bm25_rank": item.get("bm25_rank"),
            "bm25_score": round(item.get("bm25_score", 0) or 0, 4),
            "vector_rank": item.get("vector_rank"),
            "vector_score": round(item.get("vector_score", 0) or 0, 4),
        })

    # Slot fill answer
    answer = ""
    fill_stats = None
    filler = _ensure_filler() if _state["has_key"] else None
    if filler:
        from financial_rag.output.templates import QUICK_QA_TEMPLATE
        context_docs = [it.get("text", "") for it in results[:req.top_k]]
        t0 = time.time()
        fill_stats_obj = filler.fill(QUICK_QA_TEMPLATE, query=req.query, context_docs=context_docs)
        answer = filler.render(QUICK_QA_TEMPLATE, fill_stats_obj)
        fill_elapsed = (time.time() - t0) * 1000
        fill_stats = {
            "filled_slots": fill_stats_obj.filled_slots,
            "total_slots": fill_stats_obj.total_slots,
            "total_tokens": fill_stats_obj.total_tokens,
            "avg_ttft_ms": round(fill_stats_obj.avg_ttft_ms),
            "parallel_gain": round(fill_stats_obj.parallel_gain * 100),
            "elapsed_ms": round(fill_elapsed),
        }
        # Record LLM fill quality in scorecard
        card.record_llm(
            score=fill_stats_obj.filled_slots / max(fill_stats_obj.total_slots, 1),
            token_count=fill_stats_obj.total_tokens,
            elapsed_ms=fill_elapsed,
        )

    # Hallucination guard: L1-L4 rule layers (确定性规则层，无 LLM 调用)
    # 统一走 ReliabilityService：空 answer/空检索 → 显式 skipped（未校验），不静默消失
    hallucination = None
    try:
        guard_sources = [{"text": it["text"]} for it in retrieval]
        guard_result = ReliabilityService().check(answer, guard_sources)
        if not guard_result.get("skipped"):
            card.record_hallucination(
                overall_score=guard_result["overall_score"],
                layer_scores={k: v.get("score", 0) for k, v in guard_result.get("checks", {}).items()
                              if k != "overall" and isinstance(v, dict)},
                risk=guard_result["risk"],
            )
        hallucination = serialize_guard_result(guard_result)
    except Exception as e:
        logger.warning(f"HallucinationGuard check failed: {e}")

    # Scorecard
    sc = {
        "overall_score": card.overall_score(),
        "grade": ScoreGrade.from_score(card.overall_score()).value,
        "stages": [{
            "name": s.display_name,
            "score": s.score,
            "stage": s.stage,
            "grade": s.grade.value,
            "diagnosis": s.diagnosis,
            "warnings": s.warnings,
            "suggestions": s.suggestions,
            "details": s.details,
            "elapsed_ms": round(s.elapsed_ms, 1),
        } for s in card.stages],
    }

    # Inject relevant news metadata as context
    news_context = []
    meta_store = _state.get("meta_store", [])
    if meta_store:
        query_lower = req.query.lower()
        for m in meta_store:
            kw = m.get("keyword", "").lower()
            if kw and any(p in query_lower for p in kw.split("、") if len(p) >= 2):
                news_context.append({
                    "title": m.get("title", ""),
                    "keyword": m.get("keyword", ""),
                    "publish_time": m.get("publish_time", ""),
                    "source": m.get("source", ""),
                })
        news_context = news_context[:10]

    return {
        "query": req.query,
        "answer": answer,
        "retrieval": retrieval,
        "news_context": news_context,
        "fill_stats": fill_stats,
        "hallucination": hallucination,
        "scorecard": sc,
    }


@router.post("/api/build")
def api_build_kb(req: BuildRequest):
    """Build index from accumulated KB documents (incremental by default)"""
    _ensure_init()
    documents = req.documents or _state.get("kb_docs", [])
    if not documents:
        raise HTTPException(400, "没有文档可索引，请先摄取数据")

    # Ensure all docs have doc_ids
    _assign_doc_ids(documents)

    logger.info(f"[API] /build: {len(documents)} documents (incremental)")
    r = _ensure_retriever()

    t0 = time.time()
    # 增量重建：只对变化部分调 API，embedding 走缓存
    stats = r.rebuild_incremental(documents, use_chunker=False)
    elapsed = (time.time() - t0) * 1000
    logger.info(
        f"[API] /build: incremental done in {elapsed:.0f}ms "
        f"(added={stats.get('added', 0)}, removed={stats.get('removed', 0)})"
    )

    with _state_lock:
        _state["kb_built"] = True

    # Save index to disk for fast next startup
    r.save_index(_INDEX_PATH)

    bm25_terms = len(r._bm25._corpus_tokens) if r._bm25 and r._bm25._corpus_tokens else 0
    embedding_dim = len(r.doc_embeddings[0]) if r.doc_embeddings else 0

    result = {
        "doc_count": len(documents),
        "bm25_terms": bm25_terms,
        "embedding_dim": embedding_dim,
        "elapsed_ms": round(elapsed),
        "incremental": stats,
        "kb_path": _KB_PATH,
    }

    # 测试查询：可选跳过（节省 token）
    if not req.skip_test_queries:
        test_queries = []
        for q in ["商汤科技 营收增长", "英伟达 GPU 算力"]:
            results, _ = r.search_with_scores(q, top_k=3)
            test_queries.append({
                "query": q,
                "results": [
                    {"score": round(it.get("score", 0), 4), "text": it.get("text", "")[:60]}
                    for it in results[:3]
                ],
            })
        result["test_queries"] = test_queries

    return result


@router.post("/api/kb/clear")
async def api_kb_clear():
    """Clear the KB: remove all docs from memory and disk"""
    await asyncio.to_thread(_ensure_init)
    from financial_rag.api.app_state import _ingest_progress
    with _state_lock:
        _state["kb_docs"] = []
        _state["kb_built"] = False
        r = _state.get("retriever")
        if r is not None:
            r.clear()
        _save_kb([])
        # Remove stale index file
        import os as _os
        if _os.path.exists(_INDEX_PATH):
            _os.remove(_INDEX_PATH)
    # Reset background ingestion progress
    _ingest_progress.update({"running": False, "current": 0, "total": 0, "analyzed": 0, "errors": 0, "message": ""})
    _update_stats(kb_docs=[])
    return {"ok": True, "kb_path": _KB_PATH}


@router.delete("/api/kb/source/{source_name}")
async def api_kb_remove_source(source_name: str):
    """Remove all KB docs matching a given source name"""
    await asyncio.to_thread(_ensure_init)
    with _state_lock:
        # Collect doc_ids to remove (不依赖位置索引，避免 chunker 切分后位置对不上)
        remove_doc_ids = []
        keep_docs = []
        for d in _state["kb_docs"]:
            if d.get("meta", {}).get("source", "unknown") == source_name:
                doc_id = d.get("meta", {}).get("doc_id")
                if doc_id:
                    remove_doc_ids.append(doc_id)
            else:
                keep_docs.append(d)
        removed = len(_state["kb_docs"]) - len(keep_docs)
        if removed > 0:
            _state["kb_docs"] = keep_docs
            _save_kb(_state["kb_docs"])
            # 按 doc_id 删除（自动处理多 chunk 情况）
            if _state.get("kb_built") and _state["kb_docs"]:
                try:
                    _state["retriever"].remove_by_doc_ids(remove_doc_ids)
                    _state["retriever"].save_index(_INDEX_PATH)
                    logger.info(f"[KB] 索引已更新 (删除 {source_name} 后, {len(_state['kb_docs'])} 篇)")
                except Exception as e:
                    _state["kb_built"] = False
                    logger.warning(f"[KB] 索引更新失败: {e}")
            elif not _state["kb_docs"]:
                r = _state.get("retriever")
                if r is not None:
                    r.clear()
                _state["kb_built"] = False
                import os as _os
                if _os.path.exists(_INDEX_PATH):
                    _os.remove(_INDEX_PATH)
    logger.info(f"[API] KB 删除来源: {source_name!r}, 移除 {removed} 篇, 剩余 {len(_state['kb_docs'])} 篇")
    if removed > 0:
        _update_stats(kb_docs=_state["kb_docs"])
    return {"removed": removed, "remaining": len(_state["kb_docs"])}


@router.get("/api/kb/search")
async def api_kb_search(keyword: str = "", limit: int = 50):
    """Search KB docs by keyword — preview before deletion"""
    await asyncio.to_thread(_ensure_init)
    docs = _state.get("kb_docs", [])
    logger.info(f"[API] /api/kb/search: keyword={keyword!r}, total_docs={len(docs)}")
    if not keyword:
        return {"count": len(docs), "matched": 0, "matches": [], "keyword": ""}
    kw = keyword.lower()
    matches = []
    for i, d in enumerate(docs):
        text = d.get("text", "").lower()
        source = d.get("meta", {}).get("source", "unknown")
        if kw in text or kw in source.lower():
            matches.append({
                "index": i,
                "source": source,
                "preview": d.get("text", "")[:120],
            })
            if len(matches) >= limit:
                break
    logger.info(f"[API] /api/kb/search: matched={len(matches)}")
    return {"count": len(docs), "matched": len(matches), "keyword": keyword, "matches": matches}


@router.delete("/api/kb/keyword/{keyword}")
async def api_kb_remove_keyword(keyword: str):
    """Remove all KB docs whose text contains the keyword"""
    await asyncio.to_thread(_ensure_init)
    kw = keyword.lower()
    with _state_lock:
        # Collect doc_ids to remove (不依赖位置索引，避免 chunker 切分后位置对不上)
        remove_doc_ids = []
        keep_docs = []
        for d in _state["kb_docs"]:
            if kw in d.get("text", "").lower() or kw in d.get("meta", {}).get("source", "").lower():
                doc_id = d.get("meta", {}).get("doc_id")
                if doc_id:
                    remove_doc_ids.append(doc_id)
            else:
                keep_docs.append(d)
        removed = len(_state["kb_docs"]) - len(keep_docs)
        if removed > 0:
            _state["kb_docs"] = keep_docs
            _save_kb(_state["kb_docs"])
            # 按 doc_id 删除（自动处理多 chunk 情况）
            if _state.get("kb_built") and _state["kb_docs"]:
                try:
                    _state["retriever"].remove_by_doc_ids(remove_doc_ids)
                    _state["retriever"].save_index(_INDEX_PATH)
                    logger.info(f"[KB] 索引已更新 (删除关键词 {keyword!r} 后, {len(_state['kb_docs'])} 篇)")
                except Exception as e:
                    _state["kb_built"] = False
                    logger.warning(f"[KB] 索引更新失败: {e}")
            elif not _state["kb_docs"]:
                r = _state.get("retriever")
                if r is not None:
                    r.clear()
                _state["kb_built"] = False
                import os as _os
                if _os.path.exists(_INDEX_PATH):
                    _os.remove(_INDEX_PATH)
    logger.info(f"[API] KB 删除关键词: {keyword!r}, 移除 {removed} 篇, 剩余 {len(_state['kb_docs'])} 篇")
    if removed > 0:
        _update_stats(kb_docs=_state["kb_docs"])
    return {"removed": removed, "remaining": len(_state["kb_docs"])}


@router.get("/api/kb/history")
async def api_kb_history():
    """Return learning history from the dedicated log (newest first), plus stats summary."""
    await asyncio.to_thread(_ensure_init)
    history = _load_learning_history(limit=50)
    stats = _load_stats()
    return {"count": len(history), "history": history, "stats": stats}
