import asyncio
import json
import re
from datetime import date, datetime, timedelta
from xml.etree import ElementTree

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.v1.endpoints import weekly_pages
from app.core.auth import get_current_user
from app.core.config import settings
from app.core.db import get_async_db
from app.core.templates import templates
from app.main import app
from app.models.users import Users
from app.models.weekly_report_links import WeeklyReportLinks
from app.models.weekly_report_schools import WeeklyReportSchools
from app.models.weekly_reports import WeeklyReports
from app.services import weekly_report_service as service

pytest.importorskip("aiosqlite")

NOW = datetime(2026, 11, 16, 12, 0)
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _report(
    report_id: int,
    *,
    week_start: date = date(2026, 11, 16),
    district: str = "九龍城區",
    stage: str = "secondary",
    status: str = "published",
    first_published_at: datetime | None = NOW,
) -> WeeklyReports:
    return WeeklyReports(
        id=report_id,
        week_start=week_start,
        source_district=district,
        stage=stage,
        source_run_id=1,
        generated_at=NOW,
        title=f"{district}{service.STAGE_LABELS[stage]}｜本周新收录的插班相关信息",
        period_label="2026-11-16 至 2026-11-22",
        district_name=district,
        status=status,
        first_published_at=first_published_at,
        content_modified_at=first_published_at,
        created_by=1,
        updated_by=1,
        created_at=NOW,
        updated_at=NOW,
    )


def _public_report() -> dict:
    return {
        "id": 7,
        "title": "九龍城區中学｜本周新收录的插班相关信息",
        "period_label": "2026-11-16 至 2026-11-22",
        "district_name": "九龍城區",
        "stage": "secondary",
        "stage_label": "中学",
        "first_published_at": "2026-11-16T12:00:00+08:00",
        "content_modified_at": "2026-11-17T09:30:00+08:00",
        "schools": [
            {
                "id": 71,
                "school_id": 1,
                "name": "示例中學",
                "stage": "secondary",
                "links": [{"id": 711, "name": "中一插班申请", "url": "https://example.com/apply"}],
            }
        ],
    }


def _week_page(page: int = 1) -> dict:
    report = _public_report()
    report.pop("schools")
    return {
        "items": [{"week_start": "2026-11-16", "week_end": "2026-11-22", "reports": [report]}],
        "page": page,
        "page_size": 10,
        "total": 1,
        "pages": 1,
    }


@pytest.fixture
def client():
    async def fake_db():
        yield object()

    app.dependency_overrides[get_async_db] = fake_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _user(username: str) -> Users:
    return Users(
        id=1,
        username=username,
        password_hash="",
        email=f"{username}@example.com",
        register_ip="",
        created_at=NOW,
        updated_at=NOW,
    )


def _sign_in_as(username: str) -> None:
    async def current_user() -> Users:
        return _user(username)

    app.dependency_overrides[get_current_user] = current_user


def _assert_admin_headers(response) -> None:
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow"


def _run_with_db(seed, run) -> None:
    async def exercise() -> None:
        engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        db = AsyncSession(engine, expire_on_commit=False)
        try:
            await seed(db)
            await run(db)
        finally:
            await db.close()
            await engine.dispose()

    asyncio.run(exercise())


