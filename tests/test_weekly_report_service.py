import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import AsyncIterator

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import mysql
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable
from sqlmodel import SQLModel, col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.admission_changes import AdmissionChanges
from app.models.admission_links import AdmissionLinks
from app.models.schools import Schools
from app.models.weekly_report_links import WeeklyReportLinks
from app.models.weekly_report_schools import WeeklyReportSchools
from app.models.weekly_reports import WeeklyReports
from app.models.weekly_run_log import WeeklyRunLog
from app.schemas.weekly_report import WeeklyReportContent, WeeklyReportDeleteItem
from app.services import weekly_report_service as service

pytest.importorskip("aiosqlite")

NOW = datetime(2026, 11, 23, 10, 0)  # Hong Kong naive time, Monday
WEEK_START = datetime(2026, 11, 23, 0, 0)
WEEK_END = datetime(2026, 11, 30, 0, 0)


@asynccontextmanager
async def db_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    db = AsyncSession(engine, expire_on_commit=False)
    try:
        yield db
    finally:
        await db.close()
        await engine.dispose()


def school_row(
    school_id: int,
    name: str = "示例中學",
    district: str | None = "九龍城區",
    stage: str = "secondary",
) -> Schools:
    return Schools(
        id=school_id,
        name=name,
        simple_name=name,
        district=district,
        stage=stage,
        hk_rank_low=school_id,
        created_at=NOW,
        updated_at=NOW,
    )


def change_row(
    change_id: int,
    school_id: int,
    url: str,
    detected_at: datetime = NOW,
    change_type: str = "added",
    source: str = "weekly",
) -> AdmissionChanges:
    return AdmissionChanges(
        id=change_id,
        school_id=school_id,
        url=url,
        change_type=change_type,
        source=source,
        detected_at=detected_at,
    )


def current_link_row(
    link_id: int,
    school_id: int,
    url: str,
    link_text: str = "插班申請表",
) -> AdmissionLinks:
    return AdmissionLinks(
        id=link_id,
        school_id=school_id,
        url=url,
        link_text=link_text,
        created_at=NOW,
    )


def run_row(
    run_id: int,
    status: str = "success",
    started_at: datetime = NOW - timedelta(hours=1),
    finished_at: datetime | None = NOW - timedelta(minutes=30),
) -> WeeklyRunLog:
    return WeeklyRunLog(
        id=run_id,
        run_date=started_at.date(),
        started_at=started_at,
        finished_at=finished_at,
        status=status,
        created_at=started_at,
    )


def report_row(
    report_id: int = 1,
    source_district: str = "九龍城區",
    status: str = "draft",
    title: str = "示例周報",
    period_label: str = "2026-11-23 至 2026-11-29",
    district_name: str = "九龍城區",
    stage: str = "secondary",
) -> WeeklyReports:
    return WeeklyReports(
        id=report_id,
        week_start=WEEK_START.date(),
        source_district=source_district,
        stage=stage,
        source_run_id=1,
        generated_at=NOW,
        title=title,
        period_label=period_label,
        district_name=district_name,
        status=status,
        created_by=7,
        updated_by=7,
        created_at=NOW,
        updated_at=NOW,
    )


def school_snapshot_row(
    snapshot_id: int = 1,
    report_id: int = 1,
    school_id: int = 1,
    school_name: str = "示例中學",
    stage: str = "secondary",
) -> WeeklyReportSchools:
    return WeeklyReportSchools(
        id=snapshot_id,
        report_id=report_id,
        school_id=school_id,
        school_name=school_name,
        stage=stage,
        sort_order=0,
        created_at=NOW,
        updated_at=NOW,
    )


def link_snapshot_row(
    snapshot_id: int = 1,
    report_school_id: int = 1,
    school_id: int = 1,
    change_id: int = 1,
    url: str = "https://example.com/FormA",
    link_name: str = "插班申請表",
    is_excluded: bool = False,
) -> WeeklyReportLinks:
    return WeeklyReportLinks(
        id=snapshot_id,
        report_school_id=report_school_id,
        school_id=school_id,
        change_id=change_id,
        url=url,
        normalized_url=service.normalize_admission_url(url),
        link_name=link_name,
        detected_at=NOW,
        is_excluded=is_excluded,
        source_present=True,
        created_at=NOW,
        updated_at=NOW,
    )


async def generate(db: AsyncSession) -> dict:
    return await service.generate_current_week(db, user_id=7, now=NOW)


def test_mysql_ddl_uses_binary_url_identity_and_microsecond_versions():
    report_ddl = str(CreateTable(WeeklyReports.__table__).compile(dialect=mysql.dialect()))
    school_ddl = str(CreateTable(WeeklyReportSchools.__table__).compile(dialect=mysql.dialect()))
    link_ddl = str(CreateTable(WeeklyReportLinks.__table__).compile(dialect=mysql.dialect()))
    assert "updated_at DATETIME(6) NOT NULL" in report_ddl
    assert "first_published_at DATETIME(6)" in report_ddl
    assert "content_modified_at DATETIME(6)" in report_ddl
    assert "UNIQUE (week_start, source_district, stage)" in report_ddl
    assert "UNIQUE (report_id, school_id)" in school_ddl
    assert "normalized_url VARBINARY(2000) NOT NULL" in link_ddl
    assert "UNIQUE (school_id, normalized_url)" in link_ddl


