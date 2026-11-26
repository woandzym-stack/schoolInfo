"""插班申请地区学段周报：首次收录、按区与学段生成、编辑与公开查询。"""
import ipaddress
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from math import ceil
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.admission_changes import AdmissionChanges
from app.models.admission_links import AdmissionLinks
from app.models.schools import Schools
from app.models.weekly_report_links import WeeklyReportLinks
from app.models.weekly_report_schools import WeeklyReportSchools
from app.models.weekly_reports import WeeklyReports
from app.models.weekly_run_log import WeeklyRunLog
from app.schemas.weekly_report import WeeklyReportContent, WeeklyReportDeleteItem

HK_TZ = timezone(timedelta(hours=8))
WEEKS_PER_PAGE = 10
MAX_GENERATION_WEEKS = 53
STAGES = {"secondary", "primary"}
STAGE_LABELS = {"secondary": "中学", "primary": "小学"}


def hk_now() -> datetime:
    return datetime.now(HK_TZ).replace(tzinfo=None)


def current_week_bounds(now: datetime) -> tuple[datetime, datetime]:
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=7)


def _hk_iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=HK_TZ).isoformat()
    return value.astimezone(HK_TZ).isoformat()


def _naive_hk(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(HK_TZ).replace(tzinfo=None)


def normalize_admission_url(raw: str) -> bytes:
    """返回用于链接身份的规范化 UTF-8 字节；路径和 query 不做大小写转换。"""
    raw = raw.strip()
    if not raw or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in raw) or "\\" in raw:
        raise ValueError("URL 含有非法空白或控制字符")
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        if (
            scheme not in ("http", "https")
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("URL 必须是有效且无凭证的 HTTP(S) 地址")
        port = parsed.port
        if ":" in hostname:
            ipaddress.IPv6Address(hostname)
        elif any(not label for label in hostname.split(".")):
            raise ValueError("URL 主机名无效")
    except ValueError as exc:
        raise ValueError("URL 不是有效的 HTTP(S) 地址") from exc

    host = hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    default_port = 80 if scheme == "http" else 443
    if port is not None and port != default_port:
        host = f"{host}:{port}"
    normalized = urlunsplit((scheme, host, parsed.path, parsed.query, ""))
    return normalized.encode("utf-8")


def _clean_link_name(value: Optional[str]) -> str:
    return " ".join((value or "").split())[:200] or "插班申请资料"


def _period_label(week_start: datetime) -> str:
    return f"{week_start:%Y-%m-%d} 至 {week_start + timedelta(days=6):%Y-%m-%d}"


def _public_summary(report: WeeklyReports) -> dict[str, Any]:
    return {
        "id": report.id,
        "title": report.title,
        "period_label": report.period_label,
        "district_name": report.district_name,
        "stage": report.stage,
        "stage_label": STAGE_LABELS.get(report.stage, report.stage),
        "first_published_at": _hk_iso(report.first_published_at),
        "content_modified_at": _hk_iso(report.content_modified_at),
    }


def _admin_summary(report: WeeklyReports) -> dict[str, Any]:
    return {
        **_public_summary(report),
        "week_start": report.week_start.isoformat(),
        "source_district": report.source_district,
        "source_run_id": report.source_run_id,
        "generated_at": _hk_iso(report.generated_at),
        "status": report.status,
        "created_by": report.created_by,
        "updated_by": report.updated_by,
        "created_at": _hk_iso(report.created_at),
        "updated_at": _hk_iso(report.updated_at),
    }


async def _report_or_none(db: AsyncSession, report_id: int, lock: bool = False) -> Optional[WeeklyReports]:
    stmt = select(WeeklyReports).where(WeeklyReports.id == report_id)
    if lock:
        stmt = stmt.with_for_update()
    return (await db.exec(stmt)).first()


async def _report_rows(
    db: AsyncSession, report_id: int
) -> tuple[list[WeeklyReportSchools], dict[int, list[WeeklyReportLinks]]]:
    schools = list(
        (
            await db.exec(
                select(WeeklyReportSchools)
                .where(WeeklyReportSchools.report_id == report_id)
                .order_by(col(WeeklyReportSchools.sort_order), col(WeeklyReportSchools.id))
            )
        ).all()
    )
    links_by_school: dict[int, list[WeeklyReportLinks]] = {}
    school_ids = [school.id for school in schools if school.id is not None]
    if school_ids:
        links = list(
            (
                await db.exec(
                    select(WeeklyReportLinks)
                    .where(col(WeeklyReportLinks.report_school_id).in_(school_ids))
                    .order_by(col(WeeklyReportLinks.id))
                )
            ).all()
        )
        for link in links:
            links_by_school.setdefault(link.report_school_id, []).append(link)
    return schools, links_by_school


def _admin_detail_data(
    report: WeeklyReports,
    schools: list[WeeklyReportSchools],
    links_by_school: dict[int, list[WeeklyReportLinks]],
) -> dict[str, Any]:
    school_items = []
    for school in schools:
        assert school.id is not None
        school_items.append(
            {
                "id": school.id,
                "school_id": school.school_id,
                "school_name": school.school_name,
                "stage": school.stage,
                "sort_order": school.sort_order,
                "links": [
                    {
                        "id": link.id,
                        "change_id": link.change_id,
                        "url": link.url,
                        "link_name": link.link_name,
                        "detected_at": _hk_iso(link.detected_at),
                        "is_excluded": link.is_excluded,
                        "source_present": link.source_present,
                    }
                    for link in links_by_school.get(school.id, [])
                ],
            }
        )
    return {**_admin_summary(report), "schools": school_items}


def _public_detail_data(
    report: WeeklyReports,
    schools: list[WeeklyReportSchools],
    links_by_school: dict[int, list[WeeklyReportLinks]],
) -> dict[str, Any]:
    school_items = []
    for school in schools:
        assert school.id is not None
        visible_links = [
            {"id": link.id, "name": link.link_name, "url": link.url}
            for link in links_by_school.get(school.id, [])
            if not link.is_excluded and link.source_present
        ]
        if visible_links:
            school_items.append(
                {
                    "id": school.id,
                    "school_id": school.school_id,
                    "name": school.school_name,
                    "stage": school.stage,
                    "links": visible_links,
                }
            )
    return {**_public_summary(report), "schools": school_items}


async def get_admin_report(db: AsyncSession, report_id: int) -> dict[str, Any]:
    report = await _report_or_none(db, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="周报不存在")
    schools, links = await _report_rows(db, report_id)
    return _admin_detail_data(report, schools, links)


async def get_admin_preview(db: AsyncSession, report_id: int) -> dict[str, Any]:
    report = await _report_or_none(db, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="周报不存在")
    schools, links = await _report_rows(db, report_id)
    return _public_detail_data(report, schools, links)


async def list_admin_reports(db: AsyncSession, week_start: Optional[date] = None, status: str = "") -> dict[str, Any]:
    conditions: list[Any] = []
    if week_start:
        conditions.append(WeeklyReports.week_start == week_start)
    if status:
        conditions.append(WeeklyReports.status == status)
    rows = list(
        (
            await db.exec(
                select(WeeklyReports)
                .where(*conditions)
                .order_by(
                    col(WeeklyReports.week_start).desc(),
                    col(WeeklyReports.source_district),
                    col(WeeklyReports.stage).desc(),
                    col(WeeklyReports.id),
                )
            )
        ).all()
    )
    return {"items": [_admin_summary(report) for report in rows]}


async def _latest_current_week_run(db: AsyncSession, start: datetime, end: datetime) -> WeeklyRunLog:
    run_time = func.coalesce(WeeklyRunLog.started_at, WeeklyRunLog.created_at)
    run = (
        await db.exec(
            select(WeeklyRunLog).where(run_time >= start, run_time < end).order_by(col(WeeklyRunLog.id).desc()).limit(1)
        )
    ).first()
    if run is None:
        raise HTTPException(status_code=409, detail="本周尚未执行每周更新，不能生成周报")
    if run.status != "success":
        raise HTTPException(status_code=409, detail="本周最新一次更新尚未成功完成，不能生成周报")
    if run.started_at is None or run.finished_at is None:
        raise HTTPException(status_code=409, detail="本周更新缺少完整起止时间，不能生成周报")
    if not (start <= run.started_at < end and start <= run.finished_at < end):
        raise HTTPException(status_code=409, detail="本周更新跨越自然周，无法确定周报归期")
    return run


def _skip(skipped: list[dict[str, Any]], change_id: int, reason: str) -> None:
    skipped.append({"change_id": change_id, "reason": reason})


async def generate_current_week(
    db: AsyncSession,
    user_id: int,
    now: Optional[datetime] = None,
    only_school_ids: Optional[set[int]] = None,
    target_week_start: Optional[date] = None,
) -> dict[str, Any]:
    now = now or hk_now()
    if target_week_start is None:
        start, end = current_week_bounds(now)
    else:
        start = datetime.combine(target_week_start, datetime.min.time())
        end = start + timedelta(days=7)
    run = await _latest_current_week_run(db, start, end)
    assert run.id is not None
    week_start = start.date()
    skipped: list[dict[str, Any]] = []

    # 必须在全历史 added 中选首次记录，再判断首次时间是否属于本周。
    added_stmt = select(AdmissionChanges).where(AdmissionChanges.change_type == "added")
    if only_school_ids is not None:
        added_stmt = added_stmt.where(col(AdmissionChanges.school_id).in_(only_school_ids))
    added_rows = list(
        (await db.exec(added_stmt.order_by(col(AdmissionChanges.detected_at), col(AdmissionChanges.id)))).all()
    )
    first_added: dict[tuple[int, bytes], AdmissionChanges] = {}
    for change in added_rows:
        try:
            identity = (change.school_id, normalize_admission_url(change.url))
        except ValueError:
            if start <= change.detected_at < end:
                _skip(skipped, change.id, "URL 不是有效的 HTTP(S) 地址")
            continue
        first_added.setdefault(identity, change)
    current_changes = [
        (identity, change) for identity, change in first_added.items() if start <= change.detected_at < end
    ]

    current_links: dict[tuple[int, bytes], AdmissionLinks] = {}
    links_stmt = select(AdmissionLinks).order_by(col(AdmissionLinks.id))
    if only_school_ids is not None:
        links_stmt = links_stmt.where(col(AdmissionLinks.school_id).in_(only_school_ids))
    link_rows = list((await db.exec(links_stmt)).all())
    for current_link in link_rows:
        try:
            identity = (current_link.school_id, normalize_admission_url(current_link.url))
        except ValueError:
            continue
        current_links.setdefault(identity, current_link)

    schools_stmt = select(Schools)
    if only_school_ids is not None:
        schools_stmt = schools_stmt.where(col(Schools.id).in_(only_school_ids))
    school_rows = list((await db.exec(schools_stmt)).all())
    schools_by_id = {school.id: school for school in school_rows if school.id is not None}

    eligible: list[tuple[AdmissionChanges, AdmissionLinks, Schools, tuple[int, bytes]]] = []
    for identity, change in current_changes:
        current = current_links.get(identity)
        if current is None:
            _skip(skipped, change.id, "链接已不在当前插班链接表中")
            continue
        school = schools_by_id.get(change.school_id)
        if school is None:
            _skip(skipped, change.id, "学校主数据不存在")
            continue
        if not school.district:
            _skip(skipped, change.id, "学校地区为空")
            continue
        if school.stage not in STAGES:
            _skip(skipped, change.id, "学校学段无效")
            continue
        eligible.append((change, current, school, identity))

    created_reports = 0
    updated_reports = 0
    added_links = 0
    removed_links = 0
    preserved_exclusions = 0

    try:
        # 局部生成也要加载本周全部报告，才能找到跨区或跨学段移动前的永久链接。
        reports_stmt = select(WeeklyReports).where(WeeklyReports.week_start == week_start)
        existing_reports = list((await db.exec(reports_stmt.with_for_update())).all())
        reports_by_identity = {(report.source_district, report.stage): report for report in existing_reports}
        reports_by_id = {report.id: report for report in existing_reports if report.id is not None}
        report_ids = [report.id for report in existing_reports if report.id is not None]
        existing_schools: list[WeeklyReportSchools] = []
        if report_ids:
            existing_schools = list(
                (
                    await db.exec(select(WeeklyReportSchools).where(col(WeeklyReportSchools.report_id).in_(report_ids)))
                ).all()
            )
        schools_by_report: dict[int, dict[int, WeeklyReportSchools]] = defaultdict(dict)
        for existing_school in existing_schools:
            schools_by_report[existing_school.report_id][existing_school.school_id] = existing_school
        report_school_ids = [row.id for row in existing_schools if row.id is not None]
        report_schools_by_id = {row.id: row for row in existing_schools if row.id is not None}
        existing_link_rows: list[WeeklyReportLinks] = []
        if report_school_ids:
            existing_link_rows = list(
                (
                    await db.exec(
                        select(WeeklyReportLinks).where(col(WeeklyReportLinks.report_school_id).in_(report_school_ids))
                    )
                ).all()
            )
        links_by_identity = {(link.school_id, bytes(link.normalized_url)): link for link in existing_link_rows}
        links_by_report_school: dict[int, list[WeeklyReportLinks]] = defaultdict(list)
        for existing_link_row in existing_link_rows:
            links_by_report_school[existing_link_row.report_school_id].append(existing_link_row)

        changed_report_ids: set[int] = set()
        for change, current, school, identity in eligible:
            district = school.district
            stage = school.stage
            assert district is not None and school.id is not None
            report_identity = (district, stage)
            existing_link = links_by_identity.get(identity)
            if existing_link is not None:
                source_school = report_schools_by_id.get(existing_link.report_school_id)
                source_report = reports_by_id.get(source_school.report_id) if source_school else None
                # 历史期次或已发布快照不移动；同周草稿之间允许随主数据改区或改学段。
                if source_report is None or source_report.status == "published":
                    continue
                destination = reports_by_identity.get(report_identity)
                if destination is not None and destination.status == "published":
                    continue
            report = reports_by_identity.get(report_identity)
            if report is not None and report.status == "published":
                continue
            if report is None:
                report = WeeklyReports(
                    week_start=week_start,
                    source_district=district,
                    stage=stage,
                    source_run_id=run.id,
                    generated_at=now,
                    title=f"{district}{STAGE_LABELS[stage]}｜本周新收录的插班相关信息",
                    period_label=_period_label(start),
                    district_name=district,
                    created_by=user_id,
                    updated_by=user_id,
                    created_at=now,
                    updated_at=now,
                )
                db.add(report)
                await db.flush()
                assert report.id is not None
                reports_by_identity[report_identity] = report
                reports_by_id[report.id] = report
                created_reports += 1
            else:
                report.source_run_id = run.id
                report.generated_at = now

            assert report.id is not None
            report_school = schools_by_report[report.id].get(school.id)
            if report_school is None:
                report_school = WeeklyReportSchools(
                    report_id=report.id,
                    school_id=school.id,
                    school_name=school.name,
                    stage=school.stage,
                    sort_order=0,
                    created_at=now,
                    updated_at=now,
                )
                db.add(report_school)
                await db.flush()
                assert report_school.id is not None
                schools_by_report[report.id][school.id] = report_school
                report_schools_by_id[report_school.id] = report_school
                changed_report_ids.add(report.id)
            elif report_school.stage != stage:
                raise HTTPException(status_code=409, detail="周报学校学段与报告不一致，请检查数据")

            assert report_school.id is not None
            link = links_by_identity.get(identity)
            if link is None:
                link = WeeklyReportLinks(
                    report_school_id=report_school.id,
                    school_id=school.id,
                    change_id=change.id,
                    url=current.url.strip(),
                    normalized_url=identity[1],
                    link_name=_clean_link_name(current.link_text),
                    detected_at=change.detected_at,
                    created_at=now,
                    updated_at=now,
                )
                db.add(link)
                await db.flush()
                links_by_identity[identity] = link
                links_by_report_school[report_school.id].append(link)
                added_links += 1
                changed_report_ids.add(report.id)
            elif link.report_school_id != report_school.id:
                previous_school = report_schools_by_id[link.report_school_id]
                previous_report = reports_by_id[previous_school.report_id]
                assert previous_report.id is not None and previous_school.id is not None
                previous_links = links_by_report_school[previous_school.id]
                previous_links.remove(link)
                link.report_school_id = report_school.id
                links_by_report_school[report_school.id].append(link)
                link.url = current.url.strip()
                link.source_present = True
                link.updated_at = now
                changed_report_ids.add(previous_report.id)
                changed_report_ids.add(report.id)
                if not previous_links:
                    await db.delete(previous_school)
                    del schools_by_report[previous_report.id][previous_school.school_id]
                    del report_schools_by_id[previous_school.id]
            else:
                if not link.source_present:
                    link.source_present = True
                    changed_report_ids.add(report.id)
                link.url = current.url.strip()
                link.updated_at = now

        # 对本周草稿同步当前链接状态；局部生成不触碰未选学校，已发布报告完全不动。
        for report in existing_reports:
            if report.status == "published" or report.id is None:
                continue
            report_changed = report.id in changed_report_ids
            for report_school in schools_by_report.get(report.id, {}).values():
                assert report_school.id is not None
                for link in links_by_report_school.get(report_school.id, []):
                    if only_school_ids is not None and link.school_id not in only_school_ids:
                        continue
                    identity = (link.school_id, bytes(link.normalized_url))
                    current = current_links.get(identity)
                    should_be_present = current is not None
                    if link.source_present and not should_be_present:
                        link.source_present = False
                        removed_links += 1
                        report_changed = True
                    elif not link.source_present and should_be_present:
                        link.source_present = True
                        report_changed = True
                    if current is not None:
                        link.url = current.url.strip()
                    link.updated_at = now
                    if link.is_excluded:
                        preserved_exclusions += 1
            if report_changed:
                report.updated_by = user_id
                report.updated_at = now
                updated_reports += 1

        # 仅排序受影响的草稿；局部生成时补齐未选学校的排序主数据。
        reports_to_sort = [
            report
            for report in reports_by_identity.values()
            if report.id is not None and report.id in changed_report_ids and report.status == "draft"
        ]
        changed_report_id_set = {report.id for report in reports_to_sort if report.id is not None}
        all_report_schools = [
            row
            for report_id, rows in schools_by_report.items()
            if report_id in changed_report_id_set
            for row in rows.values()
        ]
        sort_schools_by_id = dict(schools_by_id)
        missing_school_ids = {row.school_id for row in all_report_schools} - set(sort_schools_by_id)
        if missing_school_ids:
            sort_school_rows = list(
                (await db.exec(select(Schools).where(col(Schools.id).in_(missing_school_ids)))).all()
            )
            sort_schools_by_id.update({school.id: school for school in sort_school_rows if school.id is not None})
        primary_ids = [row.school_id for row in all_report_schools if row.stage == "primary"]
        primary_order: dict[int, int] = {}
        if primary_ids:
            ordered_primary_ids = list(
                (
                    await db.exec(
                        select(Schools.id)
                        .where(col(Schools.id).in_(primary_ids))
                        .order_by(col(Schools.name), col(Schools.id))
                    )
                ).all()
            )
            primary_order = {school_id: index for index, school_id in enumerate(ordered_primary_ids)}

        for report in reports_to_sort:
            assert report.id is not None
            rows = list(schools_by_report.get(report.id, {}).values())

            def school_sort_key(row: WeeklyReportSchools) -> tuple[Any, ...]:
                source = sort_schools_by_id.get(row.school_id)
                if row.stage == "primary":
                    return (1, primary_order.get(row.school_id, 0), row.school_id)
                rank = source.hk_rank_low if source is not None else None
                return (0, rank is None, rank or 0, row.school_id)

            rows.sort(key=school_sort_key)
            for index, row in enumerate(rows):
                if row.sort_order != index:
                    row.sort_order = index
                    row.updated_at = now

        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="周报正在被其他编辑生成，请刷新后重试") from exc
    except Exception:
        await db.rollback()
        raise

    return {
        "week_start": week_start.isoformat(),
        "source_run_id": run.id,
        "created_reports": created_reports,
        "updated_reports": updated_reports,
        "added_links": added_links,
        "removed_links": removed_links,
        "preserved_exclusions": preserved_exclusions,
        "skipped": skipped,
    }


