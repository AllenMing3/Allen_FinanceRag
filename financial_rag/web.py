"""
Financial RAG Web UI — FastAPI 后端 (slim app wiring)

启动:  python -m financial_rag.web
访问:  http://localhost:8000

All endpoint logic lives in financial_rag/api/*_router.py modules.
This file only wires up the app, registers routers, and provides the entry point.
"""
import os
import sys
import signal
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# 抑制第三方库噪音日志（仅显示 WARNING 及以上）
for _noisy in ("chromadb", "httpx", "openai"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# Background startup: run _ensure_init() in a thread so server accepts
# requests immediately; endpoints still call _ensure_init() (idempotent)
# which blocks if init isn't done yet.
# ---------------------------------------------------------------------------
from financial_rag.api.app_state import _persist_state, _ensure_init, _state  # noqa: re-exported for test_smoke


def _background_init():
    """Run heavy init in background thread"""
    try:
        _ensure_init()
        logger.info("[Startup] Background init completed")
    except Exception as e:
        logger.warning(f"[Startup] Background init failed: {e}")


def _market_sync_worker():
    """行情自动同步：启动补录一次 + 交易日收盘后（>=15:05）自动同步（腾讯公开日线）。

    只在已收盘时采信当日 bar（见 market_sync._cutoff_date），盘中只补历史；
    服务未运行期间缺的日子下次启动补录。失败只记日志不阻断服务。
    """
    import time
    from financial_rag.services.market_sync import auto_sync_tick, sync_market_feed
    try:
        res = sync_market_feed()
        if res.get("ok"):
            logger.info(f"[MarketSync] 启动补录完成 截止 {res.get('cutoff_date')}")
        else:
            logger.warning(f"[MarketSync] 启动补录部分失败: {res.get('errors')}")
    except Exception as e:
        logger.warning(f"[MarketSync] 启动补录异常: {e}")
    while True:
        time.sleep(300)
        try:
            r = auto_sync_tick()
            if r.get("ran"):
                logger.info(f"[MarketSync] 收盘后自动同步 ok={r.get('ok')} 截止 {r.get('cutoff_date')}")
                if not r.get("ok"):
                    logger.warning(f"[MarketSync] 同步失败明细: {r.get('errors')}")
        except Exception as e:
            logger.warning(f"[MarketSync] 自动同步异常: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start init in background thread on startup
    t = threading.Thread(target=_background_init, daemon=True)
    t.start()
    # 行情自动同步（启动补录 + 每交易日收盘后自动拉腾讯日线）；MARKET_AUTO_SYNC=0 可关
    if os.getenv("MARKET_AUTO_SYNC", "1") != "0":
        threading.Thread(target=_market_sync_worker, name="market-sync", daemon=True).start()
    logger.info("[Startup] Server ready, background init running...")
    yield
    # Shutdown: persist state
    _persist_state()


# ---------------------------------------------------------------------------
# App & static files
# ---------------------------------------------------------------------------
app = FastAPI(title="Financial RAG", version="2.0.0", lifespan=lifespan)


class RevalidateStaticFiles(StaticFiles):
    """静态资源强制协商缓存：no-cache + 保留父类 ETag/Last-Modified。

    浏览器每次必须回源校验：未变 304（零传输成本），变了立即拿新版。
    默认 StaticFiles 只发 etag/last-modified 不发 cache-control，浏览器会
    启发式缓存——前端重构后老访客可能长时间看到旧 CSS/JS（实测撞到）。
    """

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


_static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(_static_dir, exist_ok=True)
app.mount("/static", RevalidateStaticFiles(directory=_static_dir), name="static")

# ---------------------------------------------------------------------------
# Register routers
# ---------------------------------------------------------------------------
from financial_rag.api.kb_router import router as _kb_router
from financial_rag.api.ingest_router import router as _ingest_router
from financial_rag.api.analysis_router import router as _analysis_router
from financial_rag.api.chat_router import router as _chat_router
from financial_rag.api.query_router import router as _query_router
from financial_rag.api.data_router import router as _data_router
from financial_rag.api.verdict_router import router as _verdict_router

app.include_router(_kb_router)
app.include_router(_ingest_router)
app.include_router(_analysis_router)
app.include_router(_chat_router)
app.include_router(_query_router)
app.include_router(_data_router)
app.include_router(_verdict_router)

# ---------------------------------------------------------------------------
# Serve frontend (cached HTML)
# ---------------------------------------------------------------------------
_index_html = None


@app.get("/", response_class=HTMLResponse)
def index():
    global _index_html
    if _index_html is None:
        html_path = os.path.join(_static_dir, "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            _index_html = f.read()
    return HTMLResponse(_index_html, headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main():
    import uvicorn
    host = os.getenv("WEB_HOST", "127.0.0.1")
    port = int(os.getenv("WEB_PORT", "8000"))
    logger.info(f"Starting Financial RAG Web UI at http://{host}:{port}")

    def _sig_handler(sig, frame):
        logger.info(f"\n[Signal {sig}] Shutting down, saving state...")
        _persist_state()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        uvicorn.run(app, host=host, port=port, log_level="info")
    finally:
        _persist_state()


if __name__ == "__main__":
    main()
