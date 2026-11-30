import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.weekly_reports import WeeklyReports
from app.services import pv_stats, stats_service

pytest.importorskip("aiosqlite")

NOW = datetime(2026, 11, 30, 10, 0)


def _report(report_id: int, week_start: date, status: str = "published") -> WeeklyReports:
    return WeeklyReports(
        id=report_id,
        week_start=week_start,
        source_district="九龍城區",
        stage="secondary",
        source_run_id=1,
        generated_at=NOW,
        title=f"周报 {report_id}",
        period_label=f"{week_start.isoformat()} 至 {(week_start + timedelta(days=6)).isoformat()}",
        district_name="九龍城區",
        status=status,
        first_published_at=NOW if status == "published" else None,
        content_modified_at=NOW,
        created_by=1,
        updated_by=1,
        created_at=NOW,
        updated_at=NOW,
    )


def test_weekly_pv_overview_uses_report_scoped_keys(monkeypatch):
    dates = pv_stats._window_dates(2)
    values = {
        "pv:weekly:7:total": "12",
        "pv:weekly:9:total": "20",
        f"pv:weekly:7:{dates[0]}": "3",
        f"pv:weekly:7:{dates[1]}": "4",
        f"pv:weekly:9:{dates[0]}": "5",
        f"pv:weekly:9:{dates[1]}": "6",
    }
    expected_keys = ["pv:weekly:7:total", "pv:weekly:9:total"]
    expected_keys += [f"pv:weekly:{report_id}:{day}" for report_id in (7, 9) for day in dates]

    async def fake_mget(keys):
        assert keys == expected_keys
        return [values.get(key) for key in keys]

    monkeypatch.setattr(pv_stats.redis_async, "mget", fake_mget)
    overview = asyncio.run(pv_stats.get_weekly_pv_overview([7, 9], days=2))

    assert overview == {
        7: {"total": 12, "daily": {dates[0]: 3, dates[1]: 4}},
        9: {"total": 20, "daily": {dates[0]: 5, dates[1]: 6}},
    }


def test_weekly_report_stats_only_lists_published_and_aggregates_window(monkeypatch):
    today = date.today().isoformat()

    async def fake_overview(report_ids, days):
        assert report_ids == [8, 7]
        assert days == 14
        return {
            8: {"total": 20, "daily": {today: 3, "2026-11-29": 4}},
            7: {"total": 12, "daily": {today: 2}},
        }

    monkeypatch.setattr(stats_service, "get_weekly_pv_overview", fake_overview)

    async def exercise():
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        db = AsyncSession(engine, expire_on_commit=False)
        try:
            db.add(_report(7, date(2026, 11, 16)))
            db.add(_report(8, date(2026, 11, 23)))
            db.add(_report(9, date(2026, 11, 30), status="draft"))
            await db.commit()
            return await stats_service._weekly_report_stats(db, days=14)
        finally:
            await db.close()
            await engine.dispose()

    items = asyncio.run(exercise())
    assert [item["id"] for item in items] == [8, 7]
    assert items[0] == {
        "id": 8,
        "title": "周报 8",
        "period_label": "2026-11-23 至 2026-11-29",
        "district_name": "九龍城區",
        "stage_label": "中学",
        "range_total": 7,
        "today": 3,
        "total": 20,
    }
    assert items[1]["range_total"] == 2
    assert items[1]["today"] == 2
    assert items[1]["total"] == 12


def test_stats_overview_includes_weekly_reports(monkeypatch):
    async def pages(days):
        return {"schools": {"total": 1, "daily": {}, "sources": {}}}

    async def events(days):
        return {}

    async def conversions(db):
        return {"users": {"total": 1, "today": 0}}

    async def weekly(db, days):
        assert days == 30
        return [{"id": 7, "range_total": 8, "today": 2, "total": 12}]

    monkeypatch.setattr(stats_service, "get_pv_overview", pages)
    monkeypatch.setattr(stats_service, "get_event_overview", events)
    monkeypatch.setattr(stats_service, "_conversion_stats", conversions)
    monkeypatch.setattr(stats_service, "_weekly_report_stats", weekly)

    overview = asyncio.run(stats_service.get_stats_overview(object(), days=30))
    assert overview["weekly_reports"] == [{"id": 7, "range_total": 8, "today": 2, "total": 12}]