async def generate_weeks_in_range(
    db: AsyncSession,
    user_id: int,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    now: Optional[datetime] = None,
    only_school_ids: Optional[set[int]] = None,
) -> dict[str, Any]:
    operation_now = now or hk_now()
    selected_start = start_date or end_date or operation_now.date()
    selected_end = end_date or start_date or operation_now.date()
    first = selected_start - timedelta(days=selected_start.weekday())
    last = selected_end - timedelta(days=selected_end.weekday())
    if last < first:
        raise HTTPException(status_code=422, detail="结束日期不能早于开始日期")
    week_count = (last - first).days // 7 + 1
    if week_count > MAX_GENERATION_WEEKS:
        raise HTTPException(status_code=422, detail=f"一次最多生成 {MAX_GENERATION_WEEKS} 个自然周")

    items: list[dict[str, Any]] = []
    for index in range(week_count):
        target = first + timedelta(days=7 * index)
        try:
            item = await generate_current_week(
                db,
                user_id,
                now=operation_now,
                only_school_ids=only_school_ids,
                target_week_start=target,
            )
        except HTTPException as exc:
            detail = f"{target.isoformat()} 生成失败（此前已完成 {len(items)} 周）：{exc.detail}"
            raise HTTPException(status_code=exc.status_code, detail=detail) from exc
        items.append(item)
    return {"items": items, "week_count": len(items)}


