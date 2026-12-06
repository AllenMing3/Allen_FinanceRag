"""
Conversation / chat endpoints（从 analysis_router 拆出，URL 不变）

Endpoints:
- GET    /api/chat/sessions
- POST   /api/chat/sessions
- GET    /api/chat/sessions/{session_id}
- DELETE /api/chat/sessions/{session_id}
- POST   /api/chat/followup
"""
import asyncio
import logging

from fastapi import APIRouter, HTTPException

from financial_rag.api.app_state import _state, _ensure_init
from financial_rag.api.models import ChatFollowupRequest, CreateSessionRequest

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/api/chat/sessions")
async def api_chat_list_sessions():
    """List all conversation sessions"""
    await asyncio.to_thread(_ensure_init)
    cm = _state.get("conversation_manager")
    if not cm:
        raise HTTPException(500, "ConversationManager not initialized")
    return {"sessions": cm.list_sessions()}


@router.post("/api/chat/sessions")
async def api_chat_create_session(req: CreateSessionRequest):
    """Create a new conversation session"""
    await asyncio.to_thread(_ensure_init)
    cm = _state.get("conversation_manager")
    if not cm:
        raise HTTPException(500, "ConversationManager not initialized")
    session_id = cm.create_session(
        session_type=req.session_type,
        title=req.title or "新会话",
        initial_analysis=req.initial_analysis,
        context=req.context,
    )
    return {"session_id": session_id}


@router.get("/api/chat/sessions/{session_id}")
async def api_chat_get_session(session_id: str):
    """Get session details with message history"""
    await asyncio.to_thread(_ensure_init)
    cm = _state.get("conversation_manager")
    if not cm:
        raise HTTPException(500, "ConversationManager not initialized")
    session = cm.get_session(session_id)
    if not session:
        raise HTTPException(404, f"会话不存在: {session_id}")
    return session.to_dict()


@router.delete("/api/chat/sessions/{session_id}")
async def api_chat_delete_session(session_id: str):
    """Delete a conversation session"""
    await asyncio.to_thread(_ensure_init)
    cm = _state.get("conversation_manager")
    if not cm:
        raise HTTPException(500, "ConversationManager not initialized")
    if not cm.delete_session(session_id):
        raise HTTPException(404, f"会话不存在: {session_id}")
    return {"ok": True}


@router.post("/api/chat/followup")
async def api_chat_followup(req: ChatFollowupRequest):
    """Send a follow-up message and get LLM response"""
    await asyncio.to_thread(_ensure_init)
    if not _state.get("has_key"):
        raise HTTPException(400, "追问需要 DASHSCOPE_API_KEY")
    cm = _state.get("conversation_manager")
    if not cm:
        raise HTTPException(500, "ConversationManager not initialized")
    if not cm.get_session(req.session_id):
        raise HTTPException(404, f"会话不存在: {req.session_id}")

    logger.info(f"[API] /chat/followup: session={req.session_id}, message={req.message[:80]!r}")
    # 委托注册工具（开卷追问: KB 检索 + 档案组装 + LLM + L1-L4 Guard）
    registry = _state.get("registry")
    tool = registry.get("answer_followup") if registry else None
    if not tool:
        raise HTTPException(500, "answer_followup 工具未注册")
    result = await asyncio.to_thread(
        tool.callback, session_id=req.session_id, message=req.message)
    return result