from dataclasses import dataclass
from time import time
from uuid import uuid4

from sqlalchemy import Engine, and_, func, insert, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from research_agent.m1.models import (
    Base,
    Material,
    Paper,
    ParseJob,
    Project,
    SchemaRevision,
)

RECIPE = "docling-sections-v1"
LEASE_SECONDS = 120


def _job_insert(dialect: str):
    if dialect == "postgresql":
        return pg_insert(ParseJob)
    if dialect == "sqlite":
        return sqlite_insert(ParseJob)
    raise ValueError(f"Unsupported M1 database dialect: {dialect}")


def upgrade(engine: Engine) -> None:
    """Upgrade either a new or pre-sections M1 database, including existing papers."""
    with engine.begin() as conn:
        dialect = engine.dialect.name
        if dialect == "postgresql":
            # Serialize first-time DDL from an API and worker starting together.
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(194801, 1)")
        elif dialect == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        schema = Base.metadata.tables
        schema[SchemaRevision.__tablename__].create(conn, checkfirst=True)
        version = conn.scalar(select(func.max(SchemaRevision.version))) or 0
        if version > 2:
            raise RuntimeError(f"M1 database revision {version} is too new")
        if version < 1:
            for model in (Project, Paper, Material):
                schema[model.__tablename__].create(conn, checkfirst=True)
            conn.execute(insert(SchemaRevision).values(version=1))
        if version < 2:
            schema[ParseJob.__tablename__].create(conn, checkfirst=True)
            conn.execute(insert(SchemaRevision).values(version=2))

        missing = select(Paper.id, literal(RECIPE), literal("queued")).where(
            ~select(ParseJob.paper_id)
            .where(ParseJob.paper_id == Paper.id, ParseJob.recipe == RECIPE)
            .exists()
        )
        conn.execute(
            _job_insert(dialect)
            .from_select(["paper_id", "recipe", "status"], missing)
            .on_conflict_do_nothing(index_elements=["paper_id", "recipe"])
        )


def enqueue(session: Session, paper_id: str) -> None:
    session.execute(
        _job_insert(session.get_bind().dialect.name)
        .values(paper_id=paper_id, recipe=RECIPE, status="queued")
        .on_conflict_do_nothing(index_elements=["paper_id", "recipe"])
    )


def get_job(session: Session, paper_id: str) -> ParseJob:
    return session.get_one(ParseJob, (paper_id, RECIPE), populate_existing=True)


def retry_failed(session: Session, paper_id: str) -> ParseJob:
    session.execute(
        update(ParseJob)
        .where(
            ParseJob.paper_id == paper_id,
            ParseJob.recipe == RECIPE,
            ParseJob.status == "failed",
        )
        .values(status="queued", error=None)
    )
    return get_job(session, paper_id)


@dataclass(frozen=True)
class Claim:
    paper_id: str
    sha256: str
    token: str


def claim_next(session: Session) -> Claim | None:
    now = time()
    available = and_(
        ParseJob.recipe == RECIPE,
        or_(
            ParseJob.status == "queued",
            and_(ParseJob.status == "running", ParseJob.lease_until <= now),
        ),
    )
    candidate = (
        select(ParseJob.paper_id)
        .where(available)
        .order_by(ParseJob.created_at, ParseJob.paper_id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    token = str(uuid4())
    paper_id = session.scalar(
        update(ParseJob)
        .where(ParseJob.paper_id == candidate, available)
        .values(status="running", token=token, lease_until=now + LEASE_SECONDS)
        .returning(ParseJob.paper_id)
        .execution_options(synchronize_session=False)
    )
    if paper_id is None:
        return None
    return Claim(paper_id, session.get_one(Paper, paper_id).sha256, token)


def _owned(claim: Claim):
    return and_(
        ParseJob.paper_id == claim.paper_id,
        ParseJob.recipe == RECIPE,
        ParseJob.status == "running",
        ParseJob.token == claim.token,
        ParseJob.lease_until > time(),
    )


def renew(session: Session, claim: Claim) -> bool:
    return (
        session.scalar(
            update(ParseJob)
            .where(_owned(claim))
            .values(lease_until=time() + LEASE_SECONDS)
            .returning(ParseJob.paper_id)
        )
        is not None
    )


def finish(
    session: Session, claim: Claim, result: dict | None, error: str | None
) -> bool:
    return (
        session.scalar(
            update(ParseJob)
            .where(_owned(claim))
            .values(
                status="failed" if error else "ready",
                result=result,
                error=error,
                token=None,
                lease_until=None,
            )
            .returning(ParseJob.paper_id)
        )
        is not None
    )
