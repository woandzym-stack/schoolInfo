from datetime import date, datetime
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, field_validator


def _empty_to_none(value: Any) -> Any:
    return None if value == "" else value


OptionalDateQuery = Annotated[Optional[date], BeforeValidator(_empty_to_none)]
StageQuery = Literal["", "secondary", "primary"]


class WeeklyReportLinkEdit(BaseModel):
    id: int
    link_name: str = Field(default="", max_length=200)
    is_excluded: bool = False

    @field_validator("link_name")
    @classmethod
    def strip_link_name(cls, value: str) -> str:
        return value.strip()


class WeeklyReportSchoolEdit(BaseModel):
    id: int
    school_name: str = Field(default="", max_length=255)
    links: list[WeeklyReportLinkEdit] = Field(default_factory=list)

    @field_validator("school_name")
    @classmethod
    def strip_school_name(cls, value: str) -> str:
        return value.strip()


class WeeklyReportContent(BaseModel):
    updated_at: datetime
    title: str = Field(default="", max_length=160)
    period_label: str = Field(default="", max_length=80)
    district_name: str = Field(default="", max_length=50)
    schools: list[WeeklyReportSchoolEdit] = Field(default_factory=list)

    @field_validator("title", "period_label", "district_name")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class WeeklyReportVersion(BaseModel):
    updated_at: datetime


class WeeklyReportGenerate(BaseModel):
    start_date: Optional[date] = None
    end_date: Optional[date] = None


class WeeklyReportDeleteItem(BaseModel):
    id: int
    updated_at: datetime


class WeeklyReportBulkDelete(BaseModel):
    items: list[WeeklyReportDeleteItem] = Field(min_length=1, max_length=100)

    @field_validator("items")
    @classmethod
    def unique_ids(cls, items: list[WeeklyReportDeleteItem]) -> list[WeeklyReportDeleteItem]:
        ids = [item.id for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError("不能重复选择同一份周报")
        return items
