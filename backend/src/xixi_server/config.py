from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for Xixi laboratory server.

    Security invariants:
    - Defaults to loopback binding (127.0.0.1:8000) for SSH tunnel / Tailscale access.
    - Never stores personal ChatGPT / Codex credentials.
    - Bearer authentication verifies against a SHA-256 hex digest in constant time.
    """

    model_config = SettingsConfigDict(
        env_prefix="XIXI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000, ge=1, le=65535)
    database_url: str = Field(
        default="postgresql://xixi:xixi@127.0.0.1:5432/xixi",
        description="PostgreSQL 17 connection URI (unique state source of truth).",
    )
    data_dir: Path = Field(
        default=Path("./xixi-data"),
        description="Root directory for server BlobStore and page render cache.",
    )
    server_token: str | None = Field(
        default=None,
        description="Optional raw bearer token; hashed in memory at startup if SHA-256 not set.",
    )
    server_token_sha256: str | None = Field(
        default=None,
        description="Preferred SHA-256 hex digest of the personal bearer token.",
    )
    default_space_slug: str = Field(default="default-research")
    default_space_name: str = Field(default="默认研究空间")
    default_space_goal: str = Field(default="个人科研论文阅读、实验记录对比与本机 Codex 协同分析")

    parser_backend: Literal["auto", "mineru", "docling", "pypdfium2"] = Field(default="auto")
    mineru_api_url: str | None = Field(default=None)
    docling_api_url: str | None = Field(default=None)
    parser_timeout_seconds: float = Field(default=180.0, gt=0)

    chat_lease_seconds: int = Field(default=90, ge=15, le=600)
    parse_lease_seconds: int = Field(default=300, ge=30, le=3600)
    max_upload_bytes: int = Field(default=150 * 1024 * 1024, ge=1024)
    allowed_cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "app://xixi",
        ]
    )

    @field_validator("server_token_sha256")
    @classmethod
    def _validate_sha256(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        cleaned = value.strip().lower()
        if len(cleaned) != 64 or any(c not in "0123456789abcdef" for c in cleaned):
            raise ValueError("XIXI_SERVER_TOKEN_SHA256 must be a 64-character lowercase hex digest")
        return cleaned

    def resolved_token_sha256(self) -> str:
        """Return the active SHA-256 digest used for constant-time Bearer validation."""
        if self.server_token_sha256:
            return self.server_token_sha256
        if self.server_token and self.server_token.strip():
            return hashlib.sha256(self.server_token.strip().encode("utf-8")).hexdigest()
        raise RuntimeError(
            "Server bearer authentication is mandatory: configure XIXI_SERVER_TOKEN_SHA256 "
            "or XIXI_SERVER_TOKEN before starting Xixi server."
        )
