"""
KB 状态 / 学习历史端点（只读）

Endpoints:
- GET  /api/kb/status
- GET  /api/kb/history
"""
import asyncio
import os
import logging

from fastapi import APIRouter

from financial_rag.api.app_state import (
    _state, _ensure_init, _KB_PATH,
    _load_learning_history, _load_stats,
)

logger = logging.getLogger(__name__)

router = APIRouter()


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
    # 只读状态：docs 存在即按可用上报（KB 管理/索引构建已下线）
    kb_built = _state.get("kb_built", False)
    if not kb_built and docs:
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


@router.get("/api/kb/history")
async def api_kb_history():
    """Return learning history from the dedicated log (newest first), plus stats summary."""
    await asyncio.to_thread(_ensure_init)
    history = _load_learning_history(limit=50)
    stats = _load_stats()
    return {"count": len(history), "history": history, "stats": stats}
