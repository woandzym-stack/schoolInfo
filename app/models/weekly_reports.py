from datetime import date, datetime
from typing import Optional

from sqlalchemy import Column, Date, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlmodel import Field, SQLModel


class WeeklyReports(SQLModel, table=True):
    """按所属周、来源地区与学段唯一确定的一份地区周报。"""

    __tablename__ = "weekly_reports"
    __table_args__ = (
        UniqueConstraint("week_start", "source_district", "stage", name="uq_weekly_report_identity"),
        Index("idx_weekly_reports_status_week", "status", "week_start", "id"),
        Index("idx_weekly_reports_status_first", "status", "first_published_at", "id"),
    )

    id: Optional[int] = Field(default=None, sa_column=Column("id", Integer, primary_key=True, autoincrement=True))
    week_start: date = Field(sa_column=Column("week_start", Date, nullable=False))
    source_district: str = Field(sa_column=Column("source_district", String(50), nullable=False))
    stage: str = Field(sa_column=Column("stage", String(10), nullable=False))
    source_run_id: int = Field(sa_column=Column("source_run_id", Integer, nullable=False))
    generated_at: datetime = Field(sa_column=Column("generated_at", mysql.DATETIME(fsp=6), nullable=False))
    title: str = Field(default="", sa_column=Column("title", String(160), nullable=False))
    period_label: str = Field(default="", sa_column=Column("period_label", String(80), nullable=False))
    district_name: str = Field(default="", sa_column=Column("district_name", String(50), nullable=False))
    status: str = Field(default="draft", sa_column=Column("status", String(20), nullable=False))
    first_published_at: Optional[datetime] = Field(
        default=None, sa_column=Column("first_published_at", mysql.DATETIME(fsp=6))
    )
    content_modified_at: Optional[datetime] = Field(
        default=None, sa_column=Column("content_modified_at", mysql.DATETIME(fsp=6))
    )
    created_by: int = Field(sa_column=Column("created_by", Integer, nullable=False))
    updated_by: int = Field(sa_column=Column("updated_by", Integer, nullable=False))
    created_at: datetime = Field(sa_column=Column("created_at", mysql.DATETIME(fsp=6), nullable=False))
    updated_at: datetime = Field(sa_column=Column("updated_at", mysql.DATETIME(fsp=6), nullable=False))