def test_public_service_visibility_detail_filtering_and_week_pagination():
    async def seed(db: AsyncSession) -> None:
        first_week = date(2026, 1, 5)
        for index in range(12):
            published_at = datetime(2026, 1, 10) + timedelta(days=7 * index)
            db.add(
                _report(
                    index + 1,
                    week_start=first_week + timedelta(days=7 * index),
                    district=f"地區{index:02d}",
                    first_published_at=published_at,
                )
            )
        latest_week = first_week + timedelta(days=77)
        db.add(
            _report(
                101,
                week_start=first_week,
                district="地區00",
                stage="primary",
                first_published_at=datetime(2026, 1, 10),
            )
        )
        db.add(_report(100, week_start=latest_week, district="另一地區", first_published_at=datetime(2026, 4, 1)))
        db.add(
            _report(
                200,
                week_start=latest_week + timedelta(days=7),
                district="草稿區",
                status="draft",
                first_published_at=None,
            )
        )
        db.add(
            _report(
                201,
                week_start=latest_week + timedelta(days=14),
                district="撤回區",
                status="draft",
                first_published_at=datetime(2026, 5, 1),
            )
        )
        db.add_all(
            [
                WeeklyReportSchools(
                    id=11,
                    report_id=1,
                    school_id=1,
                    school_name="有可见链接的学校",
                    stage="secondary",
                    sort_order=0,
                    created_at=NOW,
                    updated_at=NOW,
                ),
                WeeklyReportSchools(
                    id=12,
                    report_id=101,
                    school_id=2,
                    school_name="小学学校",
                    stage="primary",
                    sort_order=1,
                    created_at=NOW,
                    updated_at=NOW,
                ),
            ]
        )
        for link_id, school_row_id, excluded, present in (
            (111, 11, False, True),
            (112, 11, True, True),
            (113, 11, False, False),
            (121, 12, False, True),
        ):
            db.add(
                WeeklyReportLinks(
                    id=link_id,
                    report_school_id=school_row_id,
                    school_id=1 if school_row_id == 11 else 2,
                    change_id=link_id,
                    url=f"https://example.com/{link_id}",
                    normalized_url=f"https://example.com/{link_id}".encode(),
                    link_name=f"链接{link_id}",
                    detected_at=NOW,
                    is_excluded=excluded,
                    source_present=present,
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        await db.commit()

    async def run(db: AsyncSession) -> None:
        first = await service.list_public_weeks(db, page=1)
        assert first["total"] == 12
        assert first["pages"] == 2
        assert first["page_size"] == 10
        assert len(first["items"]) == 10
        assert first["items"][0]["week_start"] == "2026-03-23"
        assert first["items"][0]["week_end"] == "2026-03-29"
        assert {item["id"] for item in first["items"][0]["reports"]} == {12, 100}

        second = await service.list_public_weeks(db, page=2)
        assert [week["week_start"] for week in second["items"]] == ["2026-01-12", "2026-01-05"]
        assert [(report["id"], report["stage"], report["stage_label"]) for report in second["items"][1]["reports"]] == [
            (1, "secondary", "中学"),
            (101, "primary", "小学"),
        ]
        with pytest.raises(HTTPException) as missing_page:
            await service.list_public_weeks(db, page=3)
        assert missing_page.value.status_code == 404

        latest = await service.latest_public_reports(db, limit=2)
        assert [item["id"] for item in latest["items"]] == [100, 12]
        assert all(item["id"] not in (200, 201) for item in latest["items"])

        detail = await service.get_public_report(db, 1)
        assert detail is not None
        assert [school["id"] for school in detail["schools"]] == [11]
        assert [link["id"] for link in detail["schools"][0]["links"]] == [111]
        primary_detail = await service.get_public_report(db, 101)
        assert primary_detail is not None
        assert primary_detail["stage_label"] == "小学"
        assert [school["id"] for school in primary_detail["schools"]] == [12]
        assert [link["id"] for link in primary_detail["schools"][0]["links"]] == [121]

        primary_only = await service.list_public_weeks(db, stage="primary")
        assert primary_only["total"] == 1
        assert primary_only["pages"] == 1
        assert [week["week_start"] for week in primary_only["items"]] == ["2026-01-05"]
        assert [report["id"] for report in primary_only["items"][0]["reports"]] == [101]
        with pytest.raises(HTTPException) as filtered_missing_page:
            await service.list_public_weeks(db, page=2, stage="primary")
        assert filtered_missing_page.value.status_code == 404

        district_only = await service.list_public_weeks(db, district="地區00")
        assert district_only["total"] == 1
        assert {report["id"] for report in district_only["items"][0]["reports"]} == {1, 101}
        district_primary = await service.list_public_weeks(db, district="地區00", stage="primary")
        assert [report["id"] for report in district_primary["items"][0]["reports"]] == [101]
        unknown_district = await service.list_public_weeks(db, district="不存在地區")
        assert unknown_district["total"] == 0 and unknown_district["items"] == []
        district_options = await service.list_public_districts(db)
        assert "地區00" in district_options and "另一地區" in district_options
        assert "草稿區" not in district_options and "撤回區" not in district_options
        week_choices = await service.list_public_week_choices(db)
        assert len(week_choices) == 12
        assert week_choices[0] == date(2026, 3, 23) and week_choices[-1] == date(2026, 1, 5)

        for single_date in (date(2026, 3, 25), date(2026, 3, 29)):
            overlapping = await service.list_public_weeks(db, start_date=single_date, end_date=single_date)
            assert overlapping["total"] == 1
            assert overlapping["items"][0]["week_start"] == "2026-03-23"
            assert {report["id"] for report in overlapping["items"][0]["reports"]} == {12, 100}

        cross_week = await service.list_public_weeks(db, start_date=date(2026, 1, 7), end_date=date(2026, 1, 12))
        assert cross_week["total"] == 2
        assert [week["week_start"] for week in cross_week["items"]] == ["2026-01-12", "2026-01-05"]
        empty = await service.list_public_weeks(db, start_date=date(2026, 3, 30), end_date=date(2026, 3, 30))
        assert empty == {"items": [], "page": 1, "page_size": 10, "total": 0, "pages": 0}
        with pytest.raises(HTTPException) as reversed_range:
            await service.list_public_weeks(db, start_date=date(2026, 1, 12), end_date=date(2026, 1, 5))
        assert reversed_range.value.status_code == 422
        with pytest.raises(HTTPException) as invalid_stage:
            await service.list_public_weeks(db, stage="kindergarten")
        assert invalid_stage.value.status_code == 422

        # 未发布、发布后撤回（draft 但保留首次发布时间）以及未知 ID 均不可公开读取。
        for report_id in (200, 201, 999999):
            assert await service.get_public_report(db, report_id) is None

    _run_with_db(seed, run)


def test_public_index_and_latest_api(client, monkeypatch):
    async def weeks(db, page, start_date, end_date, stage, district):
        assert page == 2
        assert start_date is None and end_date is None and stage == ""
        return _week_page(page=2)

    async def latest(db, limit):
        return {"items": [{"id": limit}]}

    monkeypatch.setattr(service, "list_public_weeks", weeks)
    monkeypatch.setattr(service, "latest_public_reports", latest)

    index = client.get("/api/v1/weekly?page=2")
    assert index.status_code == 200
    assert index.json()["data"]["page"] == 2
    for limit in (1, 2):
        response = client.get(f"/api/v1/weekly/latest?limit={limit}")
        assert response.status_code == 200
        assert response.json()["data"]["items"] == [{"id": limit}]


@pytest.mark.parametrize("path", ["/weekly", "/api/v1/weekly"])
def test_public_filter_parameters_and_blank_controls_are_shared(client, monkeypatch, path):
    calls = []

    async def weeks(db, page, start_date, end_date, stage, district):
        calls.append((page, start_date, end_date, stage, district))
        return _week_page(page=page)

    async def districts(db):
        return ["九龍城區"]

    async def week_choices(db):
        return [date(2026, 11, 16)]

    monkeypatch.setattr(service, "list_public_weeks", weeks)
    monkeypatch.setattr(service, "list_public_districts", districts)
    monkeypatch.setattr(service, "list_public_week_choices", week_choices)
    monkeypatch.setattr(service, "hk_now", lambda: NOW)
    filtered = client.get(f"{path}?start_date=2026-11-18&end_date=2026-11-25&district=九龍城區&stage=primary")
    blank = client.get(f"{path}?start_date=&end_date=&district=&stage=")

    assert filtered.status_code == 200
    assert blank.status_code == 200
    expected_blank = (
        (1, None, None, "", "")
        if path == "/api/v1/weekly"
        else (
            1,
            date(2026, 10, 26),
            date(2026, 11, 22),
            "",
            "",
        )
    )
    assert calls == [
        (1, date(2026, 11, 18), date(2026, 11, 25), "primary", "九龍城區"),
        expected_blank,
    ]


@pytest.mark.parametrize("path", ["/weekly", "/api/v1/weekly"])
@pytest.mark.parametrize(
    "query",
    [
        "start_date=not-a-date",
        "end_date=2026-02-30",
        "stage=kindergarten",
        "district=" + "a" * 51,
        "start_date=2026-11-20&end_date=2026-11-16",
    ],
)
def test_public_filter_validation_returns_422(client, path, query):
    response = client.get(f"{path}?{query}")
    assert response.status_code == 422
    assert response.json()["errCode"] == 422


@pytest.mark.parametrize("limit", ["0", "3", "not-a-number"])
def test_latest_limit_validation(client, limit):
    response = client.get(f"/api/v1/weekly/latest?limit={limit}")
    assert response.status_code == 422
    assert response.json()["errCode"] == 422


def test_latest_route_takes_precedence_over_numeric_detail(client, monkeypatch):
    async def latest(db, limit):
        return {"items": [], "limit": limit}

    async def detail_must_not_run(*args):
        raise AssertionError("latest must not be dispatched to the report detail route")

    monkeypatch.setattr(service, "latest_public_reports", latest)
    monkeypatch.setattr(service, "get_public_report", detail_must_not_run)
    response = client.get("/api/v1/weekly/latest")
    assert response.status_code == 200
    assert response.json()["data"]["limit"] == 2


def test_public_html_index_and_detail(client, monkeypatch):
    async def weeks(db, page, start_date, end_date, stage, district):
        return _week_page(page)

    async def detail(db, report_id):
        assert report_id == 7
        return _public_report()

    async def districts(db):
        return ["九龍城區"]

    async def week_choices(db):
        return [date(2026, 11, 16)]

    monkeypatch.setattr(service, "list_public_weeks", weeks)
    monkeypatch.setattr(service, "list_public_districts", districts)
    monkeypatch.setattr(service, "list_public_week_choices", week_choices)
    monkeypatch.setattr(service, "get_public_report", detail)

    index = client.get("/weekly")
    assert index.status_code == 200
    assert "插班申请动态" in index.text
    assert "插班申请地区周报" not in index.text
    assert "所属周" not in index.text
    assert 'datetime="2026-11-16"' in index.text
    assert 'datetime="2026-11-22"' in index.text
    assert '<span class="badge">中学</span>' in index.text
    assert '<link rel="canonical" href="https://school.ddup.app/weekly">' in index.text

    response = client.get("/weekly/7")
    assert response.status_code == 200
    assert '<a class="back-to-list" href="/weekly">' in response.text
    assert "返回动态列表" in response.text
    assert "示例中學" in response.text
    assert 'data-school-id="1"' in response.text
    assert "收藏这所学校" in response.text
    assert '<script src="/static/js/auth.js"></script>' in response.text
    assert "学段：中学" in response.text
    assert "小学" not in response.text
    assert '<link rel="canonical" href="https://school.ddup.app/weekly/7">' in response.text
    match = re.search(r'<script type="application/ld\+json">(.*?)</script>', response.text, re.DOTALL)
    assert match is not None
    json_ld = json.loads(match.group(1))
    assert json_ld["@type"] == "CollectionPage"
    assert json_ld["headline"] == _public_report()["title"]
    assert "九龍城區中学" in json_ld["description"]
    assert json_ld["datePublished"] == "2026-11-16T12:00:00+08:00"
    assert json_ld["dateModified"] == "2026-11-17T09:30:00+08:00"
    assert json_ld["mainEntityOfPage"] == "https://school.ddup.app/weekly/7"


def test_public_detail_counts_pv_but_missing_report_and_admin_preview_do_not(client, monkeypatch):
    counted = []

    async def detail(db, report_id):
        return _public_report() if report_id == 7 else None

    async def preview(db, report_id):
        return _public_report()

    async def count(report_id, request):
        counted.append((report_id, request.url.path))

    monkeypatch.setattr(service, "get_public_report", detail)
    monkeypatch.setattr(service, "get_admin_preview", preview)
    monkeypatch.setattr(weekly_pages, "incr_weekly_pv", count)

    assert client.get("/weekly/7").status_code == 200
    assert client.get("/weekly/999999").status_code == 404

    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")
    assert client.get("/ui/admin/weekly/7/preview").status_code == 200
    assert counted == [(7, "/weekly/7")]


def test_weekly_html_filters_persist_in_form_pagination_and_seo(client, monkeypatch):
    async def weeks(db, page, start_date, end_date, stage, district):
        return _week_page(page=page) | {"total": 30, "pages": 3}

    async def districts(db):
        return ["九龍城區", "中西區"]

    async def week_choices(db):
        return [date(2026, 11, 16)]

    monkeypatch.setattr(service, "list_public_weeks", weeks)
    monkeypatch.setattr(service, "list_public_districts", districts)
    monkeypatch.setattr(service, "list_public_week_choices", week_choices)
    monkeypatch.setattr(service, "hk_now", lambda: NOW)
    filtered = client.get("/weekly?start_date=2026-11-16&end_date=2026-11-22&district=九龍城區&stage=secondary&page=2")
    assert filtered.status_code == 200
    assert '<link rel="canonical" href="https://school.ddup.app/weekly">' in filtered.text
    assert '<meta name="robots" content="noindex,follow">' in filtered.text
    assert '<option value="2026-11-16" selected>2026-11-16 至 2026-11-22</option>' in filtered.text
    assert '<option value="2026-11-22" selected>2026-11-16 至 2026-11-22</option>' in filtered.text
    assert '<details class="custom-weeks" open>' in filtered.text
    assert '<option value="九龍城區" selected>九龍城區</option>' in filtered.text
    assert '<option value="secondary" selected>中学</option>' in filtered.text
    assert 'name="page"' not in filtered.text
    assert ">筛选</button>" not in filtered.text
    assert filtered.text.count('onchange="this.form.submit()"') == 4
    first_page = (
        "/weekly?start_date=2026-11-16&amp;end_date=2026-11-22"
        "&amp;district=%E4%B9%9D%E9%BE%8D%E5%9F%8E%E5%8D%80&amp;stage=secondary"
    )
    third_page = first_page + "&amp;page=3"
    assert f'href="{first_page}"' in filtered.text
    assert f'href="{third_page}"' in filtered.text

    unfiltered = client.get("/weekly?page=2&all_time=1")
    assert '<link rel="canonical" href="https://school.ddup.app/weekly?all_time=1&amp;page=2">' in unfiltered.text
    assert '<meta name="robots" content="index,follow">' in unfiltered.text
    assert "最近 4 周" in unfiltered.text and "最近 12 周" in unfiltered.text and "近半年" in unfiltered.text
    assert 'href="/weekly?start_date=2026-10-26&amp;end_date=2026-11-22"' in unfiltered.text
    assert 'aria-current="true">全部时间</a>' in unfiltered.text

    quick = client.get("/weekly?start_date=2026-10-26&end_date=2026-11-22")
    assert 'aria-current="true">最近 4 周</a>' in quick.text
    assert '<option value="2026-10-26" selected hidden>' in quick.text
    assert '<option value="2026-11-22" selected>' in quick.text

    default = client.get("/weekly")
    assert 'aria-current="true">最近 4 周</a>' in default.text
    assert '<link rel="canonical" href="https://school.ddup.app/weekly">' in default.text
    assert '<meta name="robots" content="index,follow">' in default.text


def test_weekly_html_distinguishes_filtered_and_unfiltered_empty_states(client, monkeypatch):
    async def empty_weeks(db, page, start_date, end_date, stage, district):
        return {"items": [], "page": 1, "page_size": 10, "total": 0, "pages": 0}

    async def districts(db):
        return []

    async def week_choices(db):
        return []

    monkeypatch.setattr(service, "list_public_weeks", empty_weeks)
    monkeypatch.setattr(service, "list_public_districts", districts)
    monkeypatch.setattr(service, "list_public_week_choices", week_choices)
    filtered = client.get("/weekly?stage=primary")
    assert filtered.status_code == 200
    assert "没有符合条件的公开动态" in filtered.text
    assert '<link rel="canonical" href="https://school.ddup.app/weekly">' in filtered.text
    assert '<meta name="robots" content="noindex,follow">' in filtered.text

    unfiltered = client.get("/weekly?all_time=1")
    assert "暂无公开动态" in unfiltered.text
    assert "没有符合条件的公开动态" not in unfiltered.text


@pytest.mark.parametrize("report_id", [200, 201, 999999], ids=["draft", "withdrawn", "unknown"])
def test_unavailable_public_report_is_html_and_json_404(client, monkeypatch, report_id):
    async def unavailable(db, requested_id):
        return None

    monkeypatch.setattr(service, "get_public_report", unavailable)
    html = client.get(f"/weekly/{report_id}")
    assert html.status_code == 404
    assert "text/html" in html.headers["content-type"]
    assert "找不到这份周报" in html.text
    assert '<meta name="robots" content="noindex,nofollow">' in html.text

    api = client.get(f"/api/v1/weekly/{report_id}")
    assert api.status_code == 404
    assert api.json()["errCode"] == 404


def test_weekly_html_out_of_range_page_is_404(client, monkeypatch):
    async def missing_page(db, page, start_date, end_date, stage, district):
        raise HTTPException(status_code=404, detail="分页不存在")

    monkeypatch.setattr(service, "list_public_weeks", missing_page)
    response = client.get("/weekly?page=99")
    assert response.status_code == 404
    assert "找不到这份周报" in response.text


def test_admin_api_requires_login_and_whitelist(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    anonymous = client.get("/api/v1/admin/weekly")
    assert anonymous.status_code == 401
    _assert_admin_headers(anonymous)

    _sign_in_as("ordinary")
    forbidden = client.get("/api/v1/admin/weekly")
    assert forbidden.status_code == 403
    _assert_admin_headers(forbidden)


def test_empty_admin_whitelist_denies_even_named_user_on_api_and_preview(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "")
    _sign_in_as("editor")
    for path in ("/api/v1/admin/weekly", "/ui/admin/weekly/7/preview"):
        response = client.get(path)
        assert response.status_code == 403
        _assert_admin_headers(response)


def test_admin_success_and_error_responses_are_private_no_store(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")

    async def admin_list(db, week_start, status):
        return {"items": []}

    async def missing(db, report_id):
        raise HTTPException(status_code=404, detail="周报不存在")

    monkeypatch.setattr(service, "list_admin_reports", admin_list)
    monkeypatch.setattr(service, "get_admin_report", missing)
    monkeypatch.setattr(service, "get_admin_preview", missing)

    responses = [
        client.get("/api/v1/admin/weekly"),
        client.get("/api/v1/admin/weekly?status=invalid"),
        client.get("/api/v1/admin/weekly/999999"),
        client.get("/ui/admin/weekly/999999/preview"),
    ]
    assert [response.status_code for response in responses] == [200, 422, 404, 404]
    for response in responses:
        _assert_admin_headers(response)


@pytest.mark.parametrize(
    ("method", "path", "service_name"),
    [
        ("PUT", "/api/v1/admin/weekly/7", "save_report"),
        ("DELETE", "/api/v1/admin/weekly/7", "delete_draft_report"),
        ("POST", "/api/v1/admin/weekly/7/publish", "publish_report"),
        ("POST", "/api/v1/admin/weekly/7/withdraw", "withdraw_report"),
    ],
)
def test_stale_version_409_propagates_from_admin_actions(client, monkeypatch, method, path, service_name):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")

    async def stale(*args):
        raise HTTPException(status_code=409, detail="周报已被其他编辑更新，请刷新后重试")

    monkeypatch.setattr(service, service_name, stale)
    response = client.request(method, path, json={"updated_at": "2026-11-16T12:00:00+08:00"})
    assert response.status_code == 409
    assert response.json()["errCode"] == 409
    assert response.json()["errMsg"] == "周报已被其他编辑更新，请刷新后重试"
    _assert_admin_headers(response)


@pytest.mark.parametrize("path", ["/updates", "/updates/7", "/static/update_admin.html"])
def test_retired_public_and_management_html_is_410(client, path):
    response = client.get(path)
    assert response.status_code == 410
    assert "text/html" in response.headers["content-type"]
    assert "旧申请快讯已停止提供" in response.text
    assert '<meta name="robots" content="noindex,nofollow">' in response.text


def test_static_weekly_admin_redirects_to_private_canonical_page(client):
    response = client.get("/static/weekly_admin.html", follow_redirects=False)
    assert response.status_code == 301
    assert response.headers["location"] == "/ui/admin/weekly"
    _assert_admin_headers(response)


@pytest.mark.parametrize("path", ["/api/v1/updates", "/api/v1/updates/7"])
def test_retired_public_json_is_410(client, path):
    response = client.get(path)
    assert response.status_code == 410
    assert response.json()["errCode"] == 410


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/ui/admin/updates"),
        ("GET", "/api/v1/admin/updates"),
        ("POST", "/api/v1/admin/updates"),
        ("GET", "/api/v1/admin/updates/7"),
        ("PUT", "/api/v1/admin/updates/7"),
        ("POST", "/api/v1/admin/updates/7/publish"),
        ("POST", "/api/v1/admin/updates/7/delete"),
        ("POST", "/api/v1/admin/updates/7/restore"),
        ("GET", "/api/v1/admin/admission-changes"),
        ("POST", "/api/v1/admin/admission-changes/7/ignore"),
        ("POST", "/api/v1/admin/admission-changes/7/restore"),
        ("GET", "/api/v1/admin/school-districts"),
    ],
)
def test_retired_management_html_and_json_routes_are_410(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 410
    if path.startswith("/ui/"):
        assert "text/html" in response.headers["content-type"]
        assert "旧申请快讯已停止提供" in response.text
    else:
        assert response.json()["errCode"] == 410
    _assert_admin_headers(response)


def test_sitemap_contains_only_weekly_content_and_lastmod(client, monkeypatch):
    async def entries(db):
        return [
            {"id": 7, "lastmod": "2026-11-17T09:30:00+08:00"},
            {"id": 8, "lastmod": "2026-11-18T10:00:00+08:00"},
        ]

    monkeypatch.setattr(service, "list_public_sitemap_reports", entries)
    response = client.get("/sitemap.xml")
    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)
    urls = root.findall(f"{{{SITEMAP_NS}}}url")
    locations = [node.findtext(f"{{{SITEMAP_NS}}}loc") for node in urls]
    assert locations == [
        "https://school.ddup.app/",
        "https://school.ddup.app/weekly",
        "https://school.ddup.app/weekly/7",
        "https://school.ddup.app/weekly/8",
    ]
    assert [node.findtext(f"{{{SITEMAP_NS}}}lastmod") for node in urls] == [
        None,
        None,
        "2026-11-17T09:30:00+08:00",
        "2026-11-18T10:00:00+08:00",
    ]
    assert not any("/updates" in location for location in locations)


def test_empty_sitemap_omits_weekly_index(client, monkeypatch):
    async def entries(db):
        return []

    monkeypatch.setattr(service, "list_public_sitemap_reports", entries)
    response = client.get("/sitemap.xml")
    root = ElementTree.fromstring(response.content)
    locations = [node.text for node in root.findall(f"{{{SITEMAP_NS}}}url/{{{SITEMAP_NS}}}loc")]
    assert locations == ["https://school.ddup.app/"]


def test_weekly_templates_escape_editor_and_school_content():
    title = "<script>alert('title')</script>"
    report = _public_report()
    report["title"] = title
    report["district_name"] = "<b>地区</b>"
    report["schools"][0]["name"] = "<script>alert('school')</script>"
    report["schools"][0]["links"][0]["name"] = "<img src=x onerror=alert(1)>"

    detail = templates.get_template("weekly/detail.html").render(
        title=title,
        description="摘要",
        canonical="https://school.ddup.app/weekly/7",
        robots="index,follow",
        report=report,
        json_ld={"@type": "CollectionPage", "headline": title},
    )
    assert title not in detail
    assert "&lt;script&gt;alert(&#39;title&#39;)&lt;/script&gt;" in detail
    assert "&lt;script&gt;alert(&#39;school&#39;)&lt;/script&gt;" in detail
    assert "<img src=x onerror=alert(1)>" not in detail
    assert "&lt;img src=x onerror=alert(1)&gt;" in detail
    assert "\\u003cscript\\u003e" in detail

    listing = templates.get_template("weekly/list.html").render(
        title=title,
        description="摘要",
        canonical="https://school.ddup.app/weekly",
        robots="index,follow",
        data=_week_page() | {"items": [{"week_start": "2026-11-16", "week_end": "2026-11-22", "reports": [report]}]},
        filters={"start_date": "", "end_date": "", "all_time": "", "district": "", "stage": ""},
        filtered=False,
        district_options=["九龍城區"],
        quick_ranges=[{"key": "all", "label": "全部时间", "filters": {}}],
        active_time_range="all",
        week_options=[{"start": "2026-11-16", "end": "2026-11-22", "label": "2026-11-16 至 2026-11-22"}],
        page_numbers=[1],
    )
    assert title not in listing
    assert "&lt;script&gt;alert(&#39;title&#39;)&lt;/script&gt;" in listing
    assert "&lt;b&gt;地区&lt;/b&gt;" in listing


def test_admin_generate_without_body_uses_legacy_current_week(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")
    calls = []

    async def legacy_generate(db, user_id):
        calls.append(user_id)
        return {"week_start": "2026-11-16", "source_run_id": 11}

    async def range_must_not_run(*args, **kwargs):
        raise AssertionError("a missing body must retain legacy current-week generation")

    monkeypatch.setattr(service, "generate_current_week", legacy_generate)
    monkeypatch.setattr(service, "generate_weeks_in_range", range_must_not_run)
    response = client.post("/api/v1/admin/weekly/generate")

    assert response.status_code == 200
    assert response.json()["data"] == {"week_start": "2026-11-16", "source_run_id": 11}
    assert calls == [1]
    _assert_admin_headers(response)


def test_admin_generate_range_forwards_dates_and_returns_range_response(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")
    calls = []
    data = {
        "items": [
            {"week_start": "2026-11-16", "source_run_id": 11},
            {"week_start": "2026-11-23", "source_run_id": 12},
        ],
        "week_count": 2,
    }

    async def generate_range(db, user_id, start_date, end_date):
        calls.append((user_id, start_date, end_date))
        return data

    async def legacy_must_not_run(*args, **kwargs):
        raise AssertionError("a JSON body must use range generation")

    monkeypatch.setattr(service, "generate_weeks_in_range", generate_range)
    monkeypatch.setattr(service, "generate_current_week", legacy_must_not_run)
    response = client.post(
        "/api/v1/admin/weekly/generate",
        json={"start_date": "2026-11-18", "end_date": "2026-11-25"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == data
    assert calls == [(1, date(2026, 11, 18), date(2026, 11, 25))]
    _assert_admin_headers(response)


def test_admin_generate_rejects_invalid_date_payload(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")

    async def generate_must_not_run(*args, **kwargs):
        raise AssertionError("invalid dates must be rejected before service dispatch")

    monkeypatch.setattr(service, "generate_current_week", generate_must_not_run)
    monkeypatch.setattr(service, "generate_weeks_in_range", generate_must_not_run)
    response = client.post("/api/v1/admin/weekly/generate", json={"start_date": "not-a-date"})

    assert response.status_code == 422
    assert response.json()["errCode"] == 422
    _assert_admin_headers(response)


def test_admin_bulk_delete_forwards_items_and_returns_sorted_result(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")
    calls = []

    async def bulk_delete(db, items, user_id):
        calls.append(([(item.id, item.updated_at) for item in items], user_id))
        return {"deleted_ids": [3, 7], "deleted_count": 2, "deleted": True, "deleted_by": user_id}

    monkeypatch.setattr(service, "delete_draft_reports", bulk_delete)
    response = client.request(
        "DELETE",
        "/api/v1/admin/weekly",
        json={
            "items": [
                {"id": 7, "updated_at": "2026-11-16T12:00:00+08:00"},
                {"id": 3, "updated_at": "2026-11-16T12:00:00+08:00"},
            ]
        },
    )

    assert response.status_code == 200
    assert response.json()["data"] == {
        "deleted_ids": [3, 7],
        "deleted_count": 2,
        "deleted": True,
        "deleted_by": 1,
    }
    expected_version = datetime.fromisoformat("2026-11-16T12:00:00+08:00")
    assert calls == [([(7, expected_version), (3, expected_version)], 1)]
    _assert_admin_headers(response)


@pytest.mark.parametrize(
    ("status_code", "message"),
    [(404, "部分周报不存在，未删除任何内容"), (409, "周报已被其他编辑更新，请刷新后重试")],
    ids=["missing", "conflict"],
)
def test_admin_bulk_delete_propagates_service_errors(client, monkeypatch, status_code, message):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")

    async def failed_delete(db, items, user_id):
        raise HTTPException(status_code=status_code, detail=message)

    monkeypatch.setattr(service, "delete_draft_reports", failed_delete)
    response = client.request(
        "DELETE",
        "/api/v1/admin/weekly",
        json={"items": [{"id": 3, "updated_at": "2026-11-16T12:00:00+08:00"}]},
    )

    assert response.status_code == status_code
    assert response.json()["errCode"] == status_code
    assert response.json()["errMsg"] == message
    _assert_admin_headers(response)


@pytest.mark.parametrize(
    "payload",
    [
        {"items": []},
        {
            "items": [
                {"id": 3, "updated_at": "2026-11-16T12:00:00+08:00"},
                {"id": 3, "updated_at": "2026-11-16T12:00:00+08:00"},
            ]
        },
    ],
    ids=["empty", "duplicate"],
)
def test_admin_bulk_delete_validates_empty_and_duplicate_items(client, monkeypatch, payload):
    monkeypatch.setattr(settings, "ADMIN_USERNAMES", "editor")
    _sign_in_as("editor")

    async def delete_must_not_run(*args, **kwargs):
        raise AssertionError("invalid bulk payloads must not reach the service")

    monkeypatch.setattr(service, "delete_draft_reports", delete_must_not_run)
    response = client.request("DELETE", "/api/v1/admin/weekly", json=payload)

    assert response.status_code == 422
    assert response.json()["errCode"] == 422
    _assert_admin_headers(response)