def _check_version(report: WeeklyReports, expected: datetime) -> None:
    if report.updated_at != _naive_hk(expected):
        raise HTTPException(status_code=409, detail="周报已被其他编辑更新，请刷新后重试")


def _validate_publish_data(
    report: WeeklyReports,
    schools: list[WeeklyReportSchools],
    links_by_school: dict[int, list[WeeklyReportLinks]],
) -> None:
    errors = []
    if report.stage not in STAGES:
        errors.append("报告学段无效")
    for value, label in (
        (report.title, "标题"),
        (report.period_label, "周期"),
        (report.district_name, "地区"),
    ):
        if not value.strip():
            errors.append(f"{label}不能为空")
    visible_count = 0
    for school in schools:
        assert school.id is not None
        if school.stage != report.stage:
            errors.append(f"学校 ID {school.school_id} 的学段与报告不一致")
        if not school.school_name.strip():
            errors.append(f"学校 ID {school.school_id} 的校名不能为空")
        for link in links_by_school.get(school.id, []):
            if not link.is_excluded and link.source_present:
                visible_count += 1
                if not link.link_name.strip():
                    errors.append(f"链接 ID {link.id} 的名称不能为空")
    if visible_count == 0:
        errors.append("至少需要一个可见链接")
    if errors:
        raise HTTPException(status_code=422, detail="；".join(errors))


async def save_report(db: AsyncSession, report_id: int, payload: WeeklyReportContent, user_id: int) -> dict[str, Any]:
    report = await _report_or_none(db, report_id, lock=True)
    if report is None:
        raise HTTPException(status_code=404, detail="周报不存在")
    _check_version(report, payload.updated_at)
    schools, links_by_school = await _report_rows(db, report_id)
    school_map = {school.id: school for school in schools}
    if set(school_map) != {school.id for school in payload.schools}:
        raise HTTPException(status_code=422, detail="学校集合已变化，请刷新后再保存")
    for school_payload in payload.schools:
        school = school_map[school_payload.id]
        assert school.id is not None
        existing_links = {link.id: link for link in links_by_school.get(school.id, [])}
        if set(existing_links) != {link.id for link in school_payload.links}:
            raise HTTPException(status_code=422, detail="链接集合已变化，请刷新后再保存")

    report.title = payload.title
    report.period_label = payload.period_label
    report.district_name = payload.district_name
    for school_payload in payload.schools:
        school = school_map[school_payload.id]
        school.school_name = school_payload.school_name
        for link_payload in school_payload.links:
            link = next(link for link in links_by_school[school_payload.id] if link.id == link_payload.id)
            link.link_name = link_payload.link_name
            link.is_excluded = link_payload.is_excluded
    if report.status == "published":
        try:
            _validate_publish_data(report, schools, links_by_school)
        except HTTPException:
            await db.rollback()
            raise

    now = hk_now()
    report.updated_by = user_id
    report.updated_at = now
    if report.status == "published":
        report.content_modified_at = now
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return await get_admin_report(db, report_id)


