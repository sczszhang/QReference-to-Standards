from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.config import BASE_DIR, validate_config
from app.database import init_db
from app.routers import auth, documents, search, ask, users, catalog, feedback, review

app = FastAPI(title="测绘规范知识库", version="1.0.0")


@app.on_event("startup")
def startup():
    validate_config()
    init_db()
    # 预热向量模型，避免首次搜索请求时加载过慢导致超时
    try:
        from app.services.vector_service import get_model
        get_model()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("向量模型预热失败: %s", e)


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
app.include_router(review.router)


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