def test_normalize_admission_url_returns_canonical_bytes_without_losing_path_identity():
    assert service.normalize_admission_url("  HTTPS://EXAMPLE.COM:443/FormA?Q=One#first  ") == (
        b"https://example.com/FormA?Q=One"
    )
    assert service.normalize_admission_url("https://example.com/FormA?Q=One#second") == (
        b"https://example.com/FormA?Q=One"
    )
    assert service.normalize_admission_url("HTTP://EXAMPLE.COM:80/apply#fragment") == b"http://example.com/apply"
    assert service.normalize_admission_url("https://example.com:8443/apply") == b"https://example.com:8443/apply"

    path_and_query_variants = {
        service.normalize_admission_url("https://example.com/FormA?Q=One"),
        service.normalize_admission_url("https://example.com/forma?Q=One"),
        service.normalize_admission_url("https://example.com/FormA?q=One"),
        service.normalize_admission_url("https://example.com/FormA/?Q=One"),
    }
    assert len(path_and_query_variants) == 4
    assert service.normalize_admission_url("https://example.com/FormA/?Q=One") == (b"https://example.com/FormA/?Q=One")


@pytest.mark.parametrize(
    "raw",
    [
        "https://user:pass@example.com/apply",
        "https://@example.com/apply",
        "https://:@example.com/apply",
        "https://./apply",
        "https://example.com/Form\tA",
        "https://example.com/Form\nA",
        "https://example.com\\@other.example/apply",
        "https://example.com:not-a-port/apply",
        "https://example.com:70000/apply",
        "ftp://example.com/apply",
        "javascript:alert(1)",
    ],
)
def test_normalize_admission_url_rejects_credentials_invalid_ports_and_schemes(raw: str):
    with pytest.raises(ValueError):
        service.normalize_admission_url(raw)


def test_current_week_bounds_cover_monday_through_sunday():
    for value in (
        datetime(2026, 11, 23, 0, 0),
        NOW,
        datetime(2026, 11, 29, 23, 59, 59, 999999),
    ):
        assert service.current_week_bounds(value) == (WEEK_START, WEEK_END)


def test_generation_requires_latest_complete_successful_run_within_one_week():
    async def run():
        async with db_session() as db:
            with pytest.raises(HTTPException) as no_run:
                await generate(db)
            assert no_run.value.status_code == 409
            assert "尚未执行" in no_run.value.detail

            # An older success must not make a newer failed or running run eligible.
            db.add(run_row(1))
            db.add(run_row(2, status="failed"))
            await db.commit()
            with pytest.raises(HTTPException) as failed:
                await generate(db)
            assert failed.value.status_code == 409
            assert "尚未成功" in failed.value.detail

            db.add(run_row(3, status="running", finished_at=None))
            await db.commit()
            with pytest.raises(HTTPException) as running:
                await generate(db)
            assert running.value.status_code == 409
            assert "尚未成功" in running.value.detail

            db.add(
                run_row(
                    4,
                    started_at=datetime(2026, 11, 29, 23, 59),
                    finished_at=datetime(2026, 11, 30, 0, 1),
                )
            )
            await db.commit()
            with pytest.raises(HTTPException) as cross_week:
                await generate(db)
            assert cross_week.value.status_code == 409
            assert "跨越自然周" in cross_week.value.detail

    asyncio.run(run())


def test_generation_uses_all_history_first_added_with_stable_ties_and_cross_week_dedup():
    async def run():
        old_now = NOW - timedelta(days=7)
        async with db_session() as db:
            db.add(school_row(1))
            db.add_all(
                [
                    run_row(1, started_at=old_now - timedelta(hours=1), finished_at=old_now),
                    run_row(2),
                    # Same permanent identity in an earlier and the current week.
                    change_row(1, 1, "HTTPS://EXAMPLE.COM:443/apply#old", detected_at=old_now),
                    change_row(2, 1, "https://example.com/apply#new"),
                    # Equal detected_at: lower id wins.
                    change_row(10, 1, "https://example.com/tie"),
                    change_row(9, 1, "https://EXAMPLE.com:443/tie#fragment"),
                    # Different detected_at: earlier timestamp wins despite higher id.
                    change_row(12, 1, "https://example.com/early", detected_at=NOW - timedelta(hours=1)),
                    change_row(11, 1, "https://EXAMPLE.com/early#later"),
                ]
            )
            db.add_all(
                [
                    current_link_row(1, 1, "https://example.com/apply"),
                    current_link_row(2, 1, "https://example.com/tie"),
                    current_link_row(3, 1, "https://example.com/early"),
                ]
            )
            await db.commit()

            old_result = await service.generate_current_week(db, user_id=7, now=old_now)
            assert old_result["added_links"] == 1
            current_result = await generate(db)
            assert current_result["added_links"] == 2

            links = list((await db.exec(select(WeeklyReportLinks))).all())
            assert {link.change_id for link in links} == {1, 9, 12}
            # The current duplicate and later/tie-losing rows never earn another inclusion.
            assert all(link.change_id not in {2, 10, 11} for link in links)
            apply_links = [link for link in links if bytes(link.normalized_url) == b"https://example.com/apply"]
            assert len(apply_links) == 1
            assert apply_links[0].detected_at == old_now

            await generate(db)
            assert len(list((await db.exec(select(WeeklyReportLinks))).all())) == 3

    asyncio.run(run())


