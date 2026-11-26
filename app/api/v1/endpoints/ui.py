from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from app.api.v1.endpoints.update_pages import legacy_updates_gone
from app.services.pv_stats import incr_pv

ui_router = APIRouter(tags=["UI"])


@ui_router.get("/schools", include_in_schema=False)
async def redirect_schools_directory(request: Request):
    """名录的规范地址是 /，本路径 301 跳转并保留 query（UTM / 筛选参数不丢失）。

    跳转本身不计 PV，由目标地址 / 统计。
    """
    target = "/"
    if request.url.query:
        target = f"/?{request.url.query}"
    return RedirectResponse(url=target, status_code=301)


@ui_router.get("/subscriptions", summary="我的订阅", include_in_schema=False)
async def serve_subscriptions(request: Request):
    """我的订阅页面（登录态由前端探测 /auth/me 判定）"""
    await incr_pv("subscriptions", request)
    base_dir = Path(__file__).resolve().parent.parent.parent.parent
    html_path = base_dir / "static" / "subscriptions.html"

    if not html_path.exists():
        raise HTTPException(status_code=404, detail="Frontend UI not found. Please check app/static/subscriptions.html")

    return FileResponse(html_path)


@ui_router.get("/admin/updates", summary="旧插班动态管理（已停用）", include_in_schema=False)
async def retire_update_admin(request: Request):
    """旧逐校快讯管理已停用，历史数据不再通过此页面编辑。"""
    return legacy_updates_gone(request)


@ui_router.get("/admin/weekly", summary="地区周报管理", include_in_schema=False)
async def serve_weekly_admin():
    """管理页面只提供静态壳；周报数据均由管理 API 鉴权返回。"""
    base_dir = Path(__file__).resolve().parent.parent.parent.parent
    html_path = base_dir / "static" / "weekly_admin.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="Frontend UI not found. Please check app/static/weekly_admin.html")
    return FileResponse(html_path, headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store"})


@ui_router.get("/stats", summary="页面访问统计", include_in_schema=False)
async def serve_stats():
    """PV 统计仪表盘（数据接口 /api/v1/stats/visits 需登录，未登录由前端提示）。

    本页自身不打点，避免管理员自查污染统计。
    """
    base_dir = Path(__file__).resolve().parent.parent.parent.parent
    html_path = base_dir / "static" / "stats.html"

    if not html_path.exists():
        raise HTTPException(status_code=404, detail="Frontend UI not found. Please check app/static/stats.html")

    return FileResponse(html_path)
