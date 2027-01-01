from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from xixi_server.api.deps import AppContainer, get_container, require_bearer_auth
from xixi_server.schemas.chat import (
    ChatRunOut,
    ChatSessionCreate,
    ChatSessionOut,
    RunCancelResponse,
    RunCompleteRequest,
    RunCompleteResponse,
    RunFailRequest,
    RunHeartbeatRequest,
    RunHeartbeatResponse,
    RunPrepareRequest,
    RunPrepareResponse,
    RunPreviewRequest,
    RunPreviewResponse,
    SessionDetailResponse,
)

router = APIRouter(prefix="/api/v1", tags=["chat"], dependencies=[Depends(require_bearer_auth)])


@router.post("/spaces/{space_id}/sessions", response_model=ChatSessionOut, status_code=201)
def create_session(
    space_id: UUID,
    req: ChatSessionCreate,
    container: AppContainer = Depends(get_container),
) -> ChatSessionOut:
    return container.repo.create_session(space_id, req)


@router.get("/spaces/{space_id}/sessions", response_model=list[ChatSessionOut])
def list_sessions(
    space_id: UUID,
    container: AppContainer = Depends(get_container),
) -> list[ChatSessionOut]:
    return container.repo.list_sessions(space_id)


@router.get("/sessions/{session_id}", response_model=SessionDetailResponse)
def get_session_detail(
    session_id: UUID,
    container: AppContainer = Depends(get_container),
) -> SessionDetailResponse:
    return container.repo.get_session_detail(session_id)


@router.post("/sessions/{session_id}/runs/preview", response_model=RunPreviewResponse)
def preview_run(
    session_id: UUID,
    req: RunPreviewRequest,
    container: AppContainer = Depends(get_container),
) -> RunPreviewResponse:
    return container.repo.preview_run(session_id, req)


@router.post("/sessions/{session_id}/runs/prepare", response_model=RunPrepareResponse, status_code=201)
def prepare_run(
    session_id: UUID,
    req: RunPrepareRequest,
    container: AppContainer = Depends(get_container),
) -> RunPrepareResponse:
    return container.repo.prepare_run(
        session_id,
        req,
        lease_seconds=container.settings.chat_lease_seconds,
    )


@router.post("/runs/{run_id}/heartbeat", response_model=RunHeartbeatResponse)
def heartbeat_run(
    run_id: UUID,
    req: RunHeartbeatRequest,
    container: AppContainer = Depends(get_container),
) -> RunHeartbeatResponse:
    return container.repo.heartbeat_run(
        run_id,
        req,
        lease_seconds=container.settings.chat_lease_seconds,
    )


@router.post("/runs/{run_id}/complete", response_model=RunCompleteResponse)
def complete_run(
    run_id: UUID,
    req: RunCompleteRequest,
    container: AppContainer = Depends(get_container),
) -> RunCompleteResponse:
    return container.repo.complete_run(run_id, req)


@router.post("/runs/{run_id}/fail", response_model=ChatRunOut)
def fail_run(
    run_id: UUID,
    req: RunFailRequest,
    container: AppContainer = Depends(get_container),
) -> ChatRunOut:
    return container.repo.fail_run(run_id, req)


@router.post("/runs/{run_id}/cancel", response_model=RunCancelResponse)
def cancel_run(
    run_id: UUID,
    container: AppContainer = Depends(get_container),
) -> RunCancelResponse:
    return container.repo.cancel_run(run_id)