def test_generation_includes_weekly_and_manual_added_only_and_groups_case_distinct_links():
    async def run():
        async with db_session() as db:
            db.add(school_row(1))
            db.add(run_row(1))
            db.add_all(
                [
                    change_row(1, 1, "https://example.com/FormA", source="weekly"),
                    change_row(
                        2,
                        1,
                        "https://example.com/forma",
                        detected_at=datetime(2026, 11, 29, 23, 59, 59),
                        source="manual",
                    ),
                    change_row(3, 1, "https://example.com/removed", change_type="removed"),
                    change_row(4, 1, "https://example.com/changed", change_type="text_changed", source="manual"),
                    change_row(5, 1, "https://example.com/next-week", detected_at=WEEK_END),
                ]
            )
            db.add_all(
                [
                    current_link_row(1, 1, "https://example.com/FormA"),
                    current_link_row(2, 1, "https://example.com/forma"),
                    current_link_row(3, 1, "https://example.com/removed"),
                    current_link_row(4, 1, "https://example.com/changed"),
                    current_link_row(5, 1, "https://example.com/next-week"),
                ]
            )
            await db.commit()

            result = await generate(db)
            assert result["created_reports"] == 1
            assert result["added_links"] == 2
            assert result["skipped"] == []
            reports = list((await db.exec(select(WeeklyReports))).all())
            schools = list((await db.exec(select(WeeklyReportSchools))).all())
            links = list((await db.exec(select(WeeklyReportLinks).order_by(col(WeeklyReportLinks.id)))).all())
            assert len(reports) == 1
            assert reports[0].title == "九龍城區中学｜本周新收录的插班相关信息"
            assert len(schools) == 1
            assert [link.change_id for link in links] == [1, 2]
            assert {link.report_school_id for link in links} == {schools[0].id}
            assert {bytes(link.normalized_url) for link in links} == {
                b"https://example.com/FormA",
                b"https://example.com/forma",
            }

    asyncio.run(run())


def test_generation_splits_same_district_into_independent_stage_reports():
    async def run():
        async with db_session() as db:
            db.add_all(
                [
                    school_row(1, name="示例中學", stage="secondary"),
                    school_row(2, name="示例小學", stage="primary"),
                    run_row(1),
                    change_row(1, 1, "https://example.com/secondary"),
                    change_row(2, 2, "https://example.com/primary"),
                    current_link_row(1, 1, "https://example.com/secondary"),
                    current_link_row(2, 2, "https://example.com/primary"),
                ]
            )
            await db.commit()

            result = await generate(db)
            assert result["created_reports"] == 2
            assert result["added_links"] == 2
            reports = list((await db.exec(select(WeeklyReports))).all())
            assert len(reports) == 2
            by_stage = {report.stage: report for report in reports}
            assert set(by_stage) == {"secondary", "primary"}
            assert by_stage["secondary"].title == "九龍城區中学｜本周新收录的插班相关信息"
            assert by_stage["primary"].title == "九龍城區小学｜本周新收录的插班相关信息"

            snapshots = list((await db.exec(select(WeeklyReportSchools))).all())
            assert len(snapshots) == 2
            for snapshot in snapshots:
                parent = next(report for report in reports if report.id == snapshot.report_id)
                assert snapshot.stage == parent.stage
                assert snapshot.school_id == (1 if parent.stage == "secondary" else 2)

            repeated = await generate(db)
            assert repeated["created_reports"] == 0
            assert repeated["added_links"] == 0
            assert len(list((await db.exec(select(WeeklyReports))).all())) == 2
            assert len(list((await db.exec(select(WeeklyReportLinks))).all())) == 2

    asyncio.run(run())


def test_generation_skips_missing_current_link_and_invalid_school_dimensions():
    async def run():
        async with db_session() as db:
            db.add_all(
                [
                    school_row(1, name="有效學校"),
                    school_row(2, name="無地區學校", district=None),
                    school_row(3, name="無效學段", stage="kindergarten"),
                    run_row(1),
                ]
            )
            db.add_all(
                [
                    change_row(1, 1, "https://example.com/valid"),
                    change_row(2, 1, "https://example.com/missing-current"),
                    change_row(3, 999, "https://example.com/missing-school"),
                    change_row(4, 2, "https://example.com/missing-district"),
                    change_row(5, 3, "https://example.com/invalid-stage"),
                ]
            )
            db.add_all(
                [
                    current_link_row(1, 1, "https://example.com/valid"),
                    current_link_row(3, 999, "https://example.com/missing-school"),
                    current_link_row(4, 2, "https://example.com/missing-district"),
                    current_link_row(5, 3, "https://example.com/invalid-stage"),
                ]
            )
            await db.commit()

            result = await generate(db)
            assert result["created_reports"] == 1
            assert result["added_links"] == 1
            assert result["skipped"] == [
                {"change_id": 2, "reason": "链接已不在当前插班链接表中"},
                {"change_id": 3, "reason": "学校主数据不存在"},
                {"change_id": 4, "reason": "学校地区为空"},
                {"change_id": 5, "reason": "学校学段无效"},
            ]
            assert len(list((await db.exec(select(WeeklyReports))).all())) == 1
            assert len(list((await db.exec(select(WeeklyReportSchools))).all())) == 1
            links = list((await db.exec(select(WeeklyReportLinks))).all())
            assert len(links) == 1 and links[0].change_id == 1

    asyncio.run(run())


