from __future__ import annotations

from pathlib import Path
from typing import Any

from xixi_server.domain.text_norm import estimate_tokens, normalize_pdf_text
from xixi_server.storage.repository import (
    ParsedBlockInput,
    ParsedSectionInput,
    ParseResultPayload,
)

try:
    import pypdfium2 as pdfium
except ImportError:  # pragma: no cover
    pdfium = None  # type: ignore[assignment]


class PyPdfium2FallbackParser:
    """Deterministic page-based fallback parser and high-DPI page image renderer."""

    name = "pypdfium2_fallback"

    def is_available(self) -> bool:
        return pdfium is not None

    def parse(self, pdf_path: Path) -> ParseResultPayload:
        if pdfium is None:
            raise RuntimeError("pypdfium2 is not installed")
        if not pdf_path.is_file():
            raise FileNotFoundError(str(pdf_path))

        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            page_count = len(doc)
            sections: list[ParsedSectionInput] = []
            blocks: list[ParsedBlockInput] = []
            non_empty_pages = 0
            total_chars = 0

            for page_idx in range(page_count):
                page_num = page_idx + 1
                page = doc[page_idx]
                try:
                    textpage = page.get_textpage()
                    try:
                        raw_text = textpage.get_text_bounded() or ""
                    finally:
                        textpage.close()
                finally:
                    page.close()

                cleaned = normalize_pdf_text(raw_text)
                sections.append(
                    ParsedSectionInput(
                        order_index=page_idx,
                        level=1,
                        title=f"第 {page_num} 页",
                        page_start=page_num,
                        page_end=page_num,
                    )
                )
                if cleaned:
                    non_empty_pages += 1
                    total_chars += len(cleaned)
                    blocks.append(
                        ParsedBlockInput(
                            order_index=len(blocks),
                            section_order_index=page_idx,
                            block_type="paragraph",
                            label=f"Page {page_num}",
                            content_md=raw_text.strip() or cleaned,
                            content_plain=cleaned,
                            table_html=None,
                            page_start=page_num,
                            page_end=page_num,
                            bboxes=[{"page": page_num, "x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 1.0}],
                            token_estimate=estimate_tokens(cleaned),
                        )
                    )

            version_str = getattr(pdfium, "__version__", "4.x")
            if total_chars == 0:
                return ParseResultPayload(
                    parse_status="no_text_layer",
                    parser_name=self.name,
                    parser_version=str(version_str),
                    fallback_to_pages=True,
                    page_count=max(1, page_count),
                    parse_quality={
                        "total_pages": page_count,
                        "non_empty_pages": 0,
                        "total_chars": 0,
                        "warnings": [
                            "检测到该 PDF 无可提取文字层（可能为扫描件），仍可按页阅读与框选，需 OCR/MinerU 才能全文检索"
                        ],
                    },
                    sections=sections,
                    blocks=[],
                )

            return ParseResultPayload(
                parse_status="fallback_ready",
                parser_name=self.name,
                parser_version=str(version_str),
                fallback_to_pages=True,
                page_count=max(1, page_count),
                parse_quality={
                    "total_pages": page_count,
                    "non_empty_pages": non_empty_pages,
                    "total_chars": total_chars,
                    "warnings": [
                        "当前处于 pypdfium2 按页文本降级模式（未启用 MinerU/Docling 章节与整表结构树）"
                    ],
                },
                sections=sections,
                blocks=blocks,
            )
        finally:
            doc.close()


def render_pdf_page_png(pdf_path: Path, page_number: int, target_png: Path, dpi: int = 150) -> Path:
    """Render a pinned PDF page to a cached high-DPI PNG for figure/table visual inspection."""
    if pdfium is None:
        raise RuntimeError("pypdfium2 is not installed")
    if target_png.is_file():
        return target_png
    if page_number < 1:
        raise ValueError("page_number must be >= 1")

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        if page_number > len(doc):
            raise IndexError(f"Page {page_number} exceeds document page count {len(doc)}")
        page: Any = doc[page_number - 1]
        try:
            scale = dpi / 72.0
            bitmap = page.render(scale=scale)
            pil_image = bitmap.to_pil()
            target_png.parent.mkdir(parents=True, exist_ok=True)
            pil_image.save(target_png, format="PNG")
            return target_png
        finally:
            page.close()
    finally:
        doc.close()
