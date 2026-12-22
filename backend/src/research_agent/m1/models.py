from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "m1_project"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text, default="")


class Paper(Base):
    __tablename__ = "m1_paper_version"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    filename: Mapped[str] = mapped_column(Text)
    page_count: Mapped[int] = mapped_column(Integer)


class Material(Base):
    __tablename__ = "m1_project_material"
    project_id: Mapped[str] = mapped_column(
        ForeignKey("m1_project.id"), primary_key=True
    )
    paper_id: Mapped[str] = mapped_column(
        ForeignKey("m1_paper_version.id"), primary_key=True
    )


class SchemaRevision(Base):
    __tablename__ = "m1_schema_revision"
    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)


class ParseJob(Base):
    __tablename__ = "m1_parse_job"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'ready', 'failed')"),
    )
    paper_id: Mapped[str] = mapped_column(ForeignKey(Paper.id), primary_key=True)
    recipe: Mapped[str] = mapped_column(String(80), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[float | None] = mapped_column(Float)
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    error: Mapped[str | None] = mapped_column(Text)