def test_regeneration_preserves_edits_and_exclusions_syncs_source_and_ignores_published():
    async def run():
        async with db_session() as db:
            db.add_all(
                [
                    school_row(1, name="草稿學校", district="九龍城區"),
                    school_row(2, name="已發佈學校", district="中西區"),
                    run_row(1),
                    change_row(1, 1, "https://example.com/draft"),
                    change_row(2, 2, "https://example.com/published"),
                    current_link_row(1, 1, "https://example.com/draft"),
                    current_link_row(2, 2, "https://example.com/published"),
                ]
            )
            await db.commit()
            await generate(db)

            reports = list((await db.exec(select(WeeklyReports))).all())
            draft = next(report for report in reports if report.source_district == "九龍城區")
            published = next(report for report in reports if report.source_district == "中西區")
            draft.title = "編輯後標題"
            draft.period_label = "編輯後周期"
            draft.district_name = "編輯後地區"
            published.status = "published"
            published.first_published_at = NOW - timedelta(days=1)
            published.content_modified_at = NOW - timedelta(days=1)
            published.title = "已發佈標題"

            snapshots = list((await db.exec(select(WeeklyReportSchools))).all())
            draft_school = next(row for row in snapshots if row.report_id == draft.id)
            published_school = next(row for row in snapshots if row.report_id == published.id)
            draft_school.school_name = "編輯後校名"
            published_school.school_name = "已發佈校名"
            links = list((await db.exec(select(WeeklyReportLinks))).all())
            draft_link = next(link for link in links if link.change_id == 1)
            published_link = next(link for link in links if link.change_id == 2)
            draft_link.link_name = "編輯後鏈接名"
            draft_link.is_excluded = True
            published_link.link_name = "已發佈鏈接名"
            await db.commit()
            published_before = await service.get_admin_report(db, published.id)

            for link_id in (1, 2):
                current = await db.get(AdmissionLinks, link_id)
                await db.delete(current)
            await db.commit()
            removed = await generate(db)
            assert removed["removed_links"] == 1
            assert removed["preserved_exclusions"] == 1

            draft_after_removal = await service.get_admin_report(db, draft.id)
            assert draft_after_removal["title"] == "編輯後標題"
            assert draft_after_removal["period_label"] == "編輯後周期"
            assert draft_after_removal["district_name"] == "編輯後地區"
            assert draft_after_removal["schools"][0]["school_name"] == "編輯後校名"
            edited_link = draft_after_removal["schools"][0]["links"][0]
            assert edited_link["link_name"] == "編輯後鏈接名"
            assert edited_link["is_excluded"] is True
            assert edited_link["source_present"] is False
            assert await service.get_admin_report(db, published.id) == published_before

            # Restoring only the draft source restores its flag; the published snapshot stays untouched.
            db.add(current_link_row(11, 1, "https://example.com/draft"))
            await db.commit()
            await generate(db)
            restored = await service.get_admin_report(db, draft.id)
            restored_link = restored["schools"][0]["links"][0]
            assert restored["title"] == "編輯後標題"
            assert restored["period_label"] == "編輯後周期"
            assert restored["district_name"] == "編輯後地區"
            assert restored["schools"][0]["school_name"] == "編輯後校名"
            assert restored_link["link_name"] == "編輯後鏈接名"
            assert restored_link["is_excluded"] is True
            assert restored_link["source_present"] is True
            assert await service.get_admin_report(db, published.id) == published_before

    asyncio.run(run())


def test_stage_reports_have_independent_publication_and_deletion():
    async def run():
        async with db_session() as db:
            db.add_all(
                [
                    school_row(1, stage="secondary"),
                    school_row(2, stage="primary"),
                    run_row(1),
                    change_row(1, 1, "https://example.com/secondary"),
                    change_row(2, 2, "https://example.com/primary"),
                    current_link_row(1, 1, "https://example.com/secondary"),
                    current_link_row(2, 2, "https://example.com/primary"),
                ]
            )
            await db.commit()
            await generate(db)
            reports = list((await db.exec(select(WeeklyReports))).all())
            by_stage = {report.stage: report for report in reports}

            published = await service.publish_report(db, by_stage["secondary"].id, NOW, user_id=8)
            await service.delete_draft_report(db, by_stage["primary"].id, NOW, user_id=8)
            with pytest.raises(HTTPException) as missing:
                await service.get_admin_report(db, by_stage["primary"].id)
            assert missing.value.status_code == 404
            assert (await service.get_admin_report(db, by_stage["secondary"].id))["status"] == "published"

            regenerated = await generate(db)
            assert regenerated["created_reports"] == 1
            assert regenerated["added_links"] == 1
            assert await service.get_admin_report(db, by_stage["secondary"].id) == published
            remaining = list((await db.exec(select(WeeklyReports))).all())
            assert {report.stage for report in remaining} == {"secondary", "primary"}

    asyncio.run(run())


def test_publish_validation_rejects_blank_fields_and_requires_a_visible_link():
    async def run():
        async with db_session() as db:
            db.add(report_row(title=" ", period_label=" ", district_name=" "))
            db.add(school_snapshot_row(school_name=" "))
            db.add(link_snapshot_row(link_name=" ", is_excluded=True))
            await db.commit()

            with pytest.raises(HTTPException) as invalid:
                await service.publish_report(db, 1, NOW, user_id=8)
            assert invalid.value.status_code == 422
            for message in ("标题不能为空", "周期不能为空", "地区不能为空", "校名不能为空", "至少需要一个可见链接"):
                assert message in invalid.value.detail

            link = await db.get(WeeklyReportLinks, 1)
            link.is_excluded = False
            await db.commit()
            with pytest.raises(HTTPException) as blank_link:
                await service.publish_report(db, 1, NOW, user_id=8)
            assert blank_link.value.status_code == 422
            assert "链接 ID 1 的名称不能为空" in blank_link.value.detail

    asyncio.run(run())


