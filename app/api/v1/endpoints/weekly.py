from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_db
from app.schemas.response import SingleResponse
from app.schemas.weekly_report import OptionalDateQuery, StageQuery
from app.services import weekly_report_service

router = APIRouter()


@router.get("", response_model=SingleResponse, summary="公开地区周报索引")
async def list_weekly_reports(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    start_date: OptionalDateQuery = None,
    end_date: OptionalDateQuery = None,
    stage: StageQuery = "",
    district: str = Query(default="", max_length=50),
    page: int = Query(default=1, ge=1),
) -> SingleResponse:
    return SingleResponse(
        data=await weekly_report_service.list_public_weeks(
            db,
            page=page,
            start_date=start_date,
            end_date=end_date,
            stage=stage,
            district=district,
        )
    )


@router.get("/latest", response_model=SingleResponse, summary="首页最近地区周报")
async def latest_weekly_reports(
    db: Annotated[AsyncSession, Depends(get_async_db)],
    limit: int = Query(default=2, ge=1, le=2),
) -> SingleResponse:
    return SingleResponse(data=await weekly_report_service.latest_public_reports(db, limit=limit))


@router.get("/{report_id}", response_model=SingleResponse, summary="公开地区周报详情")
async def get_weekly_report(
    report_id: int,
    db: Annotated[AsyncSession, Depends(get_async_db)],
) -> SingleResponse:
    data: Optional[dict[str, Any]] = await weekly_report_service.get_public_report(db, report_id)
    if data is None:
        raise HTTPException(status_code=404, detail="周报不存在或未公开")
    return SingleResponse(data=data)
