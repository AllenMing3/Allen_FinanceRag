"""
Shared application state — lazy-init, persistence, shutdown handling

All router modules import _state, _state_lock, _ingest_progress, _ensure_init
from this module to share the same singleton state.
"""
import os
import logging
import threading

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Persistence layer — imported from services
# ---------------------------------------------------------------------------
from financial_rag.services.persistence import (
    KB_PATH as _KB_PATH,
    META_PATH as _META_PATH,
    NEWS_ARCHIVE_PATH as _NEWS_DB_PATH,
    INDEX_PATH as _INDEX_PATH,
    load_kb as _load_kb,
    save_kb as _save_kb,
    load_meta as _load_meta,
    save_meta as _save_meta,
    append_news_archive as _append_news_archive,
    append_learning_record as _append_learning_record,
    load_learning_history as _load_learning_history,
    load_stats as _load_stats,
    update_stats as _update_stats,
    get_version as _get_version,
    assign_doc_ids as _assign_doc_ids,
    dedup_docs as _dedup_docs,
)

# Lazy-init holder so import doesn't block
_state: dict = {}
_state_lock = threading.Lock()

# Background ingestion progress tracker
_ingest_progress: dict = {
    "running": False,
    "current": 0,
    "total": 0,
    "analyzed": 0,
    "errors": 0,
    "message": "",
}
_ingest_progress_lock = threading.Lock()  # atomic updates for progress counters


def _record_init_error(component: str, error: Exception, severity: str = "warning"):
    """Record an initialization error for frontend diagnostics."""
    entry = {
        "component": component,
        "error": str(error),
        "severity": severity,  # warning | error | critical
        "timestamp": __import__("time").time(),
    }
    _state.setdefault("init_errors", []).append(entry)
    log_fn = logger.error if severity == "critical" else logger.warning
    log_fn(f"[Init] {component}: {error}")


def _ensure_init():
    """Lazy-init heavy components on first request (thread-safe)"""
    if "ready" in _state:
        return
    with _state_lock:
        # Double-check after acquiring lock
        if "ready" in _state:
            return
        from financial_rag.config import config as _cfg
        from financial_rag.llm import get_llm
        from financial_rag.tools import create_financial_registry, ToolExecutor, create_tool_session

        _state["cfg"] = _cfg
        _state["has_key"] = bool(_cfg.llm.api_key)
        _state["llm"] = get_llm(api_key=_cfg.llm.api_key, model=_cfg.llm.model) if _state["has_key"] else None

        # 可观测性：PHOENIX_ENABLED=true 时配置 OTLP 导出器（幂等、失败不阻断）。
        # 放在最前面，确保后续 KB 索引的 embedding 调用也能被采集。
        # 与 factory.setup_environment() 的 CLI 路径对齐，让 `python -m financial_rag.web`
        # 直连入口也能推送 span（否则只有 `main.py web` 会初始化）。
        if _cfg.observability.enable:
            try:
                from financial_rag.observability import init_phoenix
                init_phoenix()
            except Exception as exc:  # pragma: no cover - 埋点初始化绝不阻断启动
                logger.warning(f"[observability] 初始化异常，已忽略: {exc}")

        # retriever / filler 懒加载：默认链路（新闻研判、K线、会话）不依赖混合检索，
        # 启动时不再创建 retriever 并恢复/重建索引；首次进入 KB 通路时经
        # _ensure_retriever() / _ensure_filler() 按需创建。
        _state["registry"] = create_financial_registry(llm=_state["llm"])
        _state["executor"] = ToolExecutor(_state["registry"])
        # orchestrator/scheduler 不再全局单例：两者持实例级可变状态（pipeline/context、
        # config.verbose），并发请求共享会互相覆写。由端点每请求经 factory 新建。
        _state["kb_docs"] = _load_kb()
        _state["kb_built"] = False

        # Assign stable doc_ids to all loaded docs (idempotent)
        _assign_doc_ids(_state["kb_docs"])
        if _state["kb_docs"]:
            logger.debug(f"[Init] {len(_state['kb_docs'])} KB docs loaded (index lazy)")
        else:
            logger.debug("[Init] KB empty — no docs to index")
        _state["kb_path"] = _KB_PATH
        _state["meta_store"] = _load_meta()

        # Conversation manager
        from financial_rag.services.conversation import ConversationManager
        _state["conversation_manager"] = ConversationManager()
        # 追问工具依赖全量注入（cm 晚于 registry 工厂创建，工厂期的注入缺 cm）
        from financial_rag.tools.analysis.conversation_tools import inject_conversation_deps
        inject_conversation_deps(
            llm=_state["llm"],
            conversation_manager=_state["conversation_manager"],
        )

        # KB 状态摘要日志
        kb_docs = _state["kb_docs"]
        kb_file_size = os.path.getsize(_KB_PATH) / 1024 if os.path.exists(_KB_PATH) else 0
        source_count = len(set(d.get("meta", {}).get("source", "unknown") for d in kb_docs))
        idx_status = "已加载" if _state.get("kb_built") else "懒加载"
        logger.info(f"[KB] {len(kb_docs)} 篇文档 ({kb_file_size:.1f} KB), "
                    f"索引 {idx_status}, "
                    f"{len(_state['meta_store'])} 条元数据")

        # Refresh stats on startup to reflect current KB state
        _update_stats(kb_docs=_state["kb_docs"])

        _state["ready"] = True


