from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query

from xixi_server.api.deps import AppContainer, get_container, require_bearer_auth
from xixi_server.schemas.notes import (
    DraftConfirmRequest,
    DraftConfirmResponse,
    ResearchDraftOut,
    ResearchNoteCreate,
    ResearchNoteOut,
    ResearchNoteRevisionCreate,
)

router = APIRouter(prefix="/api/v1", tags=["notes"], dependencies=[Depends(require_bearer_auth)])


@router.post("/spaces/{space_id}/notes", response_model=ResearchNoteOut, status_code=201)
def create_note(
    space_id: UUID,
    req: ResearchNoteCreate,
    container: AppContainer = Depends(get_container),
) -> ResearchNoteOut:
    return container.repo.create_note(space_id, req)


@router.get("/spaces/{space_id}/notes", response_model=list[ResearchNoteOut])
def list_notes(
    space_id: UUID,
    container: AppContainer = Depends(get_container),
) -> list[ResearchNoteOut]:
    return container.repo.list_notes(space_id)


@router.post("/notes/{note_id}/revisions", response_model=ResearchNoteOut)
def add_note_revision(
    note_id: UUID,
    req: ResearchNoteRevisionCreate,
    container: AppContainer = Depends(get_container),
) -> ResearchNoteOut:
    return container.repo.add_note_revision(note_id, req)


@router.get("/spaces/{space_id}/drafts", response_model=list[ResearchDraftOut])
def list_drafts(
    space_id: UUID,
    status: str | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> list[ResearchDraftOut]:
    return container.repo.list_drafts(space_id, status=status)


@router.post("/drafts/{draft_id}/confirm", response_model=DraftConfirmResponse)
def confirm_draft(
    draft_id: UUID,
    req: DraftConfirmRequest,
    container: AppContainer = Depends(get_container),
) -> DraftConfirmResponse:
    return container.repo.confirm_draft(draft_id, req)


@router.post("/drafts/{draft_id}/dismiss", response_model=ResearchDraftOut)
def dismiss_draft(
    draft_id: UUID,
    container: AppContainer = Depends(get_container),
) -> ResearchDraftOut:
    return container.repo.dismiss_draft(draft_id)