def test_publish_validation_rejects_school_from_another_stage():
    async def run():
        async with db_session() as db:
            db.add(report_row(stage="primary"))
            db.add(school_snapshot_row(stage="secondary"))
            db.add(link_snapshot_row())
            await db.commit()

            with pytest.raises(HTTPException) as invalid:
                await service.publish_report(db, 1, NOW, user_id=8)
            assert invalid.value.status_code == 422
            assert "学校 ID 1 的学段与报告不一致" in invalid.value.detail
            assert (await db.get(WeeklyReports, 1)).status == "draft"

    asyncio.run(run())


def test_publish_withdraw_republish_and_direct_published_save_keep_publication_history(monkeypatch):
    clock = [NOW]
    monkeypatch.setattr(service, "hk_now", lambda: clock[0])

    async def run():
        async with db_session() as db:
            db.add(report_row())
            db.add(school_snapshot_row())
            db.add(link_snapshot_row())
            await db.commit()

            published = await service.publish_report(db, 1, NOW, user_id=8)
            assert published["status"] == "published"
            assert published["first_published_at"] == "2026-11-23T10:00:00+08:00"
            assert published["content_modified_at"] == "2026-11-23T10:00:00+08:00"
            # 完全相同的网络重试使用原版本也应幂等成功。
            repeated_publish = await service.publish_report(db, 1, NOW, user_id=8)
            assert repeated_publish["updated_at"] == published["updated_at"]

            clock[0] = NOW + timedelta(days=1)
            withdrawn = await service.withdraw_report(db, 1, datetime.fromisoformat(published["updated_at"]), user_id=9)
            assert withdrawn["status"] == "draft"
            assert withdrawn["first_published_at"] == published["first_published_at"]
            assert withdrawn["content_modified_at"] == published["content_modified_at"]
            repeated_withdraw = await service.withdraw_report(
                db, 1, datetime.fromisoformat(published["updated_at"]), user_id=9
            )
            assert repeated_withdraw["updated_at"] == withdrawn["updated_at"]

            clock[0] = NOW + timedelta(days=2)
            republished = await service.publish_report(
                db, 1, datetime.fromisoformat(withdrawn["updated_at"]), user_id=10
            )
            assert republished["status"] == "published"
            assert republished["first_published_at"] == published["first_published_at"]
            assert republished["content_modified_at"] == "2026-11-25T10:00:00+08:00"

            payload = WeeklyReportContent(**republished)
            payload.title = "直接編輯已發佈標題"
            payload.period_label = "直接編輯周期"
            payload.district_name = "直接編輯地區"
            payload.schools[0].school_name = "直接編輯校名"
            payload.schools[0].links[0].link_name = "直接編輯鏈接名"
            clock[0] = NOW + timedelta(days=3)
            saved = await service.save_report(db, 1, payload, user_id=11)
            assert saved["status"] == "published"
            assert saved["title"] == "直接編輯已發佈標題"
            assert saved["period_label"] == "直接編輯周期"
            assert saved["district_name"] == "直接編輯地區"
            assert saved["schools"][0]["school_name"] == "直接編輯校名"
            assert saved["schools"][0]["links"][0]["link_name"] == "直接編輯鏈接名"
            assert saved["first_published_at"] == published["first_published_at"]
            assert saved["content_modified_at"] == "2026-11-26T10:00:00+08:00"
            assert saved["updated_by"] == 11

    asyncio.run(run())


def test_stale_updated_at_returns_409_for_save_publish_and_withdraw():
    async def run():
        async with db_session() as db:
            db.add(report_row())
            db.add(school_snapshot_row())
            db.add(link_snapshot_row())
            await db.commit()
            detail = await service.get_admin_report(db, 1)
            payload = WeeklyReportContent(**detail)
            stale = NOW - timedelta(microseconds=1)

            payload.updated_at = stale
            with pytest.raises(HTTPException) as save_conflict:
                await service.save_report(db, 1, payload, user_id=8)
            with pytest.raises(HTTPException) as publish_conflict:
                await service.publish_report(db, 1, stale, user_id=8)
            await service.publish_report(db, 1, NOW, user_id=8)
            with pytest.raises(HTTPException) as withdraw_conflict:
                await service.withdraw_report(db, 1, stale, user_id=8)
            assert save_conflict.value.status_code == 409
            assert publish_conflict.value.status_code == 409
            assert withdraw_conflict.value.status_code == 409

    asyncio.run(run())


def test_generation_commit_failure_rolls_back_report_school_and_link_rows():
    async def run():
        async with db_session() as db:
            db.add(school_row(1))
            db.add(run_row(1))
            db.add(change_row(1, 1, "https://example.com/apply"))
            db.add(current_link_row(1, 1, "https://example.com/apply"))
            await db.commit()

            original_commit = db.commit

            async def failing_commit():
                raise RuntimeError("simulated weekly report commit failure")

            db.commit = failing_commit
            with pytest.raises(RuntimeError, match="simulated weekly report commit failure"):
                await generate(db)
            db.commit = original_commit

            assert list((await db.exec(select(WeeklyReports))).all()) == []
            assert list((await db.exec(select(WeeklyReportSchools))).all()) == []
            assert list((await db.exec(select(WeeklyReportLinks))).all()) == []

    asyncio.run(run())


