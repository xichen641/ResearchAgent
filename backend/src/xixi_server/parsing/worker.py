from __future__ import annotations

import logging
import signal
import time
from typing import Any

from xixi_server.config import Settings
from xixi_server.parsing.protocol import ParserRegistry
from xixi_server.parsing.pypdfium2_parser import PyPdfium2FallbackParser
from xixi_server.parsing.structured_parsers import DoclingHttpParser, MinerUHttpParser
from xixi_server.storage.blob_store import BlobStore, LocalBlobStore
from xixi_server.storage.repository import XixiRepository

logger = logging.getLogger("xixi.worker_ingest")


def build_parser_registry(settings: Settings) -> ParserRegistry:
    return ParserRegistry(
        configured_backend=settings.parser_backend,
        mineru=MinerUHttpParser(settings.mineru_api_url, settings.parser_timeout_seconds),
        docling=DoclingHttpParser(settings.docling_api_url, settings.parser_timeout_seconds),
        fallback=PyPdfium2FallbackParser(),
    )


def process_one_parse_job(
    repo: XixiRepository,
    blob_store: BlobStore,
    registry: ParserRegistry,
    *,
    lease_seconds: int = 300,
) -> bool:
    """Claim and process a single queued parse_job. Returns True if a job was processed."""
    job = repo.claim_next_parse_job(lease_seconds=lease_seconds)
    if job is None:
        return False

    try:
        pdf_path = blob_store.resolve_path(job.blob_relpath)
        result = registry.parse_with_fallback(pdf_path, job.parser_id)
        repo.complete_parse_job(job.job_id, result)
        logger.info(
            "Parsed document_version=%s via %s status=%s blocks=%d",
            job.document_version_id,
            result.parser_name,
            result.parse_status,
            len(result.blocks),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Failed parse_job=%s version=%s", job.job_id, job.document_version_id)
        repo.fail_parse_job(
            job.job_id,
            error_code="PARSE_FAILED",
            error_message=str(exc)[:1000],
        )
    return True


def run_worker() -> None:
    """Standalone PG17 SKIP LOCKED ingest worker process."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    settings = Settings()
    from xixi_server.storage.pg_repository import PostgresXixiRepository

    repo = PostgresXixiRepository(settings.database_url)
    blob_store = LocalBlobStore(settings.data_dir)
    registry = build_parser_registry(settings)

    stop_requested = False

    def _handle_stop(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    logger.info(
        "worker-ingest started (backend=%s, active=%s)",
        settings.parser_backend,
        registry.availability().active_parser,
    )
    try:
        while not stop_requested:
            worked = process_one_parse_job(
                repo,
                blob_store,
                registry,
                lease_seconds=settings.parse_lease_seconds,
            )
            if not worked:
                repo.wait_for_parse_notification(timeout_seconds=2.0)
                if not stop_requested:
                    time.sleep(0.1)
    finally:
        repo.close()
        logger.info("worker-ingest stopped")
