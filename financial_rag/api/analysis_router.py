"""
Analysis + news endpoints

Endpoints:
- GET  /api/config
- GET  /api/analyze/hot-quad
- GET  /api/analyze/intercepts
- POST /api/analyze/news
"""
import asyncio
import time
import logging

from fastapi import APIRouter, HTTPException

from financial_rag.api.app_state import _state, _ensure_init
from financial_rag.api.models import AnalyzeNewsRequest
from financial_rag.core.base import AgentContext
from financial_rag.guard.service import ReliabilityService, SKIP_GUARD_ERROR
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
    ScaffoldAgent 上下文共用），确保 Guard 检查的文本和用户看到的一致。
    """
    from financial_rag.evidence.analysis_context import build_full_analysis_text
    return build_full_analysis_text(result)


def _run_hallucination_check(result: dict, extra_sources: list = None):
    """Run reliability check (L1-L4 rule layers) on analysis result and inject 'hallucination' key.

    Uses extra_sources (news text) as grounding material.
    Builds comprehensive text from structured output so Guard checks match what user sees.
    统一走 ReliabilityService：空文本/空来源不再静默 return，恒注入显式 skipped 标记。
    """
    analysis_text = result.get("analysis", "")
    # Build full text from structured output (mirrors what user sees on screen)
    full_text = _build_full_analysis_text(result) if analysis_text else ""

    guard_sources = []
    if extra_sources:
        guard_sources.extend(extra_sources)

    try:
        outcome = ReliabilityService().check(full_text, guard_sources, mode="analysis")
        result["hallucination"] = serialize_guard_result(outcome)
    except Exception as e:
        logger.warning(f"HallucinationGuard check failed: {e}")
        # 保护防幻觉链路：guard 故障不影响主分析，但仍给显式未校验（禁止静默跳过）
        result["hallucination"] = serialize_guard_result(
            {"skipped": True, "skip_reason": SKIP_GUARD_ERROR})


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
    """分析结果后处理：会话创建 + 出处声明（研判建档留在 news 端点）。

    kb_title 保留兼容（KB 写回已摘除，不再使用）。
    """
    context = {
        "structured": result.get("structured", {}),
        "metrics": result.get("metrics", {}),
        "entities": result.get("entities", {}),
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

    _attach_provenance(result)


def _extract_hallucination(scaffold_ar) -> dict:
    """从 ScaffoldAgent 结果提取并序列化防幻觉结果（保护层）。

    异常 / 结果缺失 / 无 hallucination_check → 显式 skipped(guard_error)，
    绝不抛异常连累主分析（曾包在 agent chain 外层 except 里 → result=None →
    整条分析 fallback 重跑一遍）。
    """
    try:
        if scaffold_ar and scaffold_ar.data:
            hc = scaffold_ar.data.get("hallucination_check", {})
            if isinstance(hc, dict) and hc:
                return serialize_guard_result(hc)
    except Exception as e:
        logger.warning(f"[API] guard 结果序列化失败，降级为显式未校验: {e}")
    return serialize_guard_result(
        {"skipped": True, "skip_reason": SKIP_GUARD_ERROR})


def _extract_scaffold(scaffold_ar) -> dict:
    """从 ScaffoldAgent 结果提取脚手架体检报告（保护层）。

    异常 / 结果缺失 → None（不连累主分析）。
    """
    try:
        if scaffold_ar and scaffold_ar.data:
            rep = scaffold_ar.data.get("scaffold_report")
            if isinstance(rep, dict) and rep:
                return rep
    except Exception as e:
        logger.warning(f"[API] scaffold 报告提取失败: {e}")
    return None


def _attach_scaffold(result: dict, source_text: str = ""):
    """直调服务（fallback）路径的脚手架体检：直接调 audit_analysis_scaffold。

    异常降级为 scaffold=None，不影响主分析。
    """
    try:
        from financial_rag.tools.analysis.scaffold_tools import audit_analysis_scaffold
        result["scaffold"] = audit_analysis_scaffold(
            structured=result.get("structured"),
            assessment_stats=result.get("assessment_stats"),
            source_text=source_text,
            analysis_path=result.get("analysis_path", ""),
            materiality=result.get("materiality"),
        )
    except Exception as e:
        logger.warning(f"Scaffold audit failed: {e}")
        result["scaffold"] = None


def _run_analysis_via_agent_chain(intent: str, raw_input: str, metadata: dict, parsed_data=None):
    """通过 Agent 链 (AnalysisAgent → ScaffoldAgent) 执行深度分析。

    Returns: 前端期望的 result dict，或 None（链失败时走 fallback）。
    """
    # orchestrator 每请求新建：pipeline/context 是实例级可变状态，
    # 共享单例在并发请求下会互相覆写链与上下文（结论串台）。
    # 工厂创建开销极小（无 API 调用），agent/registry 随之全新、天然隔离。
    from financial_rag.core.factory import create_orchestrator
    orch = create_orchestrator(
        retriever=_state.get("retriever"), llm=_state.get("llm"))

    orch.set_pipeline(["AnalysisAgent", "ScaffoldAgent"])
    context = AgentContext(
        raw_input=raw_input,
        parsed_data=parsed_data,
        metadata={"intent": intent, **metadata},
    )

    exec_result = orch.execute(raw_input, context=context)

    analysis_ar = exec_result.get("AnalysisAgent")
    scaffold_ar = exec_result.get("ScaffoldAgent")

    if not analysis_ar or not analysis_ar.data:
        return None

    data = analysis_ar.data

    # 从 ScaffoldAgent 提取防幻觉结果与脚手架体检（均受保护，不和主分析一同失败）
    hallucination = _extract_hallucination(scaffold_ar)
    scaffold = _extract_scaffold(scaffold_ar)

    return {
        "assessment": data.get("assessment", ""),
        "analysis": data.get("analysis", ""),
        "structured": data.get("structured", {}),
        "confidence": data.get("confidence", ""),
        "hallucination": hallucination,
        "scaffold": scaffold,
        # LLM 评估阶段统计（重试/修复/校验警告/截断）：此前 agent 链丢弃 → 前端校验警告框恒不可见
        "assessment_stats": data.get("assessment_stats"),
        # 与直调路径同形：长文压缩统计 / 概率输出层 / 思考计划 / 指数量能快照（此前 agent 链丢弃）
        "news_facts": data.get("news_facts"),
        "probabilities": data.get("probabilities"),
        "reasoning_plan": data.get("reasoning_plan", ""),
        "index_volume": data.get("index_volume"),
        "metrics": data.get("metrics", {}),
        "entities": data.get("entities", {}),
        "doc_type": data.get("doc_type", ""),
        "analysis_path": data.get("analysis_path", ""),
        # 自研评判机制（新闻通路）：重大性 / 科创50 温度 / 50-50 融合明细 / 下一个节点
        "materiality": data.get("materiality"),
        "star50_impact": data.get("star50_impact"),
        "judgment_trace": data.get("judgment_trace"),
        "next_node": data.get("next_node"),
        # 同类基率（台账实证全量统计）：结果页「同类事件胜率」卡展示（此前 agent 链丢字段）
        "base_rate": data.get("base_rate"),
        # 判断增强：历史同类佐证（台账实证）；reasoning_plan 随 structured 透传
        "historical_cases": data.get("historical_cases", []),
        # 事件链：在途前情列表；chain_relation 随 structured 透传
        "active_events": data.get("active_events", []),
        # 行情分档/成交额快照（2026-12-15）：随 agent 链透传，供下跌警示/建档 regime/前端展示
        "market_regime": data.get("market_regime", ""),
        "market_turnover": data.get("market_turnover"),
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

    # KB health status（retriever 懒加载：docs 存在且未出现 kb_build 错误即视为按需可用）
    kb_built = _state.get("kb_built", False)
    kb_docs = _state.get("kb_docs", [])
    init_errors = _state.get("init_errors", [])
    kb_err = next((e for e in init_errors if e["component"] == "kb_build"), None)
    if len(kb_docs) == 0:
        kb_status = {"state": "empty", "reason": "知识库为空"}
    elif kb_built or kb_err is None:
        kb_status = {"state": "ready", "doc_count": len(kb_docs)}
    else:
        # Docs exist but index failed
        kb_status = {"state": "failed", "reason": kb_err["error"]}

    # Count tools and agents
    registry = _state.get("registry")
    tool_count = len(registry) if registry else 0
    agent_count = 3  # Ingestion, Analysis, Scaffold (路由由 AgentRouter 承担)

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
@router.get("/api/analyze/hot-quad")
def api_analyze_hot_quad(refresh: int = 0):
    """今日热门四条：国内/国际 × 利好/利空 各挑 1 条（LLM 判方向/地域/情绪，失败回落规则词典）"""
    from financial_rag.config import config as _cfg
    from financial_rag.llm import get_llm
    from financial_rag.pick_news.hot_news import fetch_hot_quad
    llm = _state.get("llm") if _state.get("has_key") else None
    if llm is None and not _state.get("has_key"):
        # 未走过 _ensure_init 也可用 LLM：get_llm 是进程级单例（仅建客户端，不触发 KB 索引加载）
        llm = get_llm(
            api_key=_cfg.llm.api_key, model=_cfg.llm.model, base_url=_cfg.llm.base_url
        ) if _cfg.llm.api_key else None
    return fetch_hot_quad(refresh=bool(refresh), llm=llm)


@router.post("/api/analyze/news")
def api_analyze_news(req: AnalyzeNewsRequest):
    """Analyze pasted news text via Agent chain: AnalysisAgent → ScaffoldAgent"""
    _ensure_init()

    text = req.text.strip()
    if not text:
        raise HTTPException(400, "请输入新闻内容")

    logger.info(f"[API] /analyze/news: text={len(text)}字, query={req.query!r}, kb_built={_state.get('kb_built', False)}")

    # --- Try Agent chain (AnalysisAgent → ScaffoldAgent) ---
    try:
        result = _run_analysis_via_agent_chain(
            intent="news",
            raw_input=text,
            metadata={"query": req.query or "", "source_region": req.source_region},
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
        from financial_rag.judge.analysis import analyze_news_text
        result = analyze_news_text(
            text, query=req.query,
            llm=_state["llm"] if _state.get("has_key") else None,
            retriever=_state.get("retriever"),
            kb_built=_state.get("kb_built", False),
            source_region=req.source_region,
        )
        _run_hallucination_check(result, extra_sources=[{"text": text}])
        _attach_scaffold(result, text)
        logger.info(f"[API] /analyze/news [fallback]: assessment={result.get('assessment')}")

    # --- Post-processing: session + provenance ---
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
        from financial_rag.judge import judgment as _judgment
        result["action_plan"] = _judgment.build_action_plan(
            result.get("structured") or {}, result.get("star50_impact"),
            result.get("market_regime") or "")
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
                source_region=req.source_region,
            )
            if rec and rec.get("skipped"):
                # 非重大不入研判台账，但已记入拦截观察簿（到期用行情检验是否误杀）
                result["verdict_skipped"] = rec.get("reason", "")
                if rec.get("intercept_id"):
                    result["intercept_id"] = rec["intercept_id"]
                logger.info(f"[API] /analyze/news 不建档: {rec.get('reason')}")
            elif rec and not rec.get("error"):
                result["verdict_id"] = rec["verdict_id"]
                result["verification"] = rec["verification"]
                result["verdict_due_at"] = rec["due_at"]
                result["fermentation"] = rec.get("fermentation")
                result["ferment_due_at"] = rec.get("ferment_due_at", "")
                # 口径标记 + 终局裁决窗（前端建档卡主口径；旧条目复用时按 reaction_v1 降级展示）
                result["caliber"] = rec.get("caliber", "")
                result["terminal_due_at"] = rec.get("terminal_due_at", "")
                if rec.get("deduplicated"):
                    result["verdict_reused"] = True   # 同一份资料复用既有建档，前端提示不新增
            elif rec:
                logger.warning(f"[API] /analyze/news 研判建档失败: {rec.get('error')}")
    except Exception as e:
        logger.warning(f"[API] /analyze/news 研判建档异常: {e}")

    return result


@router.get("/api/analyze/intercepts")
def api_analyze_intercepts(limit: int = 50):
    """重大性拦截观察簿：被拦信号留档 + 到期/观察中科创50 真实行情检验"""
    from financial_rag.judge import intercept
    return intercept.list_intercepts(limit=limit)