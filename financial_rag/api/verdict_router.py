"""
研判复盘端点 — 新闻解读闭环的回看与裁决

Endpoints:
- GET  /api/verdicts                      台账列表 + 命中率汇总（按口径分列）
- GET  /api/verdicts/{id}                 单条详情
- POST /api/verdicts/auto-adjudicate      到期未裁决条目自动补当前口径行情，并自动收集机器裁决（人可改判）
- POST /api/verdicts/{id}/price-ref       拉行情作客观参考（重活，同步 def 进线程池；phase 双窗）
- POST /api/verdicts/{id}/review          人工裁决（判对/判错/无法判定/未发酵/被覆盖；可一键确认机器预裁）
- POST /api/verdicts/{id}/window          改窗口/口径，重算到期日（target 指定改哪个窗）
- POST /api/verdicts/{id}/chain           人工关联事件链（机器漏连时人补上）
- DELETE /api/verdicts/{id}/chain         人工解除事件链
- POST /api/verdicts/{id}/deprecate       废弃研判卡片（不计入统计/不注入分析，可恢复）
- DELETE /api/verdicts/{id}/deprecate     恢复被废弃的研判
- POST /api/verdicts/{id}/black-swan      人工标记黑天鹅（本身不进统计，并触发熔断保护）
- DELETE /api/verdicts/{id}/black-swan    取消黑天鹅标记

写端点经注册工具委托（与 /api/chat/followup 同 precedent）；
台账读取、改窗口、废弃/恢复与黑天鹅标记是纯持久化，直调 service；自动补行情直调 verdict_tools（不进 LLM 工具注册）。
"""
import asyncio
import logging

from fastapi import APIRouter, HTTPException

from financial_rag.api.app_state import _state, _ensure_init
from financial_rag.api.models import (
    VerdictReviewRequest, VerdictWindowRequest, VerdictChainLinkRequest, VerdictDeprecateRequest,
    VerdictBlackSwanRequest,
)
from financial_rag.services import verdict as ledger
from financial_rag.tools.analysis import verdict_tools

logger = logging.getLogger(__name__)

router = APIRouter()


def _call_tool(name: str, **kwargs):
    """委托注册工具；工具未注册或返回 error 时抛 HTTPException。"""
    registry = _state.get("registry")
    tool = registry.get(name) if registry else None
    if not tool:
        raise HTTPException(500, f"{name} 工具未注册")
    result = tool.callback(**kwargs)
    if isinstance(result, dict) and result.get("error"):
        msg = result["error"]
        raise HTTPException(404 if "不存在" in msg else 400, msg)
    return result


# ===================== 读取 =====================


@router.get("/api/verdicts")
async def api_list_verdicts(status: str = "all", limit: int = 50):
    """台账列表（按创建时间倒序）+ 命中率汇总。

    命中率分母只含明确判对/判错，"无法判定"单列；无裁决时为 null。
    """
    entries = await asyncio.to_thread(ledger.list_entries, status, limit)
    # 汇总用全量（不受 status 筛选与 limit 影响），否则命中率会随筛选漂移
    all_entries = await asyncio.to_thread(ledger.list_entries, "all", 0)
    return {
        "count": len(entries),
        "entries": entries,
        "summary": ledger.summarize(all_entries),
    }


@router.get("/api/verdicts/{verdict_id}")
async def api_get_verdict(verdict_id: str):
    entry = await asyncio.to_thread(ledger.get_entry, verdict_id)
    if not entry:
        raise HTTPException(404, f"研判记录不存在: {verdict_id}")
    return entry


# ===================== 行情参考（重端点） =====================


@router.post("/api/verdicts/auto-adjudicate")
def api_auto_adjudicate_verdicts():
    """到期未裁决条目自动补当前口径行情，并自动收集机器裁决（source=machine，人可改判）。

    先补行情快照（只读本地 feed/mock，不触网），行情窗口走完即按 machine_suggest
    自动落盘机器裁决供命中率/Brier 积累样本；人工仍可随时改判覆盖。
    同步 def 进线程池。
    """
    _ensure_init()
    res = verdict_tools.auto_adjudicate_verdicts()
    logger.info(f"[API] /verdicts/auto-adjudicate → due={res.get('due')} refreshed={res.get('refreshed')} "
                f"collected={res.get('collected')} {res.get('by_verdict') or ''}")
    return res


# 重端点用同步 def：拉行情可能数秒，FastAPI 自动扔进线程池，不阻塞事件循环。
@router.post("/api/verdicts/{verdict_id}/price-ref")
def api_verdict_price_ref(verdict_id: str, phase: str = "reaction"):
    """拉取研判日至今的涨跌幅作客观参考。

    phase=reaction 过程观察窗（看市场是否即时定价，不计对错）；
    phase=fermentation 终局结算窗（预测与裁决主口径，做幅度对照）。
    行情只作证据，不等于判断对错——利好出尽也会跌，最终裁决权在人。
    """
    _ensure_init()
    logger.info(f"[API] /verdicts/{verdict_id}/price-ref phase={phase}")
    return _call_tool("fetch_verdict_price_ref", verdict_id=verdict_id, phase=phase)


# ===================== 人工裁决 / 改窗口 =====================


