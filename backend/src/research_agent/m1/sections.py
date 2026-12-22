from contextlib import closing
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.picture.picture import PictureItem
from docling_core.types.doc.items.table.table import TableItem
from docling_core.types.doc.items.text import SectionHeaderItem, TextItem
from docling_core.types.io import DocumentStream

from research_agent.ingestion.docling_parser import positioned_elements


@dataclass
class ReadingBlock:
    kind: str
    text: str
    page: int | None
    bbox: list[float] | None


@dataclass
class ReadingSection:
    id: str
    title: str
    level: int
    start_page: int | None = None
    end_page: int | None = None
    blocks: list[ReadingBlock] = field(default_factory=list)

    def include_page(self, page: int) -> None:
        if page > 0:
            self.start_page = min(self.start_page or page, page)
            self.end_page = max(self.end_page or page, page)


def _needs_ocr(path: Path) -> bool:
    # A sparse text layer accompanying a bitmap may be just a printed page number.
    # A blank page or a text-only divider should not enable OCR for the document.
    with closing(pdfium.PdfDocument(path)) as pdf:
        for page_index in range(len(pdf)):
            with closing(pdf[page_index]) as page, closing(page.get_textpage()) as text:
                if len("".join(text.get_text_range().split())) >= 20:
                    continue
                if any(page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_IMAGE])):
                    return True
    return False


@lru_cache(maxsize=2)
def _converter(ocr: bool) -> DocumentConverter:
    # Each single-consumer worker can reuse one model pipeline per OCR policy.
    options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True)
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )


def _read_sections(document: DoclingDocument) -> tuple[list[ReadingSection], list[str]]:
    front = ReadingSection("front", "章前内容", 1)
    sections: list[ReadingSection] = []
    current = front
    missing_location = False
    for item, _ in document.iterate_items():
        if not isinstance(item, (TextItem, PictureItem, TableItem)):
            continue
        if item.label.value in {"page_header", "page_footer"}:
            continue
        if isinstance(item, SectionHeaderItem):
            if not item.text.strip():
                continue
            current = ReadingSection(
                f"s{len(sections) + 1}", item.text.strip(), max(item.level, 1)
            )
            sections.append(current)
        for index, element in enumerate(positioned_elements(item, document)):
            if not element.text.strip() and element.kind not in {
                "picture",
                "table",
                "formula",
            }:
                continue
            current.include_page(element.page_number)
            box = element.bbox
            if not element.page_number or box is None:
                missing_location = True
            if isinstance(item, SectionHeaderItem):
                continue
            # A multi-page table or image has one shared representation and several source anchors.
            text = (
                ""
                if index and isinstance(item, (TableItem, PictureItem))
                else element.text
            )
            current.blocks.append(
                ReadingBlock(
                    element.kind,
                    text,
                    element.page_number or None,
                    [box.left, box.top, box.right, box.bottom] if box else None,
                )
            )

    warnings = []
    if missing_location:
        warnings.append("部分内容缺少原文位置信息，请查看 PDF 核对。")
    if not sections:
        warnings.append("Docling 未识别到章节标题，请使用逐页阅读或 PDF 原文。")
    elif front.blocks:
        sections.insert(0, front)
    return sections, warnings


def parse_sections(path: Path) -> dict[str, Any]:
    ocr = _needs_ocr(path)
    # The native Docling backend can reject non-ASCII Windows paths. The in-memory
    # stream retains the exact PDF bytes and avoids the platform's filename codec.
    source = (
        path
        if str(path).isascii()
        else DocumentStream(name="paper.pdf", stream=BytesIO(path.read_bytes()))
    )
    result = _converter(ocr).convert(source)
    if result.status != ConversionStatus.SUCCESS:
        raise RuntimeError(f"Docling conversion ended with {result.status.value}")
    sections, warnings = _read_sections(result.document)
    return {
        "parser_version": version("docling"),
        "ocr_used": ocr,
        "warnings": warnings,
        "sections": [asdict(section) for section in sections],
    }
