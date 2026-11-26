from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from app.api.v1.endpoints.seo import seo_router
from app.api.v1.endpoints.ui import ui_router
from app.api.v1.endpoints.update_pages import legacy_updates_gone, page_router
from app.api.v1.endpoints.weekly_pages import page_router as weekly_page_router
from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logger import setup_logging
from app.core.middleware import LogMiddleware
from app.services.pv_stats import incr_pv


# 生命周期管理
@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时初始化日志
    setup_logging()
    logger.info("Application starting up...")

    # 生产环境安全验证
    if settings.RUN_MODE == "prod":
        if not settings.REDIS_PASSWORD:
            logger.error("❌ 生产环境必须配置Redis密码，请检查 .env 文件中的 REDIS_PASSWORD")
            raise ValueError("生产环境Redis密码未配置，禁止启动")
        if not settings.DB_PASSWORD:
            logger.error("❌ 生产环境必须配置数据库密码，请检查 .env 文件中的 DB_PASSWORD")
            raise ValueError("生产环境数据库密码未配置，禁止启动")
        if not settings.JWT_SECRET:
            logger.error("❌ 生产环境必须配置 JWT 密钥，请检查 .env 文件中的 JWT_SECRET")
            raise ValueError("生产环境JWT密钥未配置，禁止启动")
        logger.info("✅ 生产环境安全配置验证通过")

    # 针对 LLM 长耗时/流式场景的连接池配置
    limits = httpx.Limits(
        max_keepalive_connections=50,  # 维持的最大空闲连接数，减少频繁 TLS 握手的开销
        max_connections=500,  # 最大并发连接数（结合你的服务器配置及预期 QPS 调整）
        keepalive_expiry=30.0,  # 空闲连接保持时长(秒)
    )

    app.state.http_client = httpx.AsyncClient(http2=True, timeout=httpx.Timeout(300.0, connect=10.0), limits=limits)
    logger.info("LLM Gateway HTTP/2 Client Initialized.")

    try:
        yield
    finally:
        await app.state.http_client.aclose()
        logger.info("LLM Gateway HTTP/2 Client Closed.")
        logger.info("Application shutting down...")


app = FastAPI(title=settings.PROJECT_NAME, lifespan=lifespan)
# 大响应体压缩（如学校名录 700KB+ → ~100KB）；SSE 小 chunk 低于阈值不受影响
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(LogMiddleware)


# ✅ 注册全局异常处理 (建议放在中间件之后，路由之前)
register_exception_handlers(app)


# SEO：规范地址为 /，/static/schools.html 是同一份名录的重复入口，301 到 /。
# 必须在 StaticFiles 挂载之前注册，否则 /static/* 会被挂载直接接管，重定向不生效。
@app.get("/static/schools.html", include_in_schema=False)
async def redirect_static_schools(request: Request):
    target = "/"
    if request.url.query:
        target = f"/?{request.url.query}"
    return RedirectResponse(url=target, status_code=301)


# 旧管理静态文件也必须退役；StaticFiles 挂载会接管未提前注册的 /static/* 路径。
@app.get("/static/update_admin.html", include_in_schema=False)
async def retired_update_admin_static(request: Request):
    return legacy_updates_gone(request)


@app.get("/static/weekly_admin.html", include_in_schema=False)
async def redirect_weekly_admin_static():
    return RedirectResponse(
        url="/ui/admin/weekly",
        status_code=301,
        headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store"},
    )


app.mount("/static", StaticFiles(directory="app/static"), name="static")

# 注册路由
app.include_router(api_router, prefix=settings.API_V1_STR)

app.include_router(seo_router)

app.include_router(page_router)
app.include_router(weekly_page_router)

app.include_router(ui_router, prefix="/ui", tags=["UI"])


@app.get("/", include_in_schema=False)
async def root(request: Request):
    """首页直达学校名录页：/ 是名录的唯一规范地址（/ui/schools、/static/schools.html 均 301 到此）

    PV 计入 "schools" 桶。
    """
    await incr_pv("schools", request)
    return FileResponse(Path(__file__).parent / "static" / "schools.html")
