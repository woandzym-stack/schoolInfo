from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint
from sqlmodel import Field, SQLModel


class WeeklyReportSchools(SQLModel, table=True):
    """周报中的单校快照；同校多个链接共享此记录。"""

    __tablename__ = "weekly_report_schools"
    __table_args__ = (UniqueConstraint("report_id", "school_id", name="uq_weekly_report_school"),)

    id: Optional[int] = Field(default=None, sa_column=Column("id", Integer, primary_key=True, autoincrement=True))
    report_id: int = Field(sa_column=Column("report_id", Integer, nullable=False))
    school_id: int = Field(sa_column=Column("school_id", Integer, nullable=False))
    school_name: str = Field(default="", sa_column=Column("school_name", String(255), nullable=False))
    stage: str = Field(sa_column=Column("stage", String(10), nullable=False))
    sort_order: int = Field(default=0, sa_column=Column("sort_order", Integer, nullable=False))
    created_at: datetime = Field(sa_column=Column("created_at", DateTime, nullable=False))
    updated_at: datetime = Field(sa_column=Column("updated_at", DateTime, nullable=False))
