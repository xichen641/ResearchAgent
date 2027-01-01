from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from xixi_server import __version__
from xixi_server.api.deps import AppContainer, get_container, require_bearer_auth
from xixi_server.schemas.common import (
    SystemInfoResponse,
    WorkspaceViewStateOut,
    WorkspaceViewStateUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["system"], dependencies=[Depends(require_bearer_auth)])


@router.get("/system/info", response_model=SystemInfoResponse)
def get_system_info(container: AppContainer = Depends(get_container)) -> SystemInfoResponse:
    pg_ok, pg_version = container.repo.check_health()
    default_space = container.repo.ensure_default_space(
        container.settings.default_space_slug,
        container.settings.default_space_name,
        container.settings.default_space_goal,
    )
    return SystemInfoResponse(
        service="xixi-server",
        version=__version__,
        pg_connected=pg_ok,
        pg_version=pg_version,
        retrieval_mode="pg_lexical_only",
        parser=container.parser_registry.availability(),
        default_space=default_space,
    )


@router.get("/spaces/{space_id}/view-state", response_model=WorkspaceViewStateOut)
def get_view_state(
    space_id: UUID,
    container: AppContainer = Depends(get_container),
) -> WorkspaceViewStateOut:
    return container.repo.get_view_state(space_id)


@router.put("/spaces/{space_id}/view-state", response_model=WorkspaceViewStateOut)
def put_view_state(
    space_id: UUID,
    payload: WorkspaceViewStateUpdate,
    container: AppContainer = Depends(get_container),
) -> WorkspaceViewStateOut:
    return container.repo.put_view_state(space_id, payload)