@router.post("/api/verdicts/{verdict_id}/review")
async def api_review_verdict(verdict_id: str, req: VerdictReviewRequest):
    """记录裁决：correct / wrong / inconclusive / unfermented / superseded。"""
    await asyncio.to_thread(_ensure_init)
    logger.info(f"[API] /verdicts/{verdict_id}/review: {req.human_verdict}")
    result = await asyncio.to_thread(
        _call_tool, "review_news_verdict",
        verdict_id=verdict_id, human_verdict=req.human_verdict, note=req.note,
        machine_confirmed=req.confirm_machine,
    )
    all_entries = await asyncio.to_thread(ledger.list_entries, "all", 0)
    result["summary"] = ledger.summarize(all_entries)
    return result


@router.post("/api/verdicts/{verdict_id}/window")
async def api_update_verdict_window(verdict_id: str, req: VerdictWindowRequest):
    """改窗口/口径并重算到期日。已裁决条目拒绝（保住原判与窗口一致）。

    target：observation 改过程观察窗，terminal 改终局结算窗；缺省按条目口径自动判定。
    """
    try:
        entry = await asyncio.to_thread(
            ledger.update_window, verdict_id,
            req.horizon_days, req.horizon_type, req.criteria, req.target,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not entry:
        raise HTTPException(404, f"研判记录不存在: {verdict_id}")
    logger.info(f"[API] /verdicts/{verdict_id}/window → 裁决窗 {entry.get('terminal_due_at') or entry['due_at']}")
    return {"verdict_id": verdict_id, "entry": entry}


# ===================== 人工事件链 =====================


@router.post("/api/verdicts/{verdict_id}/chain")
async def api_link_verdict_chain(verdict_id: str, req: VerdictChainLinkRequest):
    """人工关联事件链：本条 → 前情（reinforce/weaken/override/independent），双向落盘。"""
    await asyncio.to_thread(_ensure_init)
    logger.info(f"[API] /verdicts/{verdict_id}/chain → {req.related_verdict_id} ({req.relation})")
    result = await asyncio.to_thread(
        _call_tool, "link_verdict_chain",
        verdict_id=verdict_id, related_verdict_id=req.related_verdict_id,
        relation=req.relation, reason=req.reason,
    )
    # 目标条目的反向链接也变了，回全量列表供前端刷新链组视图
    result["entries"] = await asyncio.to_thread(ledger.list_entries, "all", 0)
    return result


@router.delete("/api/verdicts/{verdict_id}/chain")
async def api_unlink_verdict_chain(verdict_id: str):
    """人工解除事件链：清本条前情关联，并从目标摘掉反向链接。"""
    await asyncio.to_thread(_ensure_init)
    logger.info(f"[API] DELETE /verdicts/{verdict_id}/chain")
    result = await asyncio.to_thread(_call_tool, "unlink_verdict_chain", verdict_id=verdict_id)
    result["entries"] = await asyncio.to_thread(ledger.list_entries, "all", 0)
    return result


# ===================== 卡片废弃（数据治理） =====================


@router.post("/api/verdicts/{verdict_id}/deprecate")
async def api_deprecate_verdict(verdict_id: str, req: VerdictDeprecateRequest):
    """废弃一条研判：保留原始记录与证据，只打 deprecated 标记。

    废弃后不计入任何统计、不自动补行情/机器裁断、不注入同类历史佐证与在途前情；
    纯台账持久化直调 service（与改窗口同 precedent），可 DELETE 恢复。
    """
    entry = await asyncio.to_thread(ledger.deprecate, verdict_id, req.reason)
    if not entry:
        raise HTTPException(404, f"研判记录不存在: {verdict_id}")
    logger.info(f"[API] /verdicts/{verdict_id}/deprecate")
    return {"verdict_id": verdict_id, "entry": entry}


@router.delete("/api/verdicts/{verdict_id}/deprecate")
async def api_restore_verdict(verdict_id: str):
    """恢复被废弃的研判：摘掉 deprecated 标记，重新进入统计与裁断流程。"""
    entry = await asyncio.to_thread(ledger.restore, verdict_id)
    if not entry:
        raise HTTPException(404, f"研判记录不存在: {verdict_id}")
    logger.info(f"[API] DELETE /verdicts/{verdict_id}/deprecate → 恢复")
    return {"verdict_id": verdict_id, "entry": entry}


# ===================== 黑天鹅标记（熔断保护） =====================


@router.post("/api/verdicts/{verdict_id}/black-swan")
async def api_mark_black_swan(verdict_id: str, req: VerdictBlackSwanRequest):
    """人工标记黑天鹅：全球性/全行业系统性冲击。

    黑天鹅本身不开启链、不进任何统计；并触发熔断保护：黑天鹅时在途重叠的预测
    与熔断期内（直到下一条高影响事件重启）新建的条目标熔断作废，不进统计/裁断。
    纯台账持久化直调 service，可 DELETE 取消。
    """
    entry = await asyncio.to_thread(ledger.mark_black_swan, verdict_id, req.reason)
    if not entry:
        raise HTTPException(404, f"研判记录不存在: {verdict_id}")
    logger.info(f"[API] /verdicts/{verdict_id}/black-swan {req.reason!r}")
    return {"verdict_id": verdict_id, "entry": entry}


@router.delete("/api/verdicts/{verdict_id}/black-swan")
async def api_unmark_black_swan(verdict_id: str):
    """取消黑天鹅标记：摘掉 black_swan 字段，熔断派生随之解除。"""
    entry = await asyncio.to_thread(ledger.unmark_black_swan, verdict_id)
    if not entry:
        raise HTTPException(404, f"研判记录不存在: {verdict_id}")
    logger.info(f"[API] DELETE /verdicts/{verdict_id}/black-swan → 取消黑天鹅")
    return {"verdict_id": verdict_id, "entry": entry}