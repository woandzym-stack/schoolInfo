"""本地 MySQL 地区周报 HTTP 闭环验收；只清理带【本地验收】前缀的测试数据。

用法：
  poetry run python scripts/smoke_weekly_reports.py
  poetry run python scripts/smoke_weekly_reports.py --cleanup-only

要求：先执行 scripts/create_weekly_reports.sql。不会读取或修改真实抓取候选。
"""
# ruff: noqa: E402
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.db import engine
from app.main import app
from app.models.users import Users
from app.services import weekly_report_service

PREFIX = "【本地验收】"
SCHOOL_NAME = f"{PREFIX}地区周报学校"
DISTRICT = f"{PREFIX}测试区"
NOTE = f"{PREFIX}每周更新"


def cleanup() -> None:
    """按子表到父表顺序物理清理本脚本创建的测试行。"""
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "DELETE FROM weekly_report_links WHERE report_school_id IN "
            "(SELECT s.id FROM weekly_report_schools s JOIN weekly_reports r ON r.id=s.report_id "
            "WHERE r.title LIKE '【本地验收】%%' OR r.source_district LIKE '【本地验收】%%')"
        )
        conn.exec_driver_sql(
            "DELETE FROM weekly_report_schools WHERE report_id IN "
            "(SELECT id FROM weekly_reports WHERE title LIKE '【本地验收】%%' "
            "OR source_district LIKE '【本地验收】%%')"
        )
        conn.exec_driver_sql(
            "DELETE FROM weekly_reports WHERE title LIKE '【本地验收】%%' " "OR source_district LIKE '【本地验收】%%'"
        )
        conn.exec_driver_sql(f"DELETE FROM admission_changes WHERE new_value LIKE '{PREFIX}%%'")
        conn.exec_driver_sql(
            "DELETE FROM admission_links WHERE school_id IN " f"(SELECT id FROM schools WHERE name LIKE '{PREFIX}%%')"
        )
        conn.exec_driver_sql(f"DELETE FROM weekly_run_log WHERE note LIKE '{PREFIX}%%'")
        conn.exec_driver_sql(f"DELETE FROM schools WHERE name LIKE '{PREFIX}%%'")
        remaining = conn.exec_driver_sql(
            "SELECT COUNT(*) FROM weekly_reports WHERE title LIKE '【本地验收】%%' "
            "OR source_district LIKE '【本地验收】%%'"
        ).scalar()
    print(f"smoke weekly rows remaining after cleanup: {remaining}")


def create_fixtures() -> set[int]:
    now = datetime.now()
    school_ids: set[int] = set()
    fixtures = (
        (
            SCHOOL_NAME,
            DISTRICT,
            "secondary",
            (
                ("https://example.com/FormA?smoke=local", "插班申請資料"),
                ("https://example.com/FormB?smoke=local", "申請表"),
            ),
        ),
        (
            f"{SCHOOL_NAME}二",
            DISTRICT,
            "primary",
            (("https://example.com/other?smoke=local", "插班申請"),),
        ),
    )
    with engine.begin() as conn:
        for school_name, district, stage, links in fixtures:
            school_id = conn.exec_driver_sql(
                "INSERT INTO schools (name, district, stage, created_at, updated_at) VALUES (%s, %s, %s, %s, %s)",
                (school_name, district, stage, now, now),
            ).lastrowid
            school_ids.add(int(school_id))
            for url, anchor in links:
                conn.exec_driver_sql(
                    "INSERT INTO admission_links (school_id, url, grades, link_text, created_at) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (school_id, url, "all", anchor, now),
                )
                conn.exec_driver_sql(
                    "INSERT INTO admission_changes (school_id, url, change_type, new_value, source, detected_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (school_id, url, "added", f"{PREFIX}新增入口", "weekly", now),
                )
        conn.exec_driver_sql(
            "INSERT INTO weekly_run_log (run_date, started_at, finished_at, status, note, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (now.date(), now, now, "success", NOTE, now),
        )
    return school_ids