async def publish_report(
    db: AsyncSession, report_id: int, expected_updated_at: datetime, user_id: int
) -> dict[str, Any]:
    report = await _report_or_none(db, report_id, lock=True)
    if report is None:
        raise HTTPException(status_code=404, detail="周报不存在")
    if report.status == "published":
        return await get_admin_report(db, report_id)
    _check_version(report, expected_updated_at)
    schools, links_by_school = await _report_rows(db, report_id)
    _validate_publish_data(report, schools, links_by_school)
    now = hk_now()
    report.status = "published"
    report.first_published_at = report.first_published_at or now
    report.content_modified_at = now
    report.updated_by = user_id
    report.updated_at = now
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return await get_admin_report(db, report_id)


async def withdraw_report(
    db: AsyncSession, report_id: int, expected_updated_at: datetime, user_id: int
) -> dict[str, Any]:
    report = await _report_or_none(db, report_id, lock=True)
    if report is None:
        raise HTTPException(status_code=404, detail="周报不存在")
    if report.status == "draft":
        return await get_admin_report(db, report_id)
    _check_version(report, expected_updated_at)
    report.status = "draft"
    report.updated_by = user_id
    report.updated_at = hk_now()
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return await get_admin_report(db, report_id)


async def delete_draft_reports(db: AsyncSession, items: list[WeeklyReportDeleteItem], user_id: int) -> dict[str, Any]:
    if not items:
        raise HTTPException(status_code=422, detail="至少选择一份草稿")
    ordered = sorted(items, key=lambda item: item.id)
    ids = [item.id for item in ordered]
    if len(ids) != len(set(ids)):
        raise HTTPException(status_code=422, detail="不能重复选择同一份周报")

    try:
        reports = list(
            (
                await db.exec(
                    select(WeeklyReports)
                    .where(col(WeeklyReports.id).in_(ids))
                    .order_by(col(WeeklyReports.id))
                    .with_for_update()
                )
            ).all()
        )
        report_map = {report.id: report for report in reports if report.id is not None}
        if set(report_map) != set(ids):
            raise HTTPException(status_code=404, detail="部分周报不存在，未删除任何内容")
        for item in ordered:
            report = report_map[item.id]
            _check_version(report, item.updated_at)
            if report.status != "draft" or report.first_published_at is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"周报 {item.id} 已发布或不是可删除草稿，未删除任何内容",
                )

        schools = list(
            (await db.exec(select(WeeklyReportSchools).where(col(WeeklyReportSchools.report_id).in_(ids)))).all()
        )
        school_ids = [school.id for school in schools if school.id is not None]
        links: list[WeeklyReportLinks] = []
        if school_ids:
            links = list(
                (
                    await db.exec(
                        select(WeeklyReportLinks).where(col(WeeklyReportLinks.report_school_id).in_(school_ids))
                    )
                ).all()
            )
        for link in links:
            await db.delete(link)
        for school in schools:
            await db.delete(school)
        for report in reports:
            await db.delete(report)
        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise
    return {"deleted_ids": ids, "deleted_count": len(ids), "deleted": True, "deleted_by": user_id}


