from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from xixi_server import __version__
from xixi_server.api.deps import AppContainer
from xixi_server.api.routes_chat import router as chat_router
from xixi_server.api.routes_documents import router as documents_router
from xixi_server.api.routes_experiments import router as experiments_router
from xixi_server.api.routes_notes import router as notes_router
from xixi_server.api.routes_system import router as system_router
from xixi_server.config import Settings
from xixi_server.parsing.protocol import ParserRegistry
from xixi_server.parsing.worker import build_parser_registry
from xixi_server.storage.blob_store import BlobStore, LocalBlobStore
from xixi_server.storage.repository import RepositoryError, XixiRepository


def create_app(
    *,
    settings: Settings | None = None,
    repo: XixiRepository | None = None,
    blob_store: BlobStore | None = None,
    parser_registry: ParserRegistry | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    token_sha256 = cfg.resolved_token_sha256()
    resolved_blob_store = blob_store or LocalBlobStore(cfg.data_dir)
    resolved_registry = parser_registry or build_parser_registry(cfg)
    owned_pg_repo = None

    if repo is None:
        from xixi_server.storage.pg_repository import PostgresXixiRepository

        owned_pg_repo = PostgresXixiRepository(cfg.database_url)
        resolved_repo: XixiRepository = owned_pg_repo
    else:
        resolved_repo = repo

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.container = AppContainer(
            settings=cfg,
            token_sha256=token_sha256,
            repo=resolved_repo,
            blob_store=resolved_blob_store,
            parser_registry=resolved_registry,
        )
        try:
            resolved_repo.ensure_default_space(
                cfg.default_space_slug,
                cfg.default_space_name,
                cfg.default_space_goal,
            )
            yield
        finally:
            if owned_pg_repo is not None:
                owned_pg_repo.close()

    app = FastAPI(
        title="Xixi Lab Server API",
        version=__version__,
        description=(
            "Xixi v1 laboratory server core service (FastAPI + PostgreSQL 17 + BlobStore + "
            "pluggable MinerU/Docling PaperParser)."
        ),
        lifespan=lifespan,
    )
    # Initialize container eagerly so TestClient or ASGI tools inspecting app.state work immediately.
    app.state.container = AppContainer(
        settings=cfg,
        token_sha256=token_sha256,
        repo=resolved_repo,
        blob_store=resolved_blob_store,
        parser_registry=resolved_registry,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Range"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "ETag"],
    )

    @app.exception_handler(RepositoryError)
    async def _handle_repository_error(_request: Request, exc: RepositoryError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "xixi-server", "version": __version__}

    app.include_router(system_router)
    app.include_router(documents_router)
    app.include_router(experiments_router)
    app.include_router(notes_router)
    app.include_router(chat_router)
    return app


def run_api() -> None:
    cfg = Settings()
    app = create_app(settings=cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")