def test_regeneration_moves_school_between_same_week_draft_districts():
    async def run():
        async with db_session() as db:
            db.add(school_row(1, district="舊區"))
            db.add(run_row(1))
            db.add(change_row(1, 1, "https://example.com/apply"))
            db.add(current_link_row(1, 1, "https://example.com/apply"))
            await db.commit()
            await generate(db)

            school = await db.get(Schools, 1)
            school.district = "新區"
            await db.commit()
            result = await generate(db)
            assert result["created_reports"] == 1

            reports = list((await db.exec(select(WeeklyReports))).all())
            assert len(reports) == 2
            old_detail = await service.get_admin_report(db, 1)
            new_detail = await service.get_admin_report(db, 2)
            assert old_detail["schools"] == []
            assert new_detail["source_district"] == "新區"
            assert len(new_detail["schools"]) == 1
            assert len(new_detail["schools"][0]["links"]) == 1
            assert new_detail["schools"][0]["links"][0]["change_id"] == 1

    asyncio.run(run())


def test_regeneration_moves_existing_link_when_district_and_stage_change():
    async def run():
        async with db_session() as db:
            db.add(school_row(1, district="舊區", stage="primary"))
            db.add(run_row(1))
            db.add(change_row(1, 1, "https://example.com/apply"))
            db.add(current_link_row(1, 1, "https://example.com/apply"))
            await db.commit()
            await generate(db)

            link = await db.get(WeeklyReportLinks, 1)
            link.link_name = "編輯後鏈接名"
            link.is_excluded = True
            school = await db.get(Schools, 1)
            school.district = "新區"
            school.stage = "secondary"
            await db.commit()

            result = await service.generate_current_week(db, user_id=7, now=NOW, only_school_ids={1})
            assert result["created_reports"] == 1
            assert result["added_links"] == 0
            assert (await service.get_admin_report(db, 1))["schools"] == []

            new_report = (
                await db.exec(
                    select(WeeklyReports).where(
                        WeeklyReports.source_district == "新區", WeeklyReports.stage == "secondary"
                    )
                )
            ).one()
            new_detail = await service.get_admin_report(db, new_report.id)
            assert len(new_detail["schools"]) == 1
            assert new_detail["schools"][0]["stage"] == "secondary"
            moved_link = new_detail["schools"][0]["links"][0]
            assert moved_link["id"] == 1
            assert moved_link["change_id"] == 1
            assert moved_link["link_name"] == "編輯後鏈接名"
            assert moved_link["is_excluded"] is True

    asyncio.run(run())


def test_delete_removes_only_never_published_draft_and_allows_regeneration():
    async def run():
        async with db_session() as db:
            db.add(school_row(1))
            db.add(run_row(1))
            db.add(change_row(1, 1, "https://example.com/apply"))
            db.add(current_link_row(1, 1, "https://example.com/apply"))
            await db.commit()
            await generate(db)

            deleted = await service.delete_draft_report(db, 1, NOW, user_id=8)
            assert deleted == {"id": 1, "deleted": True, "deleted_by": 8}
            assert list((await db.exec(select(WeeklyReports))).all()) == []
            assert list((await db.exec(select(WeeklyReportSchools))).all()) == []
            assert list((await db.exec(select(WeeklyReportLinks))).all()) == []

            regenerated = await generate(db)
            assert regenerated["created_reports"] == 1
            assert regenerated["added_links"] == 1
            regenerated_report = (await db.exec(select(WeeklyReports))).one()
            assert regenerated_report.id is not None
            regenerated_id = regenerated_report.id
            published = await service.publish_report(db, regenerated_id, NOW, user_id=8)
            with pytest.raises(HTTPException) as published_delete:
                await service.delete_draft_report(
                    db, regenerated_id, datetime.fromisoformat(published["updated_at"]), user_id=8
                )
            assert published_delete.value.status_code == 409
            assert (await service.get_admin_report(db, regenerated_id))["status"] == "published"

    asyncio.run(run())


def test_generation_school_scope_does_not_touch_other_districts():
    async def run():
        async with db_session() as db:
            db.add_all([school_row(1, district="九龍城區"), school_row(2, district="中西區"), run_row(1)])
            db.add_all(
                [
                    change_row(1, 1, "https://example.com/one"),
                    change_row(2, 2, "https://example.com/two"),
                    current_link_row(1, 1, "https://example.com/one"),
                    current_link_row(2, 2, "https://example.com/two"),
                ]
            )
            await db.commit()
            await generate(db)
            other_before = await service.get_admin_report(db, 2)

            db.add_all(
                [
                    change_row(3, 1, "https://example.com/one-new"),
                    change_row(4, 2, "https://example.com/two-new"),
                    current_link_row(3, 1, "https://example.com/one-new"),
                    current_link_row(4, 2, "https://example.com/two-new"),
                ]
            )
            await db.commit()
            result = await service.generate_current_week(db, user_id=7, now=NOW, only_school_ids={1})
            assert result["added_links"] == 1
            assert await service.get_admin_report(db, 2) == other_before
            assert len((await service.get_admin_report(db, 1))["schools"][0]["links"]) == 2

    asyncio.run(run())


def test_generation_school_scope_preserves_unselected_sibling_stage_links():
    async def run():
        async with db_session() as db:
            db.add_all(
                [
                    school_row(1, stage="secondary"),
                    school_row(2, stage="primary"),
                    run_row(1),
                    change_row(1, 1, "https://example.com/secondary"),
                    change_row(2, 2, "https://example.com/primary"),
                    current_link_row(1, 1, "https://example.com/secondary"),
                    current_link_row(2, 2, "https://example.com/primary"),
                ]
            )
            await db.commit()
            await generate(db)
            reports = list((await db.exec(select(WeeklyReports))).all())
            by_stage = {report.stage: report for report in reports}
            primary_before = await service.get_admin_report(db, by_stage["primary"].id)

            for link_id in (1, 2):
                current = await db.get(AdmissionLinks, link_id)
                await db.delete(current)
            await db.commit()
            result = await service.generate_current_week(db, user_id=7, now=NOW, only_school_ids={1})

            assert result["removed_links"] == 1
            secondary = await service.get_admin_report(db, by_stage["secondary"].id)
            assert secondary["schools"][0]["links"][0]["source_present"] is False
            assert await service.get_admin_report(db, by_stage["primary"].id) == primary_before

    asyncio.run(run())


