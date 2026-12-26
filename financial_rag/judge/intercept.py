"""
Financial RAG — 重大性拦截观察簿

被重大性门槛拦下的新闻（非重大）不入研判台账，但「拦截是否精准」不能只靠感觉：
留档拦截时的分数 / 原因 / 重大性决策全貌，到期用科创50 真实行情检验——
拦截日起 30 自然日窗口（与 verdict 终局结算窗同口径），累计 |涨跌| ≥ 3%
（与终局 p_big_move 大波动阈值一致）标「疑似误杀」，为后续校准门槛积累样本。

存储归 source 层（intercept_ledger.json，不可再生）：拦截时判定与后续行情观测
是不可再生的观测事实；单文件 JSON + RLock + 原子写，与 verdict_ledger 同模式。
观测结果读取时派生、不落盘；只读真实行情 feed，mock 永不参与，feed 未覆盖诚实
缺席给原因，不给假涨跌。
"""
import os
import json
import uuid
import logging
import threading
from datetime import datetime, date, timedelta

from financial_rag.chart import market
from financial_rag.evidence.persistence import (
    INTERCEPT_LEDGER_PATH, _atomic_write_json,
)
from financial_rag.review.verdict import (
    _news_fingerprint, _news_shingles, shingle_containment,
)

logger = logging.getLogger(__name__)

_lock = threading.RLock()

# 观察窗口与误杀阈值：与 verdict 终局口径对齐（30 自然日 · 累计 |涨跌| ≥ 3% 大波动）
WINDOW_DAYS = 30
BIG_MOVE_PCT = 3.0
_DUP_CONTAINMENT = 0.55
INDEX_CODE = market.DEFAULT_INDEX   # 000688.SH 科创50


# ---------------------------------------------------------------------------
# 台账 I/O
# ---------------------------------------------------------------------------

def load_ledger(path: str = INTERCEPT_LEDGER_PATH) -> dict:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except Exception as e:
            logger.warning(f"读取拦截观察簿失败: {e}")
    return {"entries": {}}


