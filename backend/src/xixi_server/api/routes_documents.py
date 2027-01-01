from __future__ import annotations

import re
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse

from xixi_server.api.deps import AppContainer, get_container, require_bearer_auth
from xixi_server.parsing.pypdfium2_parser import render_pdf_page_png
from xixi_server.parsing.worker import process_one_parse_job
from xixi_server.schemas.documents import (
    DocumentBlocksResponse,
    DocumentImportResponse,
    DocumentOut,
    DocumentOutlineResponse,
    PaperExcerptCreate,
    PaperExcerptOut,
    ParseJobOut,
    ReparseRequest,
    SearchBlocksRequest,
    SearchBlocksResponse,
    SoftDeleteDocumentResponse,
)

router = APIRouter(prefix="/api/v1", tags=["documents"], dependencies=[Depends(require_bearer_auth)])

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


@router.post("/spaces/{space_id}/documents/import", response_model=DocumentImportResponse, status_code=201)
async def import_document(
    space_id: UUID,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    parse_now: bool = Query(default=False, description="Optionally run ingest synchronously for dev/testing"),
    container: AppContainer = Depends(get_container),
) -> DocumentImportResponse:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail={"code": "EMPTY_FILE", "message": "上传文件为空"})
    if len(raw) > container.settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail={"code": "FILE_TOO_LARGE", "message": "PDF 文件超过最大上传限制"},
        )
    if not raw.startswith(b"%PDF"):
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_PDF", "message": "文件不是有效的 PDF（缺少 %PDF 头）"},
        )

    filename = Path(file.filename or "document.pdf").name
    resolved_title = (title or "").strip() or Path(filename).stem
    stored = container.blob_store.put_pdf(raw)
    parser_id = container.parser_registry.default_parser_id()

    result = container.repo.import_document(
        space_id=space_id,
        title=resolved_title,
        original_filename=filename,
        sha256=stored.sha256,
        blob_relpath=stored.relpath,
        byte_size=stored.byte_size,
        parser_id=parser_id,
    )
    if parse_now:
        process_one_parse_job(
            container.repo,
            container.blob_store,
            container.parser_registry,
            lease_seconds=container.settings.parse_lease_seconds,
        )
        updated_ver = container.repo.get_document_version(result.version.id)
        docs = container.repo.list_documents(space_id, include_deleted=True)
        updated_doc = next((d for d in docs if d.id == result.document.id), result.document)
        result = DocumentImportResponse(
            document=updated_doc,
            version=updated_ver,
            parse_job=updated_doc.latest_parse_job or result.parse_job,
            deduplicated=result.deduplicated,
        )
    return result


@router.get("/spaces/{space_id}/documents", response_model=list[DocumentOut])
def list_documents(
    space_id: UUID,
    include_deleted: bool = Query(default=False),
    container: AppContainer = Depends(get_container),
) -> list[DocumentOut]:
    return container.repo.list_documents(space_id, include_deleted=include_deleted)