@pytest.mark.parametrize(
    ("start_date", "end_date", "expected_weeks"),
    [
        (None, None, ["2026-11-23"]),
        (date(2026, 11, 25), None, ["2026-11-23"]),
        (None, date(2026, 11, 29), ["2026-11-23"]),
        (
            date(2026, 11, 22),
            date(2026, 12, 3),
            ["2026-11-16", "2026-11-23", "2026-11-30"],
        ),
    ],
    ids=["default-current-week", "start-only", "end-only", "multiple-ordered-weeks"],
)
def test_generation_range_normalizes_to_mondays_and_forwards_scope(monkeypatch, start_date, end_date, expected_weeks):
    operation_now = datetime(2026, 11, 26, 15, 30)
    calls = []

    async def fake_generate(db, user_id, now, only_school_ids, target_week_start):
        calls.append((user_id, now, only_school_ids, target_week_start))
        return {"week_start": target_week_start.isoformat()}

    monkeypatch.setattr(service, "generate_current_week", fake_generate)

    async def run():
        async with db_session() as db:
            result = await service.generate_weeks_in_range(
                db,
                user_id=7,
                start_date=start_date,
                end_date=end_date,
                now=operation_now,
                only_school_ids={1, 3},
            )
            assert result == {
                "items": [{"week_start": week} for week in expected_weeks],
                "week_count": len(expected_weeks),
            }

    asyncio.run(run())
    assert calls == [(7, operation_now, {1, 3}, date.fromisoformat(week)) for week in expected_weeks]


@pytest.mark.parametrize(
    ("start_date", "end_date", "message"),
    [
        (date(2026, 11, 30), date(2026, 11, 29), "结束日期不能早于开始日期"),
        (date(2025, 11, 17), date(2026, 11, 23), "一次最多生成 53 个自然周"),
    ],
    ids=["reversed", "more-than-53-weeks"],
)
def test_generation_range_rejects_reversed_and_oversized_ranges(monkeypatch, start_date, end_date, message):
    async def generate_must_not_run(*args, **kwargs):
        raise AssertionError("validation must finish before generating any week")

    monkeypatch.setattr(service, "generate_current_week", generate_must_not_run)

    async def run():
        async with db_session() as db:
            with pytest.raises(HTTPException) as invalid:
                await service.generate_weeks_in_range(db, user_id=7, start_date=start_date, end_date=end_date, now=NOW)
            assert invalid.value.status_code == 422
            assert message in invalid.value.detail

    asyncio.run(run())


def test_range_generation_uses_each_weeks_success_run_and_actual_generation_time():
    first_week = date(2026, 11, 9)
    second_week = date(2026, 11, 16)
    operation_now = datetime(2026, 11, 23, 15, 45)

    async def run():
        async with db_session() as db:
            db.add(school_row(1))
            db.add_all(
                [
                    run_row(
                        101,
                        started_at=datetime(2026, 11, 9, 9),
                        finished_at=datetime(2026, 11, 9, 9, 30),
                    ),
                    run_row(
                        102,
                        started_at=datetime(2026, 11, 16, 10),
                        finished_at=datetime(2026, 11, 16, 10, 30),
                    ),
                    change_row(101, 1, "https://example.com/first", detected_at=datetime(2026, 11, 10)),
                    change_row(102, 1, "https://example.com/second", detected_at=datetime(2026, 11, 17)),
                    current_link_row(101, 1, "https://example.com/first"),
                    current_link_row(102, 1, "https://example.com/second"),
                ]
            )
            await db.commit()

            result = await service.generate_weeks_in_range(
                db,
                user_id=7,
                start_date=date(2026, 11, 12),
                end_date=date(2026, 11, 18),
                now=operation_now,
            )
            assert [(item["week_start"], item["source_run_id"]) for item in result["items"]] == [
                ("2026-11-09", 101),
                ("2026-11-16", 102),
            ]
            assert result["week_count"] == 2

            reports = list((await db.exec(select(WeeklyReports).order_by(col(WeeklyReports.week_start)))).all())
            assert [report.week_start for report in reports] == [first_week, second_week]
            assert [report.source_run_id for report in reports] == [101, 102]
            assert [report.generated_at for report in reports] == [operation_now, operation_now]
            links = list((await db.exec(select(WeeklyReportLinks).order_by(col(WeeklyReportLinks.id)))).all())
            assert [link.change_id for link in links] == [101, 102]

    asyncio.run(run())


