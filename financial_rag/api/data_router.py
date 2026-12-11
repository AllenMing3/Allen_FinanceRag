"""
Data layer endpoints — 数据层可观测（横切关注点，独立于 KB CRUD）+ 行情每日登记

Endpoints:
- GET  /api/data-layer   → 存储归属清单 + 数据流图 + 实时状态 + 一致性体检（严格只读）
- POST /api/market-feed  → 登记用户每日指数 OHLCV / 两市成交额（按日期 upsert，唯一写入口）

GET 不依赖 app_state._state，不触发初始化/重建，启动前也可用。
"""
from fastapi import APIRouter, Body, HTTPException

from financial_rag.services.data_layer import get_data_layer_map
from financial_rag.services.market import (
    DEFAULT_INDEX,
    MARKET_FEED_PATH,
    append_index_rows,
    append_turnover_rows,
)

router = APIRouter()


@router.get("/api/data-layer")
def data_layer_map():
    """数据层全景：哪个库归谁管、每个操作落进哪几个库、各库当下状态。"""
    return get_data_layer_map()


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