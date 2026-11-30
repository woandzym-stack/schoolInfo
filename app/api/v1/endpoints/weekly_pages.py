from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.auth import get_admin_user
from app.core.config import settings
from app.core.db import get_async_db
from app.core.templates import templates
from app.models.users import Users
from app.schemas.weekly_report import OptionalDateQuery, StageQuery
from app.services import weekly_report_service
from app.services.pv_stats import incr_weekly_pv

page_router = APIRouter(include_in_schema=False)


def _recent_week_range(week_count: int) -> tuple[date, date]:
    current_week_start, _ = weekly_report_service.current_week_bounds(weekly_report_service.hk_now())
    current_week_date = current_week_start.date()
    return current_week_date - timedelta(weeks=week_count - 1), current_week_date + timedelta(days=6)


def _quick_time_ranges(filters: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
    active = "custom" if filters["start_date"] or filters["end_date"] else "all"
    ranges: list[dict[str, Any]] = []
    for key, label, week_count in (("4w", "最近 4 周", 4), ("12w", "最近 12 周", 12), ("26w", "近半年", 26)):
        start, end = _recent_week_range(week_count)
        quick_filters = {
            **filters,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "all_time": "",
        }
        if filters["start_date"] == quick_filters["start_date"] and filters["end_date"] == quick_filters["end_date"]:
            active = key
        ranges.append({"key": key, "label": label, "filters": quick_filters})
    ranges.append(
        {
            "key": "all",
            "label": "全部时间",
            "filters": {**filters, "start_date": "", "end_date": "", "all_time": "1"},
        }
    )
    return ranges, active


def _not_found(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="weekly/404.html",
        context={
            "title": "周报不存在｜香港插班",
            "description": "周报不存在或尚未公开。",
            "canonical": None,
            "robots": "noindex",
        },
        status_code=404,
    )


def _detail_response(
    request: Request,
    report: dict[str, Any],
    canonical: str | None,
    robots: str,
) -> HTMLResponse:
    description = f"{report['district_name']}{report['stage_label']} {report['period_label']} 新收录的插班申请入口。"
    json_ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "headline": report["title"],
        "description": description,
        "datePublished": report["first_published_at"],
        "dateModified": report["content_modified_at"] or report["first_published_at"],
        "author": {"@type": "Organization", "name": "香港插班编辑组"},
        "publisher": {"@type": "Organization", "name": "香港插班"},
        "inLanguage": "zh-Hans",
    }
    if canonical:
        json_ld["mainEntityOfPage"] = canonical
    return templates.TemplateResponse(
        request=request,
        name="weekly/detail.html",
        context={
            "title": f"{report['title']}｜香港插班",
            "description": description,
            "canonical": canonical,
            "robots": robots,
            "report": report,
            "json_ld": json_ld,
        },
    )


@page_router.get("/weekly", response_class=HTMLResponse)
async def weekly_index_page(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_async_db)],
    start_date: OptionalDateQuery = None,
    end_date: OptionalDateQuery = None,
    all_time: bool = False,
    stage: StageQuery = "",
    district: str = Query(default="", max_length=50),
    page: int = Query(default=1, ge=1),
) -> HTMLResponse:
    has_time_input = start_date is not None or end_date is not None
    user_filtered = has_time_input or bool(district or stage)
    if not all_time and not has_time_input:
        start_date, end_date = _recent_week_range(4)
    try:
        data = await weekly_report_service.list_public_weeks(
            db,
            page=page,
            start_date=start_date,
            end_date=end_date,
            stage=stage,
            district=district,
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            return _not_found(request)
        raise
    filter_values = {
        "start_date": start_date.isoformat() if start_date else "",
        "end_date": end_date.isoformat() if end_date else "",
        "all_time": "1" if all_time else "",
        "district": district,
        "stage": stage,
    }
    filtered = any(value for key, value in filter_values.items() if key != "all_time")
    district_options = await weekly_report_service.list_public_districts(db)
    week_choices = await weekly_report_service.list_public_week_choices(db)
    week_options = [
        {
            "start": week.isoformat(),
            "end": (week + timedelta(days=6)).isoformat(),
            "label": f"{week.isoformat()} 至 {(week + timedelta(days=6)).isoformat()}",
        }
        for week in week_choices
    ]
    quick_ranges, active_time_range = _quick_time_ranges(filter_values)
    if user_filtered:
        canonical_path = "/weekly"
    elif all_time:
        canonical_path = "/weekly?all_time=1" if page == 1 else f"/weekly?all_time=1&page={page}"
    else:
        canonical_path = "/weekly" if page == 1 else f"/weekly?page={page}"
    return templates.TemplateResponse(
        request=request,
        name="weekly/list.html",
        context={
            "title": "插班申请动态｜香港插班",
            "description": "按时间范围、地区与学段查看本站新收录的香港学校插班申请入口。",
            "canonical": f"{settings.SITE_BASE_URL}{canonical_path}",
            "robots": "noindex,follow" if user_filtered or not data["total"] else "index,follow",
            "data": data,
            "filters": filter_values,
            "filtered": filtered,
            "district_options": district_options,
            "week_options": week_options,
            "quick_ranges": quick_ranges,
            "active_time_range": active_time_range,
            "page_numbers": list(range(max(1, page - 2), min(data["pages"], page + 2) + 1)),
        },
    )


@page_router.get("/weekly/{report_id}", response_class=HTMLResponse)
async def weekly_detail_page(
    report_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> HTMLResponse:
    report = await weekly_report_service.get_public_report(db, report_id)
    if report is None:
        return _not_found(request)
    await incr_weekly_pv(report_id, request)
    canonical = f"{settings.SITE_BASE_URL}/weekly/{report_id}"
    return _detail_response(request, report, canonical, "index,follow")


@page_router.get("/ui/admin/weekly/{report_id}/preview", response_class=HTMLResponse)
async def weekly_admin_preview(
    report_id: int,
    request: Request,
    _: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> HTMLResponse:
    report = await weekly_report_service.get_admin_preview(db, report_id)
    return _detail_response(request, report, None, "noindex,nofollow")
