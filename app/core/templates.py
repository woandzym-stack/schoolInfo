from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi.templating import Jinja2Templates

from app.core.config import settings


def hk_datetime(value: str | None) -> str:
    if not value:
        return "—"
    parsed = datetime.fromisoformat(value)
    return parsed.strftime("%Y-%m-%d %H:%M")


def hk_date(value: str | None) -> str:
    if not value:
        return "—"
    parsed = datetime.fromisoformat(value)
    return f"{parsed.year}年{parsed.month}月{parsed.day}日"


def update_page_url(page: int, keyword: str = "", stage: str = "", filters: dict[str, str] | None = None) -> str:
    params: dict[str, str | int] = {"page": page}
    if keyword:
        params["keyword"] = keyword
    if stage:
        params["stage"] = stage
    for key, value in (filters or {}).items():
        if value:
            params[key] = value
    query = urlencode(params)
    return f"/updates?{query}" if query else "/updates"


def weekly_page_url(page: int, filters: dict[str, str] | None = None) -> str:
    params: dict[str, str | int] = {}
    for key in ("start_date", "end_date", "all_time", "district", "stage"):
        value = (filters or {}).get(key, "")
        if value:
            params[key] = value
    if page > 1:
        params["page"] = page
    query = urlencode(params)
    return f"/weekly?{query}" if query else "/weekly"


templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
templates.env.globals["site_base_url"] = settings.SITE_BASE_URL
templates.env.globals["update_page_url"] = update_page_url
templates.env.globals["weekly_page_url"] = weekly_page_url
templates.env.filters["hk_datetime"] = hk_datetime
templates.env.filters["hk_date"] = hk_date
