from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from xixi_server.config import Settings
from xixi_server.parsing.protocol import ParserRegistry
from xixi_server.security import verify_bearer_token
from xixi_server.storage.blob_store import BlobStore
from xixi_server.storage.repository import XixiRepository

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class AppContainer:
    settings: Settings
    token_sha256: str
    repo: XixiRepository
    blob_store: BlobStore
    parser_registry: ParserRegistry


def get_container(request: Request) -> AppContainer:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise RuntimeError("Application container is not initialized")
    return container


def require_bearer_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    container: AppContainer = Depends(get_container),
) -> None:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail={"code": "UNAUTHORIZED", "message": "Missing Bearer token"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not verify_bearer_token(credentials.credentials, container.token_sha256):
        raise HTTPException(
            status_code=401,
            detail={"code": "UNAUTHORIZED", "message": "Invalid Bearer token"},
            headers={"WWW-Authenticate": "Bearer"},
        )