async def delete_draft_report(
    db: AsyncSession, report_id: int, expected_updated_at: datetime, user_id: int
) -> dict[str, Any]:
    result = await delete_draft_reports(
        db,
        [WeeklyReportDeleteItem(id=report_id, updated_at=expected_updated_at)],
        user_id,
    )
    return {"id": report_id, "deleted": result["deleted"], "deleted_by": user_id}


def _public_week_conditions(
    start_date: Optional[date], end_date: Optional[date], stage: str, district: str
) -> list[Any]:
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=422, detail="结束日期不能早于开始日期")
    if stage and stage not in STAGES:
        raise HTTPException(status_code=422, detail="学段筛选无效")
    conditions: list[Any] = [WeeklyReports.status == "published"]
    # 周报周期为周一至周日；与所选日期范围有重叠即纳入。
    if start_date:
        conditions.append(col(WeeklyReports.week_start) >= start_date - timedelta(days=6))
    if end_date:
        conditions.append(col(WeeklyReports.week_start) <= end_date)
    if stage:
        conditions.append(WeeklyReports.stage == stage)
    if district:
        conditions.append(WeeklyReports.source_district == district)
    return conditions


async def list_public_weeks(
    db: AsyncSession,
    page: int = 1,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    stage: str = "",
    district: str = "",
) -> dict[str, Any]:
    conditions = _public_week_conditions(start_date, end_date, stage, district)
    total = int(
        (await db.exec(select(func.count(func.distinct(col(WeeklyReports.week_start)))).where(*conditions))).one()
    )
    pages = ceil(total / WEEKS_PER_PAGE) if total else 0
    if page < 1 or (pages and page > pages) or (not pages and page != 1):
        raise HTTPException(status_code=404, detail="分页不存在")
    weeks = list(
        (
            await db.exec(
                select(col(WeeklyReports.week_start))
                .distinct()
                .where(*conditions)
                .order_by(col(WeeklyReports.week_start).desc())
                .offset((page - 1) * WEEKS_PER_PAGE)
                .limit(WEEKS_PER_PAGE)
            )
        ).all()
    )
    reports: list[WeeklyReports] = []
    if weeks:
        reports = list(
            (
                await db.exec(
                    select(WeeklyReports)
                    .where(*conditions, col(WeeklyReports.week_start).in_(weeks))
                    .order_by(
                        col(WeeklyReports.week_start).desc(),
                        col(WeeklyReports.district_name),
                        col(WeeklyReports.stage).desc(),
                        col(WeeklyReports.id),
                    )
                )
            ).all()
        )
    reports_by_week: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        reports_by_week[report.week_start].append(_public_summary(report))
    return {
        "items": [
            {
                "week_start": week.isoformat(),
                "week_end": (week + timedelta(days=6)).isoformat(),
                "reports": reports_by_week[week],
            }
            for week in weeks
        ],
        "page": page,
        "page_size": WEEKS_PER_PAGE,
        "total": total,
        "pages": pages,
    }


