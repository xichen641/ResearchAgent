"""Export Xixi FastAPI OpenAPI 3.1 schema without requiring a live PostgreSQL server."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))
sys.path.insert(0, str(ROOT / "backend"))

from xixi_server.config import Settings  # noqa: E402
from xixi_server.main import create_app  # noqa: E402
from tests.helpers.memory_repository import InMemoryXixiRepository  # noqa: E402


def main() -> int:
    out_path = ROOT / "client" / "shared" / "openapi.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        server_token="openapi-export-placeholder",
        data_dir=ROOT / ".tmp" / "openapi-data",
    )
    app = create_app(settings=settings, repo=InMemoryXixiRepository())
    schema = app.openapi()
    out_path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exported OpenAPI schema to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