def _save_ledger(data: dict, path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write_json(path, data)


def _deadline(created_at: str) -> str:
    """拦截日 + WINDOW_DAYS 自然日（YYYY-MM-DD）。"""
    d = (created_at or "")[:10]
    if not d:
        return ""
    try:
        return (datetime.strptime(d, "%Y-%m-%d").date()
                + timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    except ValueError:
        return ""


# ---------------------------------------------------------------------------
# 拦截留档
# ---------------------------------------------------------------------------

def record(result: dict, session_id: str = "", news_text: str = "", topic: str = "",
           source_region: str = "domestic",
           path: str = INTERCEPT_LEDGER_PATH) -> dict:
    """记录一条被重大性门槛拦下的新闻（同资料去重复用既有条，刷新拦截判定）。

    只落不可再生的事实：拦截时的重大性判定（materiality + gate 决策全貌）、
    摘要/指纹、方向与市场分档；观测结果由 list_intercepts 读取时派生。
    去重口径与 verdict 台账一致（精确指纹 / shingle 包含度）；窗口锚定首次
    拦截日，不随重析漂移。
    """
    result = result or {}
    structured = result.get("structured") or {}
    materiality = result.get("materiality") or {}
    trace = result.get("judgment_trace") or {}
    decision = trace.get("decision") or {}
    region = source_region if source_region in ("domestic", "international") else "unlabeled"
    regime = result.get("market_regime", "")
    regime = regime if regime in ("up", "range", "down") else "unknown"
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    deadline = _deadline(created_at)
    fingerprint = _news_fingerprint(news_text)
    shingles = _news_shingles(news_text)
    excerpt = (news_text or "")[:300]
    gate = {
        "policy": decision.get("policy", ""),
        "source": decision.get("source", ""),
        "reason": decision.get("reason", ""),
        "flipped": bool(decision.get("flipped")),
        "rule": decision.get("rule") or {},
        "llm": decision.get("llm") or {},
        "final": decision.get("final") or {},
        "mismatch": trace.get("gate_mismatch"),
    }
    entry = {
        "id": f"ic_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}",
        "session_id": session_id or "",
        "created_at": created_at,
        "topic": (topic or "")[:50],
        "news_excerpt": excerpt,
        "news_fingerprint": fingerprint,
        "news_shingles": shingles,
        "assessment": result.get("assessment", "") or structured.get("verdict", ""),
        "verdict_grade": structured.get("verdict_grade", ""),
        "confidence": result.get("confidence", ""),
        "materiality": materiality,
        "gate": gate,
        "source_region": region,
        "market_regime": regime,
        "window_days": WINDOW_DAYS,
        "deadline": deadline,
    }
    with _lock:
        data = load_ledger(path)
        dup = None
        if fingerprint or shingles:
            for e in data["entries"].values():
                if fingerprint and e.get("news_fingerprint") == fingerprint:
                    dup = e
                    break
                old_sh = e.get("news_shingles") or []
                if shingles and old_sh and shingle_containment(shingles, old_sh) >= _DUP_CONTAINMENT:
                    dup = e
                    break
        if dup is not None:
            dup.update({
                "session_id": session_id or dup.get("session_id", ""),
                "assessment": entry["assessment"],
                "verdict_grade": entry["verdict_grade"],
                "confidence": entry["confidence"],
                "materiality": entry["materiality"],
                "gate": entry["gate"],
                "source_region": entry["source_region"],
                "market_regime": entry["market_regime"],
                "news_fingerprint": fingerprint or dup.get("news_fingerprint", ""),
                "news_shingles": shingles or dup.get("news_shingles", []),
                "reanalyze_count": dup.get("reanalyze_count", 0) + 1,
                "last_analyzed_at": created_at,
            })
            _save_ledger(data, path)
            logger.info(f"[Intercept] 同一资料复用拦截留档: {dup['id']} "
                        f"(重析 {dup['reanalyze_count']} 次)")
            return {**dup, "deduplicated": True}
        data["entries"][entry["id"]] = entry
        _save_ledger(data, path)
    mat_brief = (f"{materiality.get('score')}/{materiality.get('threshold')} 分"
                 if materiality.get("score") is not None
                 else f"置信 {materiality.get('confidence', '?')}")
    logger.info(f"[Intercept] 拦截留档: {entry['id']} {entry['topic']!r} "
                f"({mat_brief}, 窗口至 {deadline})")
    return dict(entry)


# ---------------------------------------------------------------------------
# 窗口观测（读取时派生，不落盘；只读真实行情 feed）
# ---------------------------------------------------------------------------

def _feed_max_date(past: int = 400) -> str:
    """真实行情 feed 最新交易日（无 feed 返回空串）；mock 不算真实数据。"""
    try:
        cal = market.trading_calendar(past=past)
    except Exception as e:
        logger.warning(f"[Intercept] 交易日历不可用: {e}")
        return ""
    if cal.get("source") != "user_feed":
        return ""
    return cal.get("feed_max") or ""


def _observe(entry: dict, feed_max: str, today: str) -> dict:
    """派生单条的科创50 窗口观测：拦截日锚点 → min(截止日, feed 最新日)。

    状态：no_data（真实行情缺席）/ observing（窗未走完）/ suspected_miss
    （窗走完且 |涨跌| ≥ 3% → 疑似误杀）/ cleared（窗走完且 < 3% → 拦截成立）。
    """
    created = (entry.get("created_at") or "")[:10]
    deadline = entry.get("deadline") or _deadline(entry.get("created_at", ""))
    base = {
        "window_days": int(entry.get("window_days") or WINDOW_DAYS),
        "deadline": deadline,
        "big_move_pct": BIG_MOVE_PCT,
        "index_code": INDEX_CODE,
        "index_name": market.INDEX_NAMES.get(INDEX_CODE, INDEX_CODE),
    }
    if not created or not deadline:
        return {**base, "available": False, "status": "no_data",
                "reason": "缺少拦截日期，无法锚定行情窗口"}
    if not feed_max:
        return {**base, "available": False, "status": "no_data",
                "reason": "科创50 真实行情未登记（行情 feed 缺失，不给模拟数据）"}
    end_date = min(deadline, feed_max)
    window_complete = feed_max >= deadline
    chg = market.index_window_change(INDEX_CODE, created, end_date)
    if not chg.get("available"):
        return {**base, "available": False, "window_complete": window_complete,
                "status": "no_data",
                "reason": chg.get("reason") or "行情 feed 未覆盖该窗口"}
    change_pct = chg["change_pct"]
    big_move = abs(change_pct) >= BIG_MOVE_PCT
    if window_complete:
        status = "suspected_miss" if big_move else "cleared"
    else:
        status = "observing"
    try:
        days_left = max(0, (datetime.strptime(deadline, "%Y-%m-%d").date()
                            - datetime.strptime(today, "%Y-%m-%d").date()).days)
    except ValueError:
        days_left = 0
    return {
        **base,
        "available": True,
        "data_source": chg.get("data_source", "user_feed"),
        "base_date": chg.get("base_date", ""),
        "end_date": chg.get("end_date", ""),
        "change_pct": change_pct,
        "window_complete": window_complete,
        "days_left": days_left,
        "big_move": big_move,
        "suspected_miss": bool(window_complete and big_move),
        "early_warning": bool(big_move and not window_complete),
        "status": status,
    }


def summarize(items: list) -> dict:
    """汇总窗口观测：走完数 / 疑似误杀数 / 大波动率（只统计窗走完样本）。"""
    total = len(items)
    obs = [i.get("observation") or {} for i in items]
    available = [o for o in obs if o.get("available")]
    complete = [o for o in available if o.get("window_complete")]
    suspected = [o for o in complete if o.get("suspected_miss")]
    cleared = [o for o in complete if o.get("status") == "cleared"]
    observing = [o for o in available if not o.get("window_complete")]
    early = [o for o in observing if o.get("early_warning")]
    rate = round(len(suspected) * 100.0 / len(complete), 1) if complete else None
    return {
        "total": total,
        "observed": len(available),
        "complete": len(complete),
        "suspected_miss": len(suspected),
        "cleared": len(cleared),
        "observing": len(observing),
        "early_warning": len(early),
        "no_data": total - len(available),
        "big_move_rate_pct": rate,
        "window_days": WINDOW_DAYS,
        "big_move_pct": BIG_MOVE_PCT,
    }


def list_intercepts(limit: int = 50, path: str = INTERCEPT_LEDGER_PATH) -> dict:
    """拦截观察列表（按拦截时间倒序）+ 全量汇总。

    count = 拦截留档总数；items 截断到 limit；summary 按全部条目的观测派生。
    观测只读真实行情 feed，mock 缺席诚实标 no_data。
    """
    with _lock:
        entries = list(load_ledger(path)["entries"].values())
    feed_max = _feed_max_date() if entries else ""
    today = date.today().strftime("%Y-%m-%d")
    items = []
    for e in entries:
        out = dict(e)
        out["observation"] = _observe(e, feed_max, today)
        items.append(out)
    items.sort(key=lambda e: e.get("created_at", ""), reverse=True)
    summary = summarize(items)
    return {"count": len(items), "items": items[:limit] if limit else items,
            "summary": summary}
