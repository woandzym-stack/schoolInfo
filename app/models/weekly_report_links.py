from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlmodel import Field, SQLModel


class WeeklyReportLinks(SQLModel, table=True):
    """周报链接快照；规范化 URL 以原始 UTF-8 字节参与永久去重。"""

    __tablename__ = "weekly_report_links"
    __table_args__ = (
        UniqueConstraint("school_id", "normalized_url", name="uq_weekly_link_identity"),
        Index("idx_weekly_links_report_school", "report_school_id", "id"),
    )

    id: Optional[int] = Field(default=None, sa_column=Column("id", Integer, primary_key=True, autoincrement=True))
    report_school_id: int = Field(sa_column=Column("report_school_id", Integer, nullable=False))
    school_id: int = Field(sa_column=Column("school_id", Integer, nullable=False))
    change_id: int = Field(sa_column=Column("change_id", Integer, nullable=False))
    url: str = Field(sa_column=Column("url", String(500), nullable=False))
    normalized_url: bytes = Field(sa_column=Column("normalized_url", mysql.VARBINARY(2000), nullable=False))
    link_name: str = Field(default="", sa_column=Column("link_name", String(200), nullable=False))
    detected_at: datetime = Field(sa_column=Column("detected_at", DateTime, nullable=False))
    is_excluded: bool = Field(default=False, sa_column=Column("is_excluded", Boolean, nullable=False))
    source_present: bool = Field(default=True, sa_column=Column("source_present", Boolean, nullable=False))
    created_at: datetime = Field(sa_column=Column("created_at", DateTime, nullable=False))
    updated_at: datetime = Field(sa_column=Column("updated_at", DateTime, nullable=False))
