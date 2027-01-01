from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any
from uuid import UUID


def uuid7() -> UUID:
    """Generate a RFC 9562 UUIDv7 (48-bit Unix ms timestamp + 74 bits randomness)."""
    timestamp_ms = time.time_ns() // 1_000_000
    rand_bytes = os.urandom(10)
    rand_a = int.from_bytes(rand_bytes[:2], "big") & 0x0FFF
    rand_b = int.from_bytes(rand_bytes[2:], "big") & 0x3FFF_FFFF_FFFF_FFFF

    value = (timestamp_ms & 0xFFFF_FFFF_FFFF) << 80
    value |= 0x7 << 76
    value |= rand_a << 64
    value |= 0x2 << 62
    value |= rand_b
    return UUID(int=value)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_bearer_token(provided_token: str | None, expected_sha256: str) -> bool:
    """Verify a raw Bearer token against a stored SHA-256 digest in constant time."""
    if not provided_token:
        return False
    provided_digest = hashlib.sha256(provided_token.encode("utf-8")).hexdigest()
    return hmac.compare_digest(provided_digest, expected_sha256.lower())


def canonical_request_hash(payload: dict[str, Any]) -> str:
    """Deterministic SHA-256 digest for idempotency request-body verification."""
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