@router.get("/document-versions/{version_id}/pdf")
def stream_document_pdf(
    version_id: UUID,
    range_header: str | None = Header(default=None, alias="Range"),
    container: AppContainer = Depends(get_container),
) -> Response:
    ver = container.repo.get_document_version(version_id)
    if not container.blob_store.exists(ver.blob_relpath):
        raise HTTPException(
            status_code=404,
            detail={"code": "BLOB_MISSING", "message": "服务器上缺少该版本的 PDF 原件文件"},
        )
    pdf_path = container.blob_store.resolve_path(ver.blob_relpath)
    file_size = pdf_path.stat().st_size

    common_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=3600",
        "ETag": f'"{ver.sha256}"',
        "X-Document-Version-Id": str(ver.id),
    }

    if not range_header:
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            headers=common_headers,
        )

    match = _RANGE_RE.match(range_header.strip())
    if not match:
        raise HTTPException(
            status_code=416,
            detail={"code": "INVALID_RANGE", "message": "Unsupported Range header"},
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        raise HTTPException(
            status_code=416,
            detail={"code": "INVALID_RANGE", "message": "Empty byte range"},
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    if not start_str:
        suffix = int(end_str)
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1

    if start >= file_size or end < start:
        raise HTTPException(
            status_code=416,
            detail={"code": "RANGE_NOT_SATISFIABLE", "message": "Requested byte range out of bounds"},
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    end = min(end, file_size - 1)
    chunk = container.blob_store.read_range(ver.blob_relpath, start, end)
    return Response(
        content=chunk,
        status_code=206,
        media_type="application/pdf",
        headers={
            **common_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(len(chunk)),
        },
    )


@router.get("/document-versions/{version_id}/outline", response_model=DocumentOutlineResponse)
def get_document_outline(
    version_id: UUID,
    container: AppContainer = Depends(get_container),
) -> DocumentOutlineResponse:
    return container.repo.get_document_outline(version_id)


@router.get("/document-versions/{version_id}/blocks", response_model=DocumentBlocksResponse)
def get_document_blocks(
    version_id: UUID,
    section_id: UUID | None = Query(default=None),
    page: int | None = Query(default=None, ge=1),
    around_block_id: UUID | None = Query(default=None),
    radius: int = Query(default=2, ge=0, le=20),
    container: AppContainer = Depends(get_container),
) -> DocumentBlocksResponse:
    return container.repo.get_document_blocks(
        version_id,
        section_id=section_id,
        page=page,
        around_block_id=around_block_id,
        radius=radius,
    )


@router.get("/document-versions/{version_id}/pages/{page}/image")
def get_document_page_image(
    version_id: UUID,
    page: int,
    dpi: int = Query(default=150, ge=72, le=300),
    container: AppContainer = Depends(get_container),
) -> FileResponse:
    if page < 1:
        raise HTTPException(status_code=400, detail={"code": "INVALID_PAGE", "message": "页码必须 >= 1"})
    ver = container.repo.get_document_version(version_id)
    if not container.blob_store.exists(ver.blob_relpath):
        raise HTTPException(status_code=404, detail={"code": "BLOB_MISSING", "message": "PDF 原件不存在"})
    pdf_path = container.blob_store.resolve_path(ver.blob_relpath)
    cache_png = container.blob_store.page_image_cache_path(ver.sha256, page, dpi=dpi)
    try:
        rendered = render_pdf_page_png(pdf_path, page, cache_png, dpi=dpi)
    except IndexError as exc:
        raise HTTPException(status_code=404, detail={"code": "PAGE_OUT_OF_RANGE", "message": str(exc)}) from exc
    return FileResponse(path=rendered, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/spaces/{space_id}/search/blocks", response_model=SearchBlocksResponse)
def search_blocks(
    space_id: UUID,
    req: SearchBlocksRequest,
    container: AppContainer = Depends(get_container),
) -> SearchBlocksResponse:
    return container.repo.search_blocks(space_id, req)


@router.post("/spaces/{space_id}/excerpts", response_model=PaperExcerptOut, status_code=201)
def create_excerpt(
    space_id: UUID,
    req: PaperExcerptCreate,
    container: AppContainer = Depends(get_container),
) -> PaperExcerptOut:
    return container.repo.create_excerpt(space_id, req)


@router.get("/spaces/{space_id}/excerpts", response_model=list[PaperExcerptOut])
def list_excerpts(
    space_id: UUID,
    document_version_id: UUID | None = Query(default=None),
    container: AppContainer = Depends(get_container),
) -> list[PaperExcerptOut]:
    return container.repo.list_excerpts(space_id, document_version_id=document_version_id)


@router.post("/document-versions/{version_id}/reparse", response_model=ParseJobOut, status_code=202)
def reparse_document_version(
    version_id: UUID,
    req: ReparseRequest | None = None,
    parse_now: bool = Query(default=False),
    container: AppContainer = Depends(get_container),
) -> ParseJobOut:
    parser_id = (req.parser_id if req and req.parser_id else None) or container.parser_registry.default_parser_id()
    job = container.repo.enqueue_reparse(version_id, parser_id)
    if parse_now:
        process_one_parse_job(
            container.repo,
            container.blob_store,
            container.parser_registry,
            lease_seconds=container.settings.parse_lease_seconds,
        )
    return job


@router.delete("/documents/{document_id}", response_model=SoftDeleteDocumentResponse)
def soft_delete_document(
    document_id: UUID,
    container: AppContainer = Depends(get_container),
) -> SoftDeleteDocumentResponse:
    return container.repo.soft_delete_document(document_id)
