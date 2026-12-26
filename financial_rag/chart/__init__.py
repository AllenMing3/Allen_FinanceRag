"""③ 出图（后端作图供数）— 给时间线图 / 走势主图供行情序列与状态

文件：
    market.py      — 指数日线 OHLCV + 两市成交额 + 交易日历 + 指数/成交量状态 + 市场环境（feed → mock 兜底）
    market_sync.py — 同花顺官方金融数据日线自动同步（落盘走 market 唯一写入口）

供数接口：GET /api/market/index（api/data_router.py）
           → 前端 static/modules/graph.js（时间线 SVG）、static/modules/az_trend.js（走势主图）
"""
