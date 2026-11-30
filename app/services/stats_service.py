"""统计后台聚合：Redis 计数（PV/来源/事件）+ MySQL 转化实数与公开周报清单。

注册与订阅以数据库为准直接 COUNT——数据本就落库，另写一套计数器只会造成双写不一致。
"""

from datetime import date, datetime, time
from typing import Any

from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.subscriptions import Subscriptions
from app.models.users import Users
from app.models.weekly_reports import WeeklyReports
from app.services.pv_stats import get_event_overview, get_pv_overview, get_weekly_pv_overview
from app.services.weekly_report_service import STAGE_LABELS


async def _conversion_stats(db: AsyncSession) -> dict[str, dict[str, int]]:
    """注册/订阅的累计与今日新增（created_at 为本地时间，与 Redis 日维度口径一致）。"""
    today_start = datetime.combine(date.today(), time.min)

    users_total = (await db.exec(select(func.count()).select_from(Users))).one()
    users_today = (await db.exec(select(func.count()).select_from(Users).where(Users.created_at >= today_start))).one()
    subs_total = (await db.exec(select(func.count()).select_from(Subscriptions))).one()
    subs_today = (
        await db.exec(select(func.count()).select_from(Subscriptions).where(Subscriptions.created_at >= today_start))
    ).one()

    return {
        "users": {"total": users_total, "today": users_today},
        "subscriptions": {"total": subs_total, "today": subs_today},
    }


async def _weekly_report_stats(db: AsyncSession, days: int) -> list[dict[str, Any]]:
    """公开周报清单及访问数据；只批量读取一次 MySQL 和一次 Redis。"""
    reports = list(
        (
            await db.exec(
                select(WeeklyReports)
                .where(WeeklyReports.status == "published")
                .order_by(
                    col(WeeklyReports.week_start).desc(),
                    col(WeeklyReports.district_name),
                    col(WeeklyReports.stage).desc(),
                    col(WeeklyReports.id),
                )
            )
        ).all()
    )
    report_ids = [report.id for report in reports if report.id is not None]
    pv_by_id = await get_weekly_pv_overview(report_ids, days)
    today = date.today().isoformat()

    items: list[dict[str, Any]] = []
    for report in reports:
        assert report.id is not None
        info = pv_by_id.get(report.id, {"total": 0, "daily": {}})
        daily = info["daily"]
        items.append(
            {
                "id": report.id,
                "title": report.title,
                "period_label": report.period_label,
                "district_name": report.district_name,
                "stage_label": STAGE_LABELS.get(report.stage, report.stage),
                "range_total": sum(daily.values()),
                "today": daily.get(today, 0),
                "total": info["total"],
            }
        )
    return items


async def get_stats_overview(db: AsyncSession, days: int = 7) -> dict[str, Any]:
    """统计后台总览：页面 PV（含来源）+ 核心事件 + 转化实数 + 公开周报访问。"""
    return {
        "pages": await get_pv_overview(days),
        "events": await get_event_overview(days),
        "conversions": await _conversion_stats(db),
        "weekly_reports": await _weekly_report_stats(db, days),
    }