def verify_binary_url_identity(report_id: int) -> None:
    """真实 MySQL 验证路径大小写可共存、规范化后的主机变体仍唯一。"""
    now = datetime.now()
    with engine.begin() as conn:
        row = conn.exec_driver_sql(
            "SELECT s.id, s.school_id, l.change_id, l.detected_at, l.normalized_url "
            "FROM weekly_report_schools s JOIN weekly_report_links l ON l.report_school_id=s.id "
            "WHERE s.report_id=%s ORDER BY l.id LIMIT 1",
            (report_id,),
        ).one()
        report_school_id, school_id, change_id, detected_at, existing_identity = row
        lower_url = "https://example.com/forma?smoke=local"
        lower_identity = weekly_report_service.normalize_admission_url(lower_url)
        inserted_id = conn.exec_driver_sql(
            "INSERT INTO weekly_report_links "
            "(report_school_id, school_id, change_id, url, normalized_url, link_name, detected_at, "
            "is_excluded, source_present, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 0, %s, %s)",
            (
                report_school_id,
                school_id,
                change_id,
                lower_url,
                lower_identity,
                f"{PREFIX}字节大小写验证",
                detected_at,
                now,
                now,
            ),
        ).lastrowid
        assert inserted_id
        conn.exec_driver_sql("DELETE FROM weekly_report_links WHERE id=%s", (inserted_id,))

    duplicate_identity = weekly_report_service.normalize_admission_url(
        "HTTPS://EXAMPLE.COM:443/FormA?smoke=local#retry"
    )
    assert duplicate_identity == bytes(existing_identity)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO weekly_report_links "
                "(report_school_id, school_id, change_id, url, normalized_url, link_name, detected_at, "
                "is_excluded, source_present, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 0, %s, %s)",
                (
                    report_school_id,
                    school_id,
                    change_id,
                    "https://example.com/FormA?smoke=local",
                    duplicate_identity,
                    f"{PREFIX}重复身份验证",
                    detected_at,
                    now,
                    now,
                ),
            )
    except IntegrityError:
        pass
    else:
        raise AssertionError("规范化后的相同 URL 未触发唯一约束")


def edit_payload(detail: dict) -> dict:
    return {
        "updated_at": detail["updated_at"],
        "title": detail["title"],
        "period_label": detail["period_label"],
        "district_name": detail["district_name"],
        "schools": [
            {
                "id": school["id"],
                "school_name": school["school_name"],
                "links": [
                    {
                        "id": link["id"],
                        "link_name": link["link_name"],
                        "is_excluded": link["is_excluded"],
                    }
                    for link in school["links"]
                ],
            }
            for school in detail["schools"]
        ],
    }


