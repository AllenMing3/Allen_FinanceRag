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


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start init in background thread on startup
    t = threading.Thread(target=_background_init, daemon=True)
    t.start()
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