async def list_public_districts(db: AsyncSession) -> list[str]:
    rows = list(
        (
            await db.exec(
                select(col(WeeklyReports.source_district))
                .distinct()
                .where(WeeklyReports.status == "published")
                .order_by(col(WeeklyReports.source_district))
            )
        ).all()
    )
    return list(rows)


async def list_public_week_choices(db: AsyncSession) -> list[date]:
    rows = list(
        (
            await db.exec(
                select(col(WeeklyReports.week_start))
                .distinct()
                .where(WeeklyReports.status == "published")
                .order_by(col(WeeklyReports.week_start).desc())
            )
        ).all()
    )
    return list(rows)


async def latest_public_reports(db: AsyncSession, limit: int = 2) -> dict[str, Any]:
    rows = list(
        (
            await db.exec(
                select(WeeklyReports)
                .where(WeeklyReports.status == "published")
                .order_by(col(WeeklyReports.first_published_at).desc(), col(WeeklyReports.id).desc())
                .limit(limit)
            )
        ).all()
    )
    return {"items": [_public_summary(report) for report in rows]}


async def get_public_report(db: AsyncSession, report_id: int) -> Optional[dict[str, Any]]:
    report = (
        await db.exec(select(WeeklyReports).where(WeeklyReports.id == report_id, WeeklyReports.status == "published"))
    ).first()
    if report is None:
        return None
    schools, links = await _report_rows(db, report_id)
    return _public_detail_data(report, schools, links)


async def list_public_sitemap_reports(db: AsyncSession) -> list[dict[str, Any]]:
    rows = list((await db.exec(select(WeeklyReports).where(WeeklyReports.status == "published"))).all())
    return [
        {
            "id": report.id,
            "lastmod": _hk_iso(report.content_modified_at or report.first_published_at),
        }
        for report in rows
    ]
