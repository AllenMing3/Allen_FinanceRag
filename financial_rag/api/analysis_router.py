"""
Analysis + news + metadata + kline endpoints

Endpoints:
- GET  /api/config
- POST /api/analyze/news
- POST /api/analyze/topic
- POST /api/metadata/clear
- GET  /api/metadata/status
- POST /api/news
- POST /api/kline
"""
import asyncio
import os
import time
import logging

from fastapi import APIRouter, HTTPException

from financial_rag.api.app_state import (
    _state, _state_lock, _ensure_init,
    _META_PATH,
    _save_meta, _append_news_archive,
)
from financial_rag.api.models import (
    AnalyzeNewsRequest, AnalyzeTopicRequest, NewsRequest, KlineRequest,
)
from financial_rag.api.kb_router import _save_analysis_to_kb
from financial_rag.core.base import AgentContext
from financial_rag.guard.service import ReliabilityService
from financial_rag.guard.serializer import serialize_guard_result

logger = logging.getLogger(__name__)

router = APIRouter()

# Simple TTL cache for /api/config (rarely changes)
_config_cache: dict = {}
_config_cache_time: float = 0.0
_CONFIG_TTL = 60.0  # seconds


# ===================== Internal helpers =====================


def _build_full_analysis_text(result: dict) -> str:
    """Reconstruct a comprehensive analysis text from structured output.

    委托 analysis_context.build_full_analysis_text（唯一真相源，与 Agent 链
    ScoringAgent 上下文共用），确保 Guard 检查的文本和用户看到的一致。
    """
    from financial_rag.services.analysis_context import build_full_analysis_text
    return build_full_analysis_text(result)


def _run_hallucination_check(result: dict, extra_sources: list = None):
    """Run reliability check (L1-L4 rule layers) on analysis result and inject 'hallucination' key.

    Uses kb_sources + extra_sources (news text / topic text) as grounding material.
    Builds comprehensive text from structured output so Guard checks match what user sees.
    统一走 ReliabilityService：空文本/空来源不再静默 return，恒注入显式 skipped 标记。
    """
    analysis_text = result.get("analysis", "")
    # Build full text from structured output (mirrors what user sees on screen)
    full_text = _build_full_analysis_text(result) if analysis_text else ""

    guard_sources = []
    if extra_sources:
        guard_sources.extend(extra_sources)
    # 优先用 ContextBuilder 组装的 kb_grounding（与 LLM 所见同源），回退到原始 kb_sources
    for kb in (result.get("kb_grounding") or result.get("kb_sources", [])):
        if kb.get("text"):
            guard_sources.append({"text": kb["text"]})

    try:
        outcome = ReliabilityService().check(full_text, guard_sources, mode="analysis")
        result["hallucination"] = serialize_guard_result(outcome)
    except Exception as e:
        logger.warning(f"HallucinationGuard check failed: {e}")


