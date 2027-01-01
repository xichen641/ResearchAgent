from __future__ import annotations

from pathlib import Path
from typing import Protocol

from xixi_server.schemas.common import ParserAvailabilityOut
from xixi_server.storage.repository import ParseResultPayload


class PaperParser(Protocol):
    name: str

    def is_available(self) -> bool: ...
    def parse(self, pdf_path: Path) -> ParseResultPayload: ...


class ParserUnavailableError(RuntimeError):
    """Raised when a structured parser is disabled or unreachable."""


class ParserRegistry:
    """Orchestrates pluggable MinerU / Docling parsers with deterministic pypdfium2 fallback."""

    def __init__(
        self,
        *,
        configured_backend: str,
        mineru: PaperParser | None,
        docling: PaperParser | None,
        fallback: PaperParser,
    ) -> None:
        self.configured_backend = configured_backend
        self.mineru = mineru
        self.docling = docling
        self.fallback = fallback

    def availability(self) -> ParserAvailabilityOut:
        mineru_ok = bool(self.mineru and self.mineru.is_available())
        docling_ok = bool(self.docling and self.docling.is_available())
        pypdf_ok = self.fallback.is_available()

        active = "pypdfium2_fallback"
        if self.configured_backend == "mineru" and mineru_ok:
            active = "mineru"
        elif self.configured_backend == "docling" and docling_ok:
            active = "docling"
        elif self.configured_backend == "auto":
            if mineru_ok:
                active = "mineru"
            elif docling_ok:
                active = "docling"

        return ParserAvailabilityOut(
            configured_backend=self.configured_backend,
            mineru_available=mineru_ok,
            docling_available=docling_ok,
            pypdfium2_available=pypdf_ok,
            active_parser=active,
            fallback_only=(active == "pypdfium2_fallback"),
        )

    def default_parser_id(self) -> str:
        avail = self.availability()
        if avail.active_parser == "mineru":
            return "mineru_gpu"
        if avail.active_parser == "docling":
            return "docling_gpu"
        return "pypdfium2_fallback"

    def parse_with_fallback(self, pdf_path: Path, requested_parser_id: str) -> ParseResultPayload:
        """Run the requested structured parser; fall back cleanly to pypdfium2 when unavailable."""
        candidates: list[PaperParser] = []
        if requested_parser_id in ("mineru", "mineru_gpu") and self.mineru is not None:
            candidates.append(self.mineru)
        elif requested_parser_id in ("docling", "docling_gpu") and self.docling is not None:
            candidates.append(self.docling)
        elif requested_parser_id == "auto":
            if self.mineru is not None:
                candidates.append(self.mineru)
            if self.docling is not None:
                candidates.append(self.docling)

        fallback_reasons: list[str] = []
        for parser in candidates:
            if not parser.is_available():
                fallback_reasons.append(f"{parser.name} 未启用或不可达")
                continue
            try:
                return parser.parse(pdf_path)
            except Exception as exc:  # noqa: BLE001
                fallback_reasons.append(f"{parser.name} 解析失败已自动回退：{exc}")

        result = self.fallback.parse(pdf_path)
        if fallback_reasons:
            warnings = list(result.parse_quality.get("warnings", []))
            warnings.extend(fallback_reasons)
            result.parse_quality["warnings"] = warnings
            result.parse_quality["degraded_from"] = requested_parser_id
        return result