def _restore_kb_index_locked(retriever) -> None:
    """恢复持久化索引或全量重建（调用方需持有 _state_lock）。"""
    try:
        r = retriever
        r.clear()
        # Try loading saved index (avoids expensive re-embedding)
        if os.path.exists(_INDEX_PATH):
            try:
                r.load_index(_INDEX_PATH)
                # Validate: index doc count must match KB doc count
                if len(r.documents) == len(_state["kb_docs"]):
                    _state["kb_built"] = True
                    logger.debug(f"KB index loaded from disk ({len(r.documents)} docs)")
                else:
                    # Stale index — rebuild
                    r.clear()
                    raise ValueError("doc count mismatch, rebuilding")
            except Exception as e:
                logger.debug(f"Saved index not usable ({e}), rebuilding...")
                r.clear()

        if not _state["kb_built"]:
            r.index(_state["kb_docs"], precompute_embeddings=True)
            _state["kb_built"] = True
            # Persist index for next startup
            r.save_index(_INDEX_PATH)
            logger.debug(f"KB built & index saved ({len(_state['kb_docs'])} docs)")
    except Exception as e:
        _record_init_error("kb_build", e, "error")


def _ensure_retriever():
    """KB 混合检索懒加载：首次进入 KB 检索/管理/入库路径时创建并恢复索引。"""
    _ensure_init()
    if _state.get("retriever") is not None:
        return _state["retriever"]
    with _state_lock:
        if _state.get("retriever") is None:
            from financial_rag.core.factory import create_hybrid_retriever
            from financial_rag.tools import create_financial_registry, ToolExecutor

            r = create_hybrid_retriever()
            _state["retriever"] = r
            # 检索类工具需拿到 retriever：重建 registry（注入 analysis_tools 模块级 refs）
            # 并补注入追问工具依赖
            _state["registry"] = create_financial_registry(retriever=r, llm=_state.get("llm"))
            _state["executor"] = ToolExecutor(_state["registry"])
            from financial_rag.tools.analysis.conversation_tools import inject_conversation_deps
            inject_conversation_deps(
                llm=_state.get("llm"),
                conversation_manager=_state.get("conversation_manager"),
            )
            if _state.get("kb_docs"):
                _restore_kb_index_locked(r)
    return _state["retriever"]


def _ensure_filler():
    """SlotFiller 懒加载：仅 KB 问答 / pipeline / 槽位填充路径使用。"""
    _ensure_init()
    if _state.get("filler") is None and _state.get("llm"):
        with _state_lock:
            if _state.get("filler") is None and _state.get("llm"):
                from financial_rag.output.slot_filler import create_slot_filler
                _state["filler"] = create_slot_filler(llm=_state["llm"], verbose=False)
    return _state.get("filler")


def _persist_state():
    """Save KB + metadata + index to disk. Safe to call multiple times."""
    try:
        with _state_lock:
            if _state.get("kb_docs") is not None:
                _save_kb(_state["kb_docs"])
            if _state.get("meta_store") is not None:
                _save_meta(_state["meta_store"])
            # Persist index for fast next startup
            if _state.get("kb_built") and _state.get("retriever"):
                try:
                    _state["retriever"].save_index(_INDEX_PATH)
                except Exception as e:
                    logger.warning(f"[Shutdown] Index save failed: {e}")
        logger.debug("[Shutdown] State saved.")
    except Exception as e:
        logger.warning(f"[Shutdown] Save failed: {e}")
