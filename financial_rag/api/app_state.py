"""
Shared application state — lazy-init, persistence, shutdown handling

All router modules import _state, _state_lock, _ensure_init
from this module to share the same singleton state.
"""
import os
import logging
import threading

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Persistence layer — imported from evidence/
# ---------------------------------------------------------------------------
from financial_rag.evidence.persistence import (
    KB_PATH as _KB_PATH,
    load_kb as _load_kb,
    save_kb as _save_kb,
    load_meta as _load_meta,
    save_meta as _save_meta,
    load_learning_history as _load_learning_history,
    load_stats as _load_stats,
    update_stats as _update_stats,
    assign_doc_ids as _assign_doc_ids,
)

# Lazy-init holder so import doesn't block
_state: dict = {}
_state_lock = threading.Lock()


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
        from financial_rag.tools import create_financial_registry, ToolExecutor

        _state["cfg"] = _cfg
        _state["has_key"] = bool(_cfg.llm.api_key)
        _state["llm"] = get_llm(
            api_key=_cfg.llm.api_key, model=_cfg.llm.model, base_url=_cfg.llm.base_url
        ) if _state["has_key"] else None

        # 可观测性：PHOENIX_ENABLED=true 时配置 OTLP 导出器（幂等、失败不阻断）。
        # 与 factory.setup_environment() 的 CLI 路径对齐，让 `python -m financial_rag.web`
        # 直连入口也能推送 span（否则只有 `main.py web` 会初始化）。
        if _cfg.observability.enable:
            try:
                from financial_rag.observability import init_phoenix
                init_phoenix()
            except Exception as exc:  # pragma: no cover - 埋点初始化绝不阻断启动
                logger.warning(f"[observability] 初始化异常，已忽略: {exc}")

        # 检索/槽位通路已下线（2026-12）：不再创建 retriever/filler；
        # 现役链路（新闻研判、研判复盘、时间线、数据层）不依赖混合检索。
        _state["registry"] = create_financial_registry(llm=_state["llm"])
        _state["executor"] = ToolExecutor(_state["registry"])
        # orchestrator 不再全局单例：pipeline/context 是实例级可变状态，
        # 并发请求共享会互相覆写。由端点每请求经 factory 新建。
        _state["kb_docs"] = _load_kb()
        _state["kb_built"] = False

        # Assign stable doc_ids to all loaded docs (idempotent)
        _assign_doc_ids(_state["kb_docs"])
        if _state["kb_docs"]:
            logger.debug(f"[Init] {len(_state['kb_docs'])} KB docs loaded")
        else:
            logger.debug("[Init] KB empty — no docs loaded")
        _state["kb_path"] = _KB_PATH
        _state["meta_store"] = _load_meta()

        # Conversation manager
        from financial_rag.shared.conversation import ConversationManager
        _state["conversation_manager"] = ConversationManager()
        # 追问工具依赖全量注入（cm 晚于 registry 工厂创建，工厂期的注入缺 cm）
        from financial_rag.tools.analysis.conversation_tools import inject_conversation_deps
        inject_conversation_deps(
            llm=_state["llm"],
            conversation_manager=_state["conversation_manager"],
        )

        # KB 状态摘要日志（只读存量）
        kb_docs = _state["kb_docs"]
        kb_file_size = os.path.getsize(_KB_PATH) / 1024 if os.path.exists(_KB_PATH) else 0
        logger.info(f"[KB] {len(kb_docs)} 篇文档 ({kb_file_size:.1f} KB), "
                    f"{len(_state['meta_store'])} 条元数据")

        # Refresh stats on startup to reflect current KB state
        _update_stats(kb_docs=_state["kb_docs"])

        _state["ready"] = True


def _persist_state():
    """Save KB + metadata to disk. Safe to call multiple times."""
    try:
        with _state_lock:
            if _state.get("kb_docs") is not None:
                _save_kb(_state["kb_docs"])
            if _state.get("meta_store") is not None:
                _save_meta(_state["meta_store"])
        logger.debug("[Shutdown] State saved.")
    except Exception as e:
        logger.warning(f"[Shutdown] Save failed: {e}")
