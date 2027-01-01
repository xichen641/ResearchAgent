from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from tests.helpers.pdf_factory import make_text_pdf

from xixi_server.config import Settings
from xixi_server.main import create_app
from xixi_server.security import uuid7
from xixi_server.storage.pg_repository import PostgresXixiRepository

PG_TEST_URL = os.environ.get("XIXI_TEST_DATABASE_URL")


@pytest.mark.integration
@pytest.mark.skipif(not PG_TEST_URL, reason="Set XIXI_TEST_DATABASE_URL to run live PG17 tests")
def test_live_pg17_migrations_and_end_to_end_flow(tmp_path: Path) -> None:
    assert PG_TEST_URL is not None
    backend_dir = Path(__file__).resolve().parents[2]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    os.environ["XIXI_DATABASE_URL"] = PG_TEST_URL
    command.upgrade(alembic_cfg, "head")

    token = "pg17-integration-secret"
    headers = {"Authorization": f"Bearer {token}"}
    repo = PostgresXixiRepository(PG_TEST_URL)
    try:
        settings = Settings(
            server_token=token,
            database_url=PG_TEST_URL,
            data_dir=tmp_path / "pg-blobs",
        )
        app = create_app(settings=settings, repo=repo)
        client = TestClient(app)

        info = client.get("/api/v1/system/info", headers=headers)
        assert info.status_code == 200
        space_id = info.json()["default_space"]["id"]

        pdf_bytes = make_text_pdf([["PG17 live test Split A protocol"]])
        imp = client.post(
            f"/api/v1/spaces/{space_id}/documents/import?parse_now=true",
            headers=headers,
            files={"file": ("live.pdf", pdf_bytes, "application/pdf")},
        )
        assert imp.status_code == 201
        assert imp.json()["version"]["parse_status"] in ("ready", "fallback_ready")

        exp = client.post(
            f"/api/v1/spaces/{space_id}/experiments",
            headers=headers,
            json={"code": f"PG-{str(uuid7())[:6]}", "name": "Live PG17 Exp"},
        ).json()
        run = client.post(
            f"/api/v1/experiments/{exp['id']}/runs",
            headers=headers,
            json={"dataset_name": "D1", "eval_split": "A", "eval_protocol": "P1", "model_backbone": "B", "seed": "1"},
        ).json()
        res = client.post(
            f"/api/v1/experiment-runs/{run['id']}/results",
            headers=headers,
            json={
                "operation_id": str(uuid7()),
                "metric_name": "mAP",
                "value_numeric": "70.5",
                "unit": "percent",
            },
        )
        assert res.status_code == 201
    finally:
        repo.close()