def _attach_provenance(result: dict):
    """给分析结论附出处声明：模型 / 生成路径 / KB 参考 / 时间。

    结论不能是黑盒：用户必须能看到"谁给出的、参考了什么知识库"。
    任何异常降级为空 dict，不影响分析主流程。
    """
    try:
        cfg = _state.get("cfg")
        kb_sources = result.get("kb_sources", []) or []
        docs = []
        for kb in kb_sources:
            name = kb.get("source") or ""
            if name and name not in docs:
                docs.append(name)
        from datetime import datetime
        result["provenance"] = {
            "model": cfg.llm.model if cfg else "",
            "provider": cfg.llm.provider if cfg else "",
            "path": result.get("analysis_path", ""),
            "kb_hits": len(kb_sources),
            "kb_documents": docs,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception as e:
        logger.warning(f"Attach provenance failed: {e}")
        result["provenance"] = {}


def _finalize_analysis(result: dict, session_type: str, title: str,
                       extra_context: dict = None, kb_title: str = None):
    """news/topic 端点共享后处理：会话创建 + KB 保存 + 出处声明。

    差异部分（news 研判建档、topic 新闻 meta 保存）留在各端点。
    """
    context = {
        "structured": result.get("structured", {}),
        "metrics": result.get("metrics", {}),
        "entities": result.get("entities", {}),
        "kb_sources": result.get("kb_sources", []),
        "assessment": result.get("assessment", ""),
        "confidence": result.get("confidence", ""),
    }
    if extra_context:
        context.update(extra_context)

    cm = _state.get("conversation_manager")
    if cm:
        result["session_id"] = cm.create_session(
            session_type=session_type, title=title[:50],
            initial_analysis=_build_full_analysis_text(result),
            context=context,
        )

    if result.get("assessment") and result.get("analysis"):
        _save_analysis_to_kb(kb_title if kb_title is not None else title,
                            result["assessment"], str(result["analysis"]), session_type,
                            confidence=result.get("confidence", ""))
        result["saved_to_kb"] = True

    _attach_provenance(result)


def _run_analysis_via_agent_chain(intent: str, raw_input: str, metadata: dict, parsed_data=None):
    """通过 Agent 链 (AnalysisAgent → ScoringAgent) 执行深度分析。

    Returns: 前端期望的 result dict，或 None（链失败时走 fallback）。
    """
    # orchestrator 每请求新建：pipeline/context 是实例级可变状态，
    # 共享单例在并发请求下会互相覆写链与上下文（结论串台）。
    # 工厂创建开销极小（无 API 调用），agent/registry 随之全新、天然隔离。
    from financial_rag.core.factory import create_orchestrator
    orch = create_orchestrator(
        retriever=_state.get("retriever"), llm=_state.get("llm"))

    orch.set_pipeline(["AnalysisAgent", "ScoringAgent"])
    context = AgentContext(
        raw_input=raw_input,
        parsed_data=parsed_data,
        metadata={"intent": intent, **metadata},
    )

    exec_result = orch.execute(raw_input, context=context)

    analysis_ar = exec_result.get("AnalysisAgent")
    scoring_ar = exec_result.get("ScoringAgent")

    if not analysis_ar or not analysis_ar.data:
        return None

    data = analysis_ar.data

    # 从 ScoringAgent 提取防幻觉结果
    hallucination = None
    if scoring_ar and scoring_ar.data:
        hc = scoring_ar.data.get("hallucination_check", {})
        if isinstance(hc, dict) and hc:
            hallucination = serialize_guard_result(hc)

    return {
        "assessment": data.get("assessment", ""),
        "analysis": data.get("analysis", ""),
        "structured": data.get("structured", {}),
        "confidence": data.get("confidence", ""),
        "hallucination": hallucination,
        "metrics": data.get("metrics", {}),
        "entities": data.get("entities", {}),
        "doc_type": data.get("doc_type", ""),
        "kb_sources": data.get("kb_sources", []),
        "kb_search_info": data.get("kb_search_info", {}),
        "analysis_path": data.get("analysis_path", ""),
        # 自研评判机制（新闻通路）：重大性 / 科创50 温度 / 50-50 融合明细 / 下一个节点
        "materiality": data.get("materiality"),
        "star50_impact": data.get("star50_impact"),
        "judgment_trace": data.get("judgment_trace"),
        "next_node": data.get("next_node"),
        # 判断增强：历史同类佐证（台账实证）；reasoning_plan 随 structured 透传
        "historical_cases": data.get("historical_cases", []),
        # 事件链：在途前情列表；chain_relation 随 structured 透传
        "active_events": data.get("active_events", []),
        # Topic-specific fields
        "topic": data.get("topic"),
        "news_count": data.get("news_count"),
        "news": data.get("news"),
    }


# ===================== Endpoints =====================


@router.get("/api/config")
async def api_config():
    global _config_cache, _config_cache_time
    await asyncio.to_thread(_ensure_init)
    now = time.time()
    if _config_cache and (now - _config_cache_time) < _CONFIG_TTL:
        return _config_cache
    cfg = _state["cfg"]
    from financial_rag.config import is_mock_enabled

    # KB health status
    kb_built = _state.get("kb_built", False)
    kb_docs = _state.get("kb_docs", [])
    init_errors = _state.get("init_errors", [])
    if kb_built:
        kb_status = {"state": "ready", "doc_count": len(kb_docs)}
    elif len(kb_docs) == 0:
        kb_status = {"state": "empty", "reason": "知识库为空，请先导入数据"}
    else:
        # Docs exist but index failed
        kb_err = next((e for e in init_errors if e["component"] == "kb_build"), None)
        reason = kb_err["error"] if kb_err else "索引构建失败"
        kb_status = {"state": "failed", "reason": reason}

    # Count tools and agents
    registry = _state.get("registry")
    tool_count = len(registry) if registry else 0
    agent_count = 3  # Ingestion, Analysis, Scoring (路由由 AgentRouter 承担)

    _config_cache = {
        "llm_model": cfg.llm.model,
        "embedding_model": cfg.llm.embedding_model,
        "rerank_model": cfg.llm.rerank_model,
        "provider": cfg.llm.provider,
        "has_api_key": _state["has_key"],
        "mock_mode": is_mock_enabled(),
        "kb_status": kb_status,
        "init_errors": init_errors,
        "tool_count": tool_count,
        "agent_count": agent_count,
    }
    _config_cache_time = now
    return _config_cache


# 重端点用同步 def：FastAPI 自动将其扔进线程池，避免阻塞事件循环。
# 若用 async def + 同步重活，单个分析会冻结全站（含轻量端点与静态资源）。
@router.post("/api/analyze/news")
def api_analyze_news(req: AnalyzeNewsRequest):
    """Analyze pasted news text via Agent chain: AnalysisAgent → ScoringAgent"""
    _ensure_init()

    text = req.text.strip()
    if not text:
        raise HTTPException(400, "请输入新闻内容")

    logger.info(f"[API] /analyze/news: text={len(text)}字, query={req.query!r}, kb_built={_state.get('kb_built', False)}")

    # --- Try Agent chain (AnalysisAgent → ScoringAgent) ---
    try:
        result = _run_analysis_via_agent_chain(
            intent="news",
            raw_input=text,
            metadata={"query": req.query or ""},
            parsed_data=[{"text": text}],
        )
        if result:
            logger.info(f"[API] /analyze/news [agent chain]: assessment={result.get('assessment')}")
        else:
            logger.warning("[API] /analyze/news: agent chain returned no data, falling back")
            result = None
    except Exception as e:
        logger.warning(f"[API] /analyze/news: agent chain failed: {e}, falling back")
        result = None

    # --- Fallback: direct service call ---
    if result is None:
        from financial_rag.services.analysis import analyze_news_text
        result = analyze_news_text(
            text, query=req.query,
            llm=_state["llm"] if _state.get("has_key") else None,
            retriever=_state.get("retriever"),
            kb_built=_state.get("kb_built", False),
        )
        _run_hallucination_check(result, extra_sources=[{"text": text}])
        logger.info(f"[API] /analyze/news [fallback]: assessment={result.get('assessment')}")

    # --- Post-processing: session + KB save + provenance（与 topic 端点共享）---
    session_topic = req.query or ""
    if not session_topic:
        companies = result.get("entities", {}).get("companies", [])
        if companies:
            first = companies[0]
            session_topic = first.get("name", "") if isinstance(first, dict) else str(first)
        if not session_topic:
            session_topic = result.get("doc_type", "") or "news"

    # 操作节奏参考：把方向/幅度/双窗/下一节点翻译成条件化的行动参考（纯规则，不含价位）
    # 放在两条路径（agent chain / 直调服务）汇合之后，只接线一处
    try:
        from financial_rag.services import judgment as _judgment
        result["action_plan"] = _judgment.build_action_plan(
            result.get("structured") or {}, result.get("star50_impact"))
    except Exception as e:
        logger.warning(f"[API] 操作节奏参考生成失败: {e}")
        result["action_plan"] = None

    _finalize_analysis(result, "news", session_topic,
                       extra_context={"news_text": text},
                       kb_title=session_topic[:20])

    # --- 研判闭环建档：验证窗口 + 到期日，供复盘页回看裁决 ---
    # 建档失败只警告不阻断：闭环是增益，不是分析主链路的依赖
    try:
        registry = _state.get("registry")
        tool = registry.get("record_news_verdict") if registry else None
        if tool:
            rec = tool.callback(
                result=result, session_id=result.get("session_id", ""),
                news_text=text, topic=session_topic,
            )
            if rec and rec.get("skipped"):
                # 非重大新闻不建档：小新闻不追求准确率，不往台账里灌水
                result["verdict_skipped"] = rec.get("reason", "")
                logger.info(f"[API] /analyze/news 不建档: {rec.get('reason')}")
            elif rec and not rec.get("error"):
                result["verdict_id"] = rec["verdict_id"]
                result["verification"] = rec["verification"]
                result["verdict_due_at"] = rec["due_at"]
                result["fermentation"] = rec.get("fermentation")
                result["ferment_due_at"] = rec.get("ferment_due_at", "")
                if rec.get("deduplicated"):
                    result["verdict_reused"] = True   # 同一份资料复用既有建档，前端提示不新增
            elif rec:
                logger.warning(f"[API] /analyze/news 研判建档失败: {rec.get('error')}")
    except Exception as e:
        logger.warning(f"[API] /analyze/news 研判建档异常: {e}")

    return result


@router.post("/api/analyze/topic")
def api_analyze_topic(req: AnalyzeTopicRequest):
    """Topic research via Agent chain: AnalysisAgent → ScoringAgent"""
    _ensure_init()

    topic = req.topic.strip()
    if not topic:
        raise HTTPException(400, "请输入研究话题")

    logger.info(f"[API] /analyze/topic: topic={topic!r}, max_news={req.max_news}, kb_built={_state.get('kb_built', False)}")

    # --- Try Agent chain (AnalysisAgent → ScoringAgent) ---
    try:
        result = _run_analysis_via_agent_chain(
            intent="deep_topic",
            raw_input=topic,
            metadata={"topic": topic, "max_news": req.max_news},
        )
        if result:
            logger.info(f"[API] /analyze/topic [agent chain]: assessment={result.get('assessment')}, "
                        f"news_count={result.get('news_count')}")
        else:
            logger.warning("[API] /analyze/topic: agent chain returned no data, falling back")
            result = None
    except Exception as e:
        logger.warning(f"[API] /analyze/topic: agent chain failed: {e}, falling back")
        result = None

    # --- Fallback: direct service call ---
    if result is None:
        from financial_rag.services.analysis import analyze_topic_research
        result = analyze_topic_research(
            topic, max_news=req.max_news,
            llm=_state["llm"] if _state.get("has_key") else None,
            retriever=_state.get("retriever"),
            kb_built=_state.get("kb_built", False),
        )
        topic_news_text = "\n".join(
            f"{n.get('title', '')} — {n.get('content', '')}"
            for n in result.get("news", [])[:5]
        )
        _run_hallucination_check(result,
                                   extra_sources=[{"text": topic_news_text}] if topic_news_text else [])
        logger.info(f"[API] /analyze/topic [fallback]: assessment={result.get('assessment')}")

    # --- Post-processing: session + KB save + provenance（与 news 端点共享）---
    _finalize_analysis(result, "topic", topic, extra_context={"topic": topic})

    # Store fetched news as metadata
    from datetime import datetime
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    meta_items = [
        {"keyword": topic, "title": n["title"], "source": n["source"],
         "publish_time": n["publish_time"], "fetched_at": fetched_at}
        for n in result.get("news", []) if n.get("title")
    ]
    if meta_items:
        with _state_lock:
            _state["meta_store"] = _state.get("meta_store", []) + meta_items
            _save_meta(_state["meta_store"])

    return result


@router.post("/api/metadata/clear")
async def api_metadata_clear():
    """Clear collected news metadata"""
    await asyncio.to_thread(_ensure_init)
    with _state_lock:
        _state["meta_store"] = []
        _save_meta([])
    return {"ok": True}


@router.get("/api/metadata/status")
async def api_metadata_status():
    """News metadata status"""
    await asyncio.to_thread(_ensure_init)
    meta = _state.get("meta_store", [])
    keywords = {}
    for m in meta:
        kw = m.get("keyword", "unknown")
        keywords[kw] = keywords.get(kw, 0) + 1
    return {
        "count": len(meta),
        "keywords": keywords,
        "path": _META_PATH,
        "file_exists": os.path.exists(_META_PATH),
    }


@router.post("/api/news")
def api_news(req: NewsRequest):
    _ensure_init()
    from financial_rag.tools.data.news_tools import run_news_pipeline

    data = run_news_pipeline(
        llm=_state["llm"] if _state["has_key"] else None,
        query=req.query,
        summarize=req.summarize,
        max_news=req.max_news,
    )

    # Read the generated markdown
    md_content = ""
    filepath = data.get("filepath", "")
    if filepath and os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            md_content = f.read()

    # Store as metadata only — news is context/labels, NOT KB knowledge
    from datetime import datetime
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    meta_items = []
    for item in data.get("items", []):
        title = item.get("title", "")
        if title.strip():
            meta_items.append({
                "keyword": data.get("main_keyword", ""),
                "title": title,
                "source": item.get("source", ""),
                "publish_time": item.get("publish_time", ""),
                "fetched_at": fetched_at,
            })

    with _state_lock:
        _state["meta_store"] = _state.get("meta_store", []) + meta_items
        _save_meta(_state["meta_store"])

    # Append to archive JSONL (raw data source)
    archive_path = _append_news_archive(data.get("items", []), data.get("main_keyword", ""))
    archive_count = 0
    if os.path.exists(archive_path):
        with open(archive_path, "r", encoding="utf-8") as f:
            archive_count = sum(1 for line in f if line.strip())

    return {
        "keyword": data.get("main_keyword", ""),
        "total_found": data.get("total_found", 0),
        "filepath": filepath,
        "has_summary": data.get("has_summary", False),
        "summary": data.get("summary", ""),
        "headlines": data.get("headlines", [])[:20],
        "items": data.get("items", [])[:10],
        "markdown": md_content,
        "meta_stored": len(meta_items),
        "meta_total": len(_state.get("meta_store", [])),
        "news_archive_path": archive_path,
        "news_archive_count": archive_count,
    }


@router.post("/api/kline")
def api_kline(req: KlineRequest):
    """K线技术分析 — 按需查询，不进知识库"""
    _ensure_init()
    from financial_rag.core.base import AgentContext
    from financial_rag.agents.analysis_agent import AnalysisAgent

    agent = AnalysisAgent()
    registry = _state.get("registry")
    executor = _state.get("executor")
    if registry and executor:
        agent.bind_tools(registry, executor)
    ctx = AgentContext(
        raw_input=req.query,
        metadata={
            "intent": "kline",
            "ts_code": req.ts_code,
            "name": req.name,
            "days": req.days,
            "period": req.period,
        }
    )
    result = agent.run(ctx)

    if not result.success:
        return {"success": False, "error": result.message, "query": req.query}

    data = result.data or {}
    return {
        "success": True,
        "ts_code": data.get("ts_code", ""),
        "name": data.get("name", ""),
        "days": data.get("days", req.days),
        "data_points": data.get("data_points", 0),
        "stats": data.get("stats", {}),
        "indicators": data.get("indicators", {}),
        "analysis": data.get("analysis", ""),
    }
