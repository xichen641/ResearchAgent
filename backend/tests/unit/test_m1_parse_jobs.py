from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier, Event

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker

from research_agent.m1 import jobs, worker
from research_agent.m1.models import Base, Material, Paper, ParseJob, Project


@pytest.fixture
def existing_paper(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'm1.sqlite'}")
    for model in (Project, Paper, Material):
        Base.metadata.tables[model.__tablename__].create(engine)
    sessions = sessionmaker(engine)
    original = b"unchanged original file"
    digest = sha256(original).hexdigest()
    with sessions.begin() as session:
        session.add(Paper(id="old", filename="old.pdf", sha256=digest, page_count=1))
    source = tmp_path / (digest + ".pdf")
    source.write_bytes(original)
    yield engine, sessions, source
    engine.dispose()


def test_upgrade_backfills_only_missing_jobs_and_upload_is_atomic(existing_paper):
    engine, sessions, source = existing_paper
    jobs.upgrade(engine)
    with sessions.begin() as session:
        assert jobs.get_job(session, "old").status == "queued"
        jobs.enqueue(session, "old")
        claim = jobs.claim_next(session)
        assert claim is not None
        assert jobs.finish(session, claim, {"sections": []}, None)
    jobs.upgrade(engine)
    with sessions() as session:
        assert jobs.get_job(session, "old").result == {"sections": []}
        assert session.scalar(select(func.count()).select_from(ParseJob)) == 1
        paper = Paper(id="new", filename="a.pdf", sha256="a" * 64, page_count=1)
        session.add(paper)
        session.flush()
        jobs.enqueue(session, "new")
        session.rollback()
        assert session.get(Paper, "new") is None
        assert session.get(ParseJob, ("new", jobs.RECIPE)) is None
    assert source.read_bytes() == b"unchanged original file"


def test_concurrent_claim_expiry_and_stale_publication(existing_paper):
    engine, sessions, _ = existing_paper
    jobs.upgrade(engine)
    barrier = Barrier(3)

    def claim_in_worker():
        barrier.wait(timeout=5)
        with sessions.begin() as session:
            return jobs.claim_next(session)

    with ThreadPoolExecutor(max_workers=3) as pool:
        claims = [
            future.result()
            for future in [pool.submit(claim_in_worker) for _ in range(3)]
        ]
    successful = [claim for claim in claims if claim is not None]
    assert len(successful) == 1
    old = successful[0]
    with sessions.begin() as session:
        assert jobs.renew(session, old)
        session.execute(update(ParseJob).values(lease_until=0))
        assert not jobs.renew(session, old)
        new = jobs.claim_next(session)
        assert new is not None and new.token != old.token
        assert not jobs.finish(session, old, {"stale": True}, None)
        assert jobs.finish(session, new, {"new": True}, None)
        assert not jobs.finish(session, old, None, "stale")
        assert jobs.retry_failed(session, "old").result == {"new": True}
    with sessions.begin() as session:
        assert jobs.claim_next(session) is None


def test_hash_and_conversion_failure_retry_and_heartbeat(existing_paper, monkeypatch):
    engine, sessions, source = existing_paper
    jobs.upgrade(engine)
    original = source.read_bytes()
    source.write_bytes(b"wrong")

    def must_not_parse(_):
        pytest.fail("Corrupt original reached the parser")

    assert worker.run_next(sessions, source.parent, must_not_parse) == "failed"
    with sessions.begin() as session:
        assert "SHA-256" in jobs.get_job(session, "old").error
        assert jobs.retry_failed(session, "old").status == "queued"
        assert jobs.retry_failed(session, "old").status == "queued"
    source.write_bytes(original)

    def fail_conversion(_):
        raise RuntimeError("private model path")

    assert worker.run_next(sessions, source.parent, fail_conversion) == "failed"
    with sessions.begin() as session:
        assert "private model path" not in jobs.get_job(session, "old").error
        assert jobs.retry_failed(session, "old").error is None

    renewed = Event()
    real_renew = jobs.renew

    def observe_renew(session, claim):
        owned = real_renew(session, claim)
        if owned:
            renewed.set()
        return owned

    monkeypatch.setattr(worker, "renew", observe_renew)
    monkeypatch.setattr(worker, "LEASE_SECONDS", 0.09)

    def parse(path):
        assert path.read_bytes() == original
        assert renewed.wait(timeout=4)
        with sessions.begin() as other_session:
            assert jobs.claim_next(other_session) is None
        return {"sections": [{"title": "Introduction"}]}

    assert worker.run_next(sessions, source.parent, parse) == "ready"
    with sessions() as session:
        job = jobs.get_job(session, "old")
        assert job.result == {"sections": [{"title": "Introduction"}]}
        assert job.error is job.lease_until is job.token is None
    assert worker.run_next(sessions, source.parent, parse) == "idle"
