from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx

from xixi_server.domain.text_norm import estimate_tokens, normalize_pdf_text
from xixi_server.parsing.protocol import ParserUnavailableError
from xixi_server.storage.repository import (
    ParsedBlockInput,
    ParsedSectionInput,
    ParseResultPayload,
)


def _map_structured_json(
    data: dict[str, Any],
    *,
    parser_name: str,
    default_version: str,
) -> ParseResultPayload:
    """Normalize MinerU / Docling structured JSON responses into Xixi document trees.

    Invariants:
    - Tables are stored as complete atomic `table` blocks (`content_md` + optional `table_html`),
      never truncated by byte prefix.
    """
    sections: list[ParsedSectionInput] = []
    raw_sections = data.get("sections") or []
    for idx, sec in enumerate(raw_sections):
        page_start = max(1, int(sec.get("page_start", 1)))
        page_end = max(page_start, int(sec.get("page_end", page_start)))
        sections.append(
            ParsedSectionInput(
                order_index=idx,
                level=max(1, int(sec.get("level", 1))),
                title=str(sec.get("title", f"Section {idx + 1}")).strip() or f"Section {idx + 1}",
                page_start=page_start,
                page_end=page_end,
                parent_order_index=sec.get("parent_order_index"),
            )
        )

    blocks: list[ParsedBlockInput] = []
    raw_blocks = data.get("blocks") or []
    for idx, blk in enumerate(raw_blocks):
        btype = str(blk.get("block_type", "paragraph"))
        if btype not in ("heading", "paragraph", "table", "figure", "caption", "equation"):
            btype = "paragraph"
        content_md = str(blk.get("content_md") or blk.get("text") or "")
        content_plain = normalize_pdf_text(str(blk.get("content_plain") or content_md))
        page_start = max(1, int(blk.get("page_start", 1)))
        page_end = max(page_start, int(blk.get("page_end", page_start)))
        sec_idx = blk.get("section_order_index")
        if sec_idx is not None and (not isinstance(sec_idx, int) or sec_idx < 0 or sec_idx >= len(sections)):
            sec_idx = None
        blocks.append(
            ParsedBlockInput(
                order_index=idx,
                section_order_index=sec_idx,
                block_type=btype,
                label=str(blk["label"]).strip() if blk.get("label") else None,
                content_md=content_md,
                content_plain=content_plain,
                table_html=str(blk["table_html"]) if blk.get("table_html") else None,
                page_start=page_start,
                page_end=page_end,
                bboxes=blk.get("bboxes"),
                token_estimate=estimate_tokens(content_md or content_plain),
            )
        )

    page_count = data.get("page_count")
    if page_count is None and blocks:
        page_count = max(b.page_end for b in blocks)

    return ParseResultPayload(
        parse_status="ready" if blocks else "no_text_layer",
        parser_name=parser_name,
        parser_version=str(data.get("parser_version") or default_version),
        fallback_to_pages=len(sections) == 0,
        page_count=int(page_count) if page_count else None,
        parse_quality={
            "sections_count": len(sections),
            "blocks_count": len(blocks),
            "tables_count": sum(1 for b in blocks if b.block_type == "table"),
            "figures_count": sum(1 for b in blocks if b.block_type == "figure"),
            "warnings": list(data.get("warnings") or []),
        },
        sections=sections,
        blocks=blocks,
    )


class MinerUHttpParser:
    """Adapter for an isolated MinerU GPU HTTP parser service on the lab server."""

    name = "mineru"

    def __init__(self, api_url: str | None, timeout_seconds: float = 180.0) -> None:
        self.api_url = api_url.rstrip("/") if api_url else None
        self.timeout_seconds = timeout_seconds

    def is_available(self) -> bool:
        if not self.api_url:
            return False
        try:
            resp = httpx.get(f"{self.api_url}/health", timeout=2.0)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def parse(self, pdf_path: Path) -> ParseResultPayload:
        if not self.api_url:
            raise ParserUnavailableError("XIXI_MINERU_API_URL is not configured")
        with pdf_path.open("rb") as handle:
            files = {"file": (pdf_path.name, handle, "application/pdf")}
            resp = httpx.post(
                f"{self.api_url}/parse",
                files=files,
                timeout=self.timeout_seconds,
            )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict):
            raise ValueError("MinerU service returned non-object payload")
        return _map_structured_json(payload, parser_name=self.name, default_version="mineru-http")


class DoclingHttpParser:
    """Adapter for an isolated Docling GPU HTTP parser service on the lab server."""

    name = "docling"

    def __init__(self, api_url: str | None, timeout_seconds: float = 180.0) -> None:
        self.api_url = api_url.rstrip("/") if api_url else None
        self.timeout_seconds = timeout_seconds

    def is_available(self) -> bool:
        if not self.api_url:
            return False
        try:
            resp = httpx.get(f"{self.api_url}/health", timeout=2.0)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def parse(self, pdf_path: Path) -> ParseResultPayload:
        if not self.api_url:
            raise ParserUnavailableError("XIXI_DOCLING_API_URL is not configured")
        with pdf_path.open("rb") as handle:
            files = {"file": (pdf_path.name, handle, "application/pdf")}
            resp = httpx.post(
                f"{self.api_url}/parse",
                files=files,
                timeout=self.timeout_seconds,
            )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict):
            raise ValueError("Docling service returned non-object payload")
        return _map_structured_json(payload, parser_name=self.name, default_version="docling-http")
