from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from xixi_server.schemas.common import (
    BlockType,
    DocumentStatus,
    ParseJobStatus,
    ParseStatus,
    RetrievalMode,
    StrictModel,
)


class NormalizedRect(StrictModel):
    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)


class PageBBox(NormalizedRect):
    page: int = Field(ge=1)


class ParseJobOut(BaseModel):
    id: UUID
    document_version_id: UUID
    parser_id: str
    stage: str
    status: ParseJobStatus
    attempts: int
    max_attempts: int
    progress_current: int
    progress_total: int
    lease_expires_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DocumentVersionOut(BaseModel):
    id: UUID
    document_id: UUID
    version_number: int
    original_filename: str
    sha256: str
    blob_relpath: str
    byte_size: int
    page_count: int | None = None
    parse_status: ParseStatus
    parser_name: str
    parser_version: str
    pipeline_version: str
    fallback_to_pages: bool
    parse_quality: dict[str, Any] = Field(default_factory=dict)
    parse_error: str | None = None
    created_at: datetime


class DocumentOut(BaseModel):
    id: UUID
    space_id: UUID
    title: str
    authors: list[str] = Field(default_factory=list)
    status: DocumentStatus
    current_version_id: UUID | None = None
    current_version: DocumentVersionOut | None = None
    latest_parse_job: ParseJobOut | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class DocumentImportResponse(BaseModel):
    document: DocumentOut
    version: DocumentVersionOut
    parse_job: ParseJobOut
    deduplicated: bool = False


class DocumentSectionOut(BaseModel):
    id: UUID
    document_version_id: UUID
    parent_id: UUID | None = None
    level: int
    order_index: int
    title: str
    page_start: int
    page_end: int


class DocumentBlockOut(BaseModel):
    id: UUID
    document_version_id: UUID
    section_id: UUID | None = None
    order_index: int
    block_type: BlockType
    label: str | None = None
    content_md: str
    content_plain: str
    table_html: str | None = None
    page_start: int
    page_end: int
    bboxes: list[PageBBox] | None = None
    token_estimate: int


class DocumentOutlineResponse(BaseModel):
    document_version_id: UUID
    parse_status: ParseStatus
    parser_name: str
    fallback_to_pages: bool
    page_count: int | None = None
    warnings: list[str] = Field(default_factory=list)
    sections: list[DocumentSectionOut] = Field(default_factory=list)
    figures_and_tables: list[DocumentBlockOut] = Field(default_factory=list)


class DocumentBlocksResponse(BaseModel):
    document_version_id: UUID
    blocks: list[DocumentBlockOut] = Field(default_factory=list)


class PaperExcerptCreate(StrictModel):
    document_version_id: UUID
    block_id: UUID | None = None
    page_number: int = Field(ge=1)
    rects: list[NormalizedRect] = Field(min_length=1)
    quote_text: str = Field(min_length=1, max_length=20000)
    note: str = Field(default="", max_length=4000)


class PaperExcerptOut(BaseModel):
    id: UUID
    space_id: UUID
    document_version_id: UUID
    block_id: UUID | None = None
    page_number: int
    rects: list[NormalizedRect]
    quote_text: str
    normalized_quote: str
    note: str
    created_at: datetime


class SearchBlocksRequest(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    document_version_ids: list[UUID] | None = None
    limit: int = Field(default=10, ge=1, le=50)


class SearchBlockHit(BaseModel):
    block: DocumentBlockOut
    document_id: UUID
    document_title: str
    score: float
    matched_snippet: str


class SearchBlocksResponse(BaseModel):
    mode: RetrievalMode = "pg_lexical_only"
    degraded_reason: str | None = (
        "首版未配置 Embedding/Rerank 模型，当前使用服务器 PostgreSQL 全文词法检索"
    )
    query: str
    hits: list[SearchBlockHit] = Field(default_factory=list)


class ReparseRequest(StrictModel):
    parser_id: str | None = None


class SoftDeleteDocumentResponse(BaseModel):
    document_id: UUID
    status: DocumentStatus
    deleted_at: datetime
    blobs_preserved: bool = True
