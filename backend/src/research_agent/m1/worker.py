import argparse
from collections.abc import Callable
import hashlib
import logging
import os
from pathlib import Path
from threading import Event, Thread
from time import sleep
from typing import Literal

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from research_agent.m1.jobs import (
    LEASE_SECONDS,
    Claim,
    claim_next,
    finish,
    renew,
    upgrade,
)

logger = logging.getLogger(__name__)


class OriginalUnavailable(Exception):
    pass


def _source(root: Path, claim: Claim) -> Path:
    source = root / (claim.sha256 + ".pdf")
    try:
        with source.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError as exc:
        raise OriginalUnavailable("无法读取论文原文件，请检查存储目录后重试") from exc
    if sha != claim.sha256:
        raise OriginalUnavailable("论文原文件 SHA-256 校验失败，请检查原件后重试")
    return source


def _heartbeat(sessions: sessionmaker[Session], claim: Claim, stop: Event) -> None:
    while not stop.wait(LEASE_SECONDS / 3):
        try:
            with sessions.begin() as session:
                owned = renew(session, claim)
            if not owned:
                break
        except SQLAlchemyError:
            logger.exception("Could not renew parse lease for %s", claim.paper_id)


def run_next(
    sessions: sessionmaker[Session],
    root: Path,
    parser: Callable[[Path], dict] | None = None,
) -> Literal["idle", "ready", "failed", "lost"]:
    with sessions.begin() as session:
        claim = claim_next(session)
    if claim is None:
        return "idle"

    logger.info("Parsing %s", claim.paper_id)
    stop = Event()
    heartbeat = Thread(target=_heartbeat, args=(sessions, claim, stop), daemon=True)
    heartbeat.start()
    result = None
    error = None
    try:
        source = _source(root, claim)
        if parser is None:
            from research_agent.m1.sections import parse_sections

            parser = parse_sections
        result = parser(source)
    except OriginalUnavailable as exc:
        error = str(exc)
        logger.warning("%s: %s", claim.paper_id, error)
    except Exception:
        error = "Docling 解析失败，请检查 Worker 日志和模型配置后重试"
        logger.exception("Docling failed for %s", claim.paper_id)
    finally:
        stop.set()
        heartbeat.join()

    with sessions.begin() as session:
        published = finish(session, claim, result, error)
    if not published:
        logger.warning("Discarded expired parse result for %s", claim.paper_id)
        return "lost"
    logger.info("Finished %s (%s)", claim.paper_id, "failed" if error else "ready")
    return "failed" if error else "ready"


def main() -> int:
    args = argparse.ArgumentParser(description="Run the M1 paper parsing worker")
    args.add_argument(
        "--drain",
        action="store_true",
        help="Process available papers and exit (nonzero if a parse failed)",
    )
    options = args.parse_args()
    logging.basicConfig(level=logging.INFO)
    database_url = os.environ.get("RESEARCH_M1_DATABASE_URL")
    root = os.environ.get("RESEARCH_M1_STORAGE_ROOT")
    if not database_url or not root:
        args.error("Set RESEARCH_M1_DATABASE_URL and RESEARCH_M1_STORAGE_ROOT")
        return 2
    engine = create_engine(database_url, pool_pre_ping=True)
    storage = Path(root).resolve()
    try:
        upgrade(engine)
        sessions = sessionmaker(engine)
        failed = False
        while True:
            try:
                outcome = run_next(sessions, storage)
            except SQLAlchemyError:
                if options.drain:
                    raise
                logger.exception("Cannot reach the M1 parsing queue")
                sleep(2)
                continue
            if outcome == "idle":
                if options.drain:
                    return int(failed)
                sleep(2)
            elif outcome == "failed":
                failed = True
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