def main(cleanup_only: bool = False) -> None:
    cleanup()
    if cleanup_only:
        return
    school_ids: set[int] = set()

    now = datetime.now()
    admin = Users(
        id=1,
        username="weekly_smoke_admin",
        password_hash="",
        email="weekly-smoke@example.com",
        register_ip="",
        created_at=now,
        updated_at=now,
    )

    async def smoke_user() -> Users:
        return admin

    original_admins = settings.ADMIN_USERNAMES
    app.dependency_overrides[get_current_user] = smoke_user
    settings.ADMIN_USERNAMES = "weekly_smoke_admin"
    original_generate = weekly_report_service.generate_current_week

    async def smoke_generate(db, user_id, **kwargs):
        kwargs["only_school_ids"] = school_ids
        return await original_generate(db, user_id, **kwargs)

    weekly_report_service.generate_current_week = smoke_generate
    try:
        school_ids = create_fixtures()
        with TestClient(app) as client:
            generated_resp = client.post("/api/v1/admin/weekly/generate")
            assert generated_resp.status_code == 200, generated_resp.text
            generated = generated_resp.json()["data"]
            assert generated["created_reports"] == 2, generated
            assert generated["added_links"] == 3, generated

            reports = client.get("/api/v1/admin/weekly").json()["data"]["items"]
            test_reports = [report for report in reports if report["source_district"] == DISTRICT]
            assert len(test_reports) == 2
            assert {report["stage"] for report in test_reports} == {"secondary", "primary"}
            report_id = next(report["id"] for report in test_reports if report["stage"] == "secondary")
            detail_resp = client.get(f"/api/v1/admin/weekly/{report_id}")
            assert detail_resp.status_code == 200, detail_resp.text
            detail = detail_resp.json()["data"]
            assert len(detail["schools"]) == 1
            assert len(detail["schools"][0]["links"]) == 2
            verify_binary_url_identity(report_id)
            assert client.get(f"/weekly/{report_id}").status_code == 404

            test_reports = [report for report in reports if report["source_district"] == DISTRICT]
            bulk_resp = client.request(
                "DELETE",
                "/api/v1/admin/weekly",
                json={
                    "items": [
                        {"id": report["id"], "updated_at": report["updated_at"]} for report in reversed(test_reports)
                    ]
                },
            )
            assert bulk_resp.status_code == 200, bulk_resp.text
            assert bulk_resp.json()["data"]["deleted_count"] == 2
            for report in test_reports:
                assert client.get(f"/api/v1/admin/weekly/{report['id']}").status_code == 404

            week_start = (now - timedelta(days=now.weekday())).date().isoformat()
            ranged_resp = client.post(
                "/api/v1/admin/weekly/generate",
                json={"start_date": week_start, "end_date": week_start},
            )
            assert ranged_resp.status_code == 200, ranged_resp.text
            ranged = ranged_resp.json()["data"]
            assert ranged["week_count"] == 1 and len(ranged["items"]) == 1
            assert ranged["items"][0]["created_reports"] == 2
            assert ranged["items"][0]["added_links"] == 3

            reports = client.get("/api/v1/admin/weekly").json()["data"]["items"]
            report_id = next(
                report["id"]
                for report in reports
                if report["source_district"] == DISTRICT and report["stage"] == "secondary"
            )
            primary_report_id = next(
                report["id"]
                for report in reports
                if report["source_district"] == DISTRICT and report["stage"] == "primary"
            )
            detail = client.get(f"/api/v1/admin/weekly/{report_id}").json()["data"]
            assert client.get(f"/weekly/{report_id}").status_code == 404
            print("generate -> bulk delete -> ranged regenerate -> binary identity/draft 404: OK")

            payload = edit_payload(detail)
            payload["title"] = f"{PREFIX}编辑后的地区周报"
            payload["schools"][0]["links"][1]["is_excluded"] = True
            saved_resp = client.put(f"/api/v1/admin/weekly/{report_id}", json=payload)
            assert saved_resp.status_code == 200, saved_resp.text
            saved = saved_resp.json()["data"]
            published_resp = client.post(
                f"/api/v1/admin/weekly/{report_id}/publish", json={"updated_at": saved["updated_at"]}
            )
            assert published_resp.status_code == 200, published_resp.text
            published = published_resp.json()["data"]
            first_time = published["first_published_at"]
            public = client.get(f"/weekly/{report_id}")
            assert public.status_code == 200, public.text
            assert client.get(f"/weekly/{primary_report_id}").status_code == 404
            assert "插班申請資料" in public.text and "申請表" not in public.text
            assert client.get(f"/api/v1/weekly/{report_id}").json()["data"]["id"] == report_id
            assert f"/weekly/{report_id}</loc>" in client.get("/sitemap.xml").text
            print("edit/exclude -> publish -> HTML/API/sitemap: OK")

            withdrawn_resp = client.post(
                f"/api/v1/admin/weekly/{report_id}/withdraw", json={"updated_at": published["updated_at"]}
            )
            assert withdrawn_resp.status_code == 200, withdrawn_resp.text
            assert client.get(f"/weekly/{report_id}").status_code == 404
            regenerated_resp = client.post("/api/v1/admin/weekly/generate")
            assert regenerated_resp.status_code == 200, regenerated_resp.text
            regenerated_detail = client.get(f"/api/v1/admin/weekly/{report_id}").json()["data"]
            assert regenerated_detail["title"] == payload["title"]
            assert regenerated_detail["schools"][0]["links"][1]["is_excluded"] is True

            republished_resp = client.post(
                f"/api/v1/admin/weekly/{report_id}/publish",
                json={"updated_at": regenerated_detail["updated_at"]},
            )
            assert republished_resp.status_code == 200, republished_resp.text
            republished = republished_resp.json()["data"]
            assert republished["first_published_at"] == first_time, (first_time, republished["first_published_at"])
            assert client.get("/updates").status_code == 410
            assert client.get("/api/v1/updates/1").status_code == 410
            print("withdraw -> regenerate preserving edits -> republish -> legacy 410: OK")
    finally:
        weekly_report_service.generate_current_week = original_generate
        app.dependency_overrides.clear()
        settings.ADMIN_USERNAMES = original_admins
        cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup-only", action="store_true")
    args = parser.parse_args()
    main(cleanup_only=args.cleanup_only)