def test_range_generation_stops_after_later_failure_and_preserves_committed_weeks():
    async def run():
        async with db_session() as db:
            db.add(school_row(1))
            db.add_all(
                [
                    run_row(
                        11,
                        started_at=datetime(2026, 11, 9, 9),
                        finished_at=datetime(2026, 11, 9, 9, 30),
                    ),
                    run_row(
                        13,
                        started_at=datetime(2026, 11, 23, 9),
                        finished_at=datetime(2026, 11, 23, 9, 30),
                    ),
                    change_row(1, 1, "https://example.com/first", detected_at=datetime(2026, 11, 10)),
                    change_row(3, 1, "https://example.com/third", detected_at=datetime(2026, 11, 24)),
                    current_link_row(1, 1, "https://example.com/first"),
                    current_link_row(3, 1, "https://example.com/third"),
                ]
            )
            await db.commit()

            with pytest.raises(HTTPException) as failure:
                await service.generate_weeks_in_range(
                    db,
                    user_id=7,
                    start_date=date(2026, 11, 9),
                    end_date=date(2026, 11, 23),
                    now=datetime(2026, 11, 30, 10),
                )
            assert failure.value.status_code == 409
            assert "2026-11-16 生成失败（此前已完成 1 周）" in failure.value.detail

            reports = list((await db.exec(select(WeeklyReports))).all())
            assert [(report.week_start, report.source_run_id) for report in reports] == [(date(2026, 11, 9), 11)]
            links = list((await db.exec(select(WeeklyReportLinks))).all())
            assert [link.change_id for link in links] == [1]

    asyncio.run(run())


async def seed_two_drafts(db: AsyncSession, second_status: str = "draft", second_first_published_at=None) -> None:
    second = report_row(2, source_district="中西區", status=second_status)
    second.first_published_at = second_first_published_at
    db.add_all([report_row(1), second])
    db.add_all(
        [
            school_snapshot_row(1, report_id=1, school_id=1),
            school_snapshot_row(2, report_id=2, school_id=2),
            link_snapshot_row(1, report_school_id=1, school_id=1, change_id=1, url="https://example.com/one"),
            link_snapshot_row(2, report_school_id=2, school_id=2, change_id=2, url="https://example.com/two"),
        ]
    )
    await db.commit()


def bulk_delete_items() -> list[WeeklyReportDeleteItem]:
    return [WeeklyReportDeleteItem(id=report_id, updated_at=NOW) for report_id in (1, 2)]


def test_bulk_delete_removes_multiple_drafts_child_first_and_returns_sorted_ids():
    async def run():
        async with db_session() as db:
            await seed_two_drafts(db)
            deleted_types = []
            original_delete = db.delete

            async def recording_delete(row):
                deleted_types.append(type(row).__name__)
                await original_delete(row)

            original_commit = db.commit
            commit_count = 0

            async def counting_commit():
                nonlocal commit_count
                commit_count += 1
                await original_commit()

            db.delete = recording_delete
            db.commit = counting_commit
            result = await service.delete_draft_reports(db, list(reversed(bulk_delete_items())), user_id=8)

            assert result == {"deleted_ids": [1, 2], "deleted_count": 2, "deleted": True, "deleted_by": 8}
            assert commit_count == 1
            assert deleted_types == (["WeeklyReportLinks"] * 2 + ["WeeklyReportSchools"] * 2 + ["WeeklyReports"] * 2)
            assert list((await db.exec(select(WeeklyReportLinks))).all()) == []
            assert list((await db.exec(select(WeeklyReportSchools))).all()) == []
            assert list((await db.exec(select(WeeklyReports))).all()) == []

    asyncio.run(run())


@pytest.mark.parametrize(
    "scenario",
    ["missing", "stale", "published", "withdrawn"],
)
def test_bulk_delete_rejections_leave_all_report_school_and_link_rows(scenario):
    async def run():
        async with db_session() as db:
            second_status = "published" if scenario == "published" else "draft"
            first_published_at = NOW if scenario in {"published", "withdrawn"} else None
            await seed_two_drafts(db, second_status=second_status, second_first_published_at=first_published_at)
            items = bulk_delete_items()
            expected_status = 409
            if scenario == "missing":
                items[1] = WeeklyReportDeleteItem(id=999, updated_at=NOW)
                expected_status = 404
            elif scenario == "stale":
                items[1].updated_at = NOW - timedelta(microseconds=1)

            with pytest.raises(HTTPException) as rejected:
                await service.delete_draft_reports(db, items, user_id=8)
            assert rejected.value.status_code == expected_status
            assert len(list((await db.exec(select(WeeklyReports))).all())) == 2
            assert len(list((await db.exec(select(WeeklyReportSchools))).all())) == 2
            assert len(list((await db.exec(select(WeeklyReportLinks))).all())) == 2

    asyncio.run(run())


def test_bulk_delete_rejects_empty_and_duplicate_ids_before_deleting():
    async def run():
        async with db_session() as db:
            with pytest.raises(HTTPException) as empty:
                await service.delete_draft_reports(db, [], user_id=8)
            assert empty.value.status_code == 422
            assert "至少选择一份草稿" in empty.value.detail

            duplicate = WeeklyReportDeleteItem(id=1, updated_at=NOW)
            with pytest.raises(HTTPException) as repeated:
                await service.delete_draft_reports(db, [duplicate, duplicate], user_id=8)
            assert repeated.value.status_code == 422
            assert "不能重复选择同一份周报" in repeated.value.detail

    asyncio.run(run())


def test_bulk_delete_commit_failure_rolls_back_all_rows():
    async def run():
        async with db_session() as db:
            await seed_two_drafts(db)
            original_commit = db.commit

            async def failing_commit():
                raise RuntimeError("simulated bulk delete commit failure")

            db.commit = failing_commit
            with pytest.raises(RuntimeError, match="simulated bulk delete commit failure"):
                await service.delete_draft_reports(db, bulk_delete_items(), user_id=8)
            db.commit = original_commit

            assert len(list((await db.exec(select(WeeklyReports))).all())) == 2
            assert len(list((await db.exec(select(WeeklyReportSchools))).all())) == 2
            assert len(list((await db.exec(select(WeeklyReportLinks))).all())) == 2

    asyncio.run(run())
