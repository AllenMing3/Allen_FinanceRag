"""
Data layer endpoints — 数据层可观测（横切关注点，独立于 KB CRUD）+ 行情每日登记

Endpoints:
- GET  /api/data-layer   → 存储归属清单 + 数据流图 + 实时状态 + 一致性体检（严格只读）
- GET  /api/market/index → 指数日线点位序列 + 交易日历（严格只读，供研判时间线图）
- POST /api/market-feed  → 登记用户每日指数 OHLCV / 两市成交额（按日期 upsert，唯一写入口）
- POST /api/market-feed/sync → 自动从腾讯公开日线同步最近交易日（指数 + 两市成交额）

GET 不依赖 app_state._state，不触发初始化/重建，启动前也可用。
"""
from datetime import date

from fastapi import APIRouter, Body, HTTPException

from financial_rag.services.data_layer import get_data_layer_map
from financial_rag.services.market import (
    DEFAULT_INDEX,
    INDEX_NAMES,
    MARKET_FEED_PATH,
    append_index_rows,
    append_turnover_rows,
    get_index_kline,
    index_volume_state,
    trading_calendar,
)
from financial_rag.services.market_sync import sync_market_feed

router = APIRouter()


@router.get("/api/data-layer")
def data_layer_map():
    """数据层全景：哪个库归谁管、每个操作落进哪几个库、各库当下状态。"""
    return get_data_layer_map()


@router.get("/api/market/index")
def api_market_index(days: int = 365, index_code: str = DEFAULT_INDEX):
    """指数日线点位序列 + 交易日历（只读）。

    数据源与研判验证同口径：用户每日 feed → mock 兜底，显式标 source。
    日历供前端把「N 个交易日后」的节点换算成日期；超出 feed 的部分按工作日投影。
    """
    days = max(1, min(int(days), 1000))
    df, source = get_index_kline(index_code, days=days)
    rows = [
        {
            "date": r["date"].strftime("%Y-%m-%d"),
            "open": round(float(r["open"]), 2),
            "high": round(float(r["high"]), 2),
            "low": round(float(r["low"]), 2),
            "close": round(float(r["close"]), 2),
            "volume": float(r["volume"]),
            "amount": float(r["amount"]),
        }
        for _, r in df.iterrows()
    ]
    cal = trading_calendar(past=days, future=240)
    return {
        "index_code": index_code,
        "index_name": INDEX_NAMES.get(index_code, index_code),
        "source": source,
        "count": len(rows),
        "rows": rows,
        "latest_date": rows[-1]["date"] if rows else None,
        "latest_close": rows[-1]["close"] if rows else None,
        # 自身量能快照（2026-12-16）：只读真实 feed，最新日未登记诚实缺席；前端量能副图/量比展示
        "volume_state": index_volume_state(index_code),
        "calendar": cal,
        "today": date.today().strftime("%Y-%m-%d"),
    }


@router.post("/api/market-feed")
def register_market_feed(payload: dict = Body(...)):
    """登记每日行情：指数 OHLCV 与两市成交额写进同一个 feed（按日期 upsert，原子写）。

    body: {"index_code": "000688.SH"（可选，默认科创50）,
           "index_rows": [{date, close, open?, high?, low?, volume?, amount?}],
           "turnover_rows": [{date, amount（亿元）}]}
    两类行至少给一类；date 与 close/amount 必填，非法行由写入函数跳过并如实返回 skipped。
    """
    index_rows = payload.get("index_rows") or []
    turnover_rows = payload.get("turnover_rows") or []
    for name, rows in (("index_rows", index_rows), ("turnover_rows", turnover_rows)):
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise HTTPException(status_code=400, detail=f"{name} 必须是对象数组")
    if not index_rows and not turnover_rows:
        raise HTTPException(status_code=400, detail="至少要登记一行指数收盘或两市成交额")
    out = {"feed_path": MARKET_FEED_PATH}
    if index_rows:
        out["index"] = append_index_rows(payload.get("index_code") or DEFAULT_INDEX, index_rows)
    if turnover_rows:
        out["turnover"] = append_turnover_rows(turnover_rows)
    return out


@router.post("/api/market-feed/sync")
def api_market_feed_sync(payload: dict = Body(default=None)):
    """从腾讯公开日线自动同步最近交易日（feed 已登记的全部指数 + 两市成交额）。

    body: {"days": 10}（可选，最近 N 个交易日，1~60 默认 10）。
    只写已收盘的交易日（盘中不采今天半截 bar）；成败都返回明细不抛 500，
    上游失败时 ok=false + errors 列表，feed 不受影响。
    """
    days = 10
    if isinstance(payload, dict) and payload.get("days") is not None:
        try:
            days = int(payload["days"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="days 必须是整数")
    return sync_market_feed(days=days)