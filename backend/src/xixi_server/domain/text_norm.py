from __future__ import annotations

import re
import unicodedata

_HYPHEN_LINEBREAK_RE = re.compile(r"([A-Za-z])-\s*\r?\n\s*([A-Za-z])")
_WHITESPACE_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


def normalize_pdf_text(text: str) -> str:
    """Normalize extracted PDF text with NFKC and cross-line English hyphen repair."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = _HYPHEN_LINEBREAK_RE.sub(r"\1\2", normalized)
    normalized = normalized.replace("\u00ad", "")  # soft hyphen
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    return normalized


def estimate_tokens(text: str) -> int:
    """Estimate token count for mixed Chinese/English technical documents."""
    if not text:
        return 0
    cjk_chars = len(_CJK_RE.findall(text))
    ascii_words = len(_WORD_RE.findall(text))
    remainder = max(0, len(text) - cjk_chars - ascii_words * 4)
    return max(1, int(cjk_chars * 1.2 + ascii_words * 1.3 + remainder * 0.25))


def quote_matches_source(quote: str, source_plain: str) -> bool:
    """Verify whether a citation quote is grounded in normalized source text."""
    q_norm = normalize_pdf_text(quote).lower()
    s_norm = normalize_pdf_text(source_plain).lower()
    if not q_norm or not s_norm:
        return False
    if q_norm in s_norm:
        return True
    # Strip lightweight punctuation variations (e.g., quotes/spaces around hyphens)
    q_compact = re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", q_norm)
    s_compact = re.sub(r"[^0-9a-z\u3400-\u9fff]+", "", s_norm)
    return len(q_compact) >= 6 and q_compact in s_compact
