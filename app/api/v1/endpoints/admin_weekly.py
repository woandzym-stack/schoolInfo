from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.auth import get_admin_user
from app.core.db import get_async_db
from app.models.users import Users
from app.schemas.response import SingleResponse
from app.schemas.weekly_report import (
    WeeklyReportBulkDelete,
    WeeklyReportContent,
    WeeklyReportGenerate,
    WeeklyReportVersion,
)
from app.services import weekly_report_service

router = APIRouter()


@router.get("/weekly", response_model=SingleResponse, summary="管理地区周报列表")
async def list_weekly_reports(
    _: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
    week_start: Optional[date] = None,
    status: str = Query(default="", pattern="^(|draft|published)$"),
) -> SingleResponse:
    data = await weekly_report_service.list_admin_reports(db, week_start=week_start, status=status)
    return SingleResponse(data=data)


@router.post("/weekly/generate", response_model=SingleResponse, summary="生成本周全部地区与学段草稿")
async def generate_weekly_reports(
    user: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
    payload: Optional[WeeklyReportGenerate] = None,
) -> SingleResponse:
    if payload is None:
        data = await weekly_report_service.generate_current_week(db, user.id)
    else:
        data = await weekly_report_service.generate_weeks_in_range(
            db,
            user.id,
            start_date=payload.start_date,
            end_date=payload.end_date,
        )
    return SingleResponse(data=data)


@router.delete("/weekly", response_model=SingleResponse, summary="批量删除从未发布的草稿")
async def delete_weekly_drafts(
    payload: WeeklyReportBulkDelete,
    user: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    data = await weekly_report_service.delete_draft_reports(db, payload.items, user.id)
    return SingleResponse(data=data)


@router.get("/weekly/{report_id}", response_model=SingleResponse, summary="管理地区周报详情")
async def get_weekly_report(
    report_id: int,
    _: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    return SingleResponse(data=await weekly_report_service.get_admin_report(db, report_id))


@router.put("/weekly/{report_id}", response_model=SingleResponse, summary="保存草稿或保存并公开")
async def save_weekly_report(
    report_id: int,
    payload: WeeklyReportContent,
    user: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    data = await weekly_report_service.save_report(db, report_id, payload, user.id)
    return SingleResponse(data=data)


@router.delete("/weekly/{report_id}", response_model=SingleResponse, summary="删除从未发布的草稿")
async def delete_weekly_draft(
    report_id: int,
    payload: WeeklyReportVersion,
    user: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    data = await weekly_report_service.delete_draft_report(db, report_id, payload.updated_at, user.id)
    return SingleResponse(data=data)


@router.post("/weekly/{report_id}/publish", response_model=SingleResponse, summary="发布地区周报")
async def publish_weekly_report(
    report_id: int,
    payload: WeeklyReportVersion,
    user: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    data = await weekly_report_service.publish_report(db, report_id, payload.updated_at, user.id)
    return SingleResponse(data=data)


@router.post("/weekly/{report_id}/withdraw", response_model=SingleResponse, summary="撤回地区周报")
async def withdraw_weekly_report(
    report_id: int,
    payload: WeeklyReportVersion,
    user: Annotated[Users, Depends(get_admin_user)],
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    data = await weekly_report_service.withdraw_report(db, report_id, payload.updated_at, user.id)
    return SingleResponse(data=data)
