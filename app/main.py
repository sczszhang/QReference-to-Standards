from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.config import BASE_DIR, validate_config
from app.database import init_db
from app.routers import auth, documents, search, ask, users, catalog, feedback, writing

app = FastAPI(title="测绘规范知识库", version="1.0.0")


@app.on_event("startup")
def startup():
    validate_config()
    init_db()
    # Warm up DocumentIndexer in background so first real request doesn't stall
    import asyncio
    asyncio.get_event_loop().create_task(_warmup_document_indexer())


async def _warmup_document_indexer():
    """Trigger model loading once at startup so search_chunks is fast later."""
    import asyncio
    import logging
    logger = logging.getLogger(__name__)
    try:
        from app.services.document_indexer import DocumentIndexer
        indexer = DocumentIndexer()
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, indexer.search_chunks, "预热", 1)
        logger.info("DocumentIndexer warmup completed")
    except Exception:
        logger.warning("DocumentIndexer warmup failed", exc_info=True)


# 挂载静态文件服务
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")

# 注册路由
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(search.router)
app.include_router(ask.router)
app.include_router(users.router)
app.include_router(catalog.router)
app.include_router(feedback.router)
app.include_router(writing.router)


@app.get("/")
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/static/index.html")


@app.get("/health")
def health():
    from sqlalchemy import text
    from app.database import get_engine
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}
