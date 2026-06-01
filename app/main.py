from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.config import BASE_DIR, validate_config
from app.database import init_db, get_engine, get_connection, companies, company_info
from app.routers import auth, documents, search, ask, users, catalog, feedback, writing, bid

app = FastAPI(title="测绘规范知识库", version="1.0.0")


def run_company_migration():
    """Add companies table and company_id column if they don't exist."""
    import logging
    logger = logging.getLogger(__name__)
    from sqlalchemy import inspect, text as sa_text
    engine = get_engine()
    inspector = inspect(engine)

    # Ensure companies table exists
    if not inspector.has_table("companies"):
        companies.create(engine)
        logger.info("Created companies table")

    # Seed default company if table is empty
    conn = get_connection()
    try:
        existing = conn.execute(companies.select().limit(1)).fetchone()
        if not existing:
            conn.execute(companies.insert().values(name="默认公司"))
            conn.commit()
            logger.info("Seeded default company")
    finally:
        conn.close()

    # Add company_id column to company_info
    if inspector.has_table("company_info"):
        cols = [c["name"] for c in inspector.get_columns("company_info")]
        if "company_id" not in cols:
            conn = get_connection()
            try:
                conn.execute(sa_text("ALTER TABLE company_info ADD COLUMN company_id INTEGER REFERENCES companies(id)"))
                # Assign existing rows to default company
                default = conn.execute(companies.select().limit(1)).fetchone()
                if default:
                    conn.execute(company_info.update().values(company_id=default.id))
                conn.commit()
                logger.info("Migrated company_info table: added company_id column")
            finally:
                conn.close()


@app.on_event("startup")
def startup():
    validate_config()
    init_db()
    run_company_migration()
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
app.include_router(bid.router)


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
