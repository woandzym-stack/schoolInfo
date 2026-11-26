from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.core.templates import templates

page_router = APIRouter(include_in_schema=False)


def legacy_updates_gone(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="weekly/gone.html",
        context={
            "title": "申请快讯已下线｜香港插班",
            "description": "逐校申请快讯已由地区周报替代。",
            "canonical": None,
            "robots": "noindex",
        },
        status_code=410,
    )


@page_router.get("/updates", response_class=HTMLResponse)
async def retired_updates_page(request: Request) -> HTMLResponse:
    return legacy_updates_gone(request)


@page_router.get("/updates/{update_id}", response_class=HTMLResponse)
async def retired_update_detail_page(update_id: int, request: Request) -> HTMLResponse:
    return legacy_updates_gone(request)
