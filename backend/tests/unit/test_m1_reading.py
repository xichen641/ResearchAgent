from io import BytesIO

from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import research_agent.m1.app as m1
from research_agent.m1.app import create_app
from research_agent.m1.models import ParseJob


def pdf_bytes() -> bytes:
    output = BytesIO()
    doc = canvas.Canvas(output)
    doc.bookmarkPage("intro")
    doc.addOutlineEntry("Introduction", "intro", 0)
    doc.drawString(70, 700, "first page")
    doc.showPage()
    doc.drawString(70, 700, "second page")
    doc.save()
    return output.getvalue()


def test_projects_upload_dedup_and_scoped_reading(tmp_path):
    client = TestClient(
        create_app(f"sqlite:///{tmp_path / 'data.sqlite'}", tmp_path / "files")
    )
    one = client.post("/api/projects", json={"name": "ReID", "goal": "read"}).json()
    two = client.post("/api/projects", json={"name": "other"}).json()
    payload = pdf_bytes()
    base = f"/api/projects/{one['id']}/papers"
    first = client.post(base, files={"file": ("paper.pdf", payload, "application/pdf")})
    assert first.status_code == 200
    paper = first.json()
    assert paper["page_count"] == 2 and paper["duplicate"] is False
    again = client.post(
        base, files={"file": ("copy.pdf", payload, "application/pdf")}
    ).json()
    assert again["id"] == paper["id"] and again["duplicate"] is True
    assert len(client.get(base).json()) == 1
    path = f"{base}/{paper['id']}"
    assert "second page" in client.get(f"{path}/pages/2").json()["text"]
    assert client.get(f"{path}/pages/3").status_code == 404
    assert client.get(f"{path}/pdf").content == payload
    assert client.get(f"{path}/outline").json()["items"][0]["page"] == 1
    forbidden = f"/api/projects/{two['id']}/papers/{paper['id']}"
    assert client.get(f"{forbidden}/pdf").status_code == 404
    assert client.get(f"{forbidden}/pages/1").status_code == 404
    assert client.get(f"{forbidden}/outline").status_code == 404
    assert client.get(f"{forbidden}/parse").status_code == 404
    assert client.get(f"{forbidden}/sections/s1").status_code == 404
    assert client.post(f"{forbidden}/parse/retry").status_code == 404
    assert (
        client.post(
            f"/api/projects/{two['id']}/papers",
            files={"file": ("paper.pdf", payload, "application/pdf")},
        ).json()["id"]
        == paper["id"]
    )


def test_reject_invalid_pdf_and_blank_project(tmp_path):
    client = TestClient(
        create_app(f"sqlite:///{tmp_path / 'data.sqlite'}", tmp_path / "files")
    )
    assert client.post("/api/projects", json={"name": "   "}).status_code == 422
    project_id = client.post("/api/projects", json={"name": "project"}).json()["id"]
    response = client.post(
        f"/api/projects/{project_id}/papers",
        files={"file": ("bad.pdf", b"broken", "application/pdf")},
    )
    assert response.status_code == 422
    assert list((tmp_path / "files").iterdir()) == []


def test_upload_limit_and_empty_outline(tmp_path, monkeypatch):
    client = TestClient(
        create_app(f"sqlite:///{tmp_path / 'data.sqlite'}", tmp_path / "files")
    )
    project_id = client.post("/api/projects", json={"name": "project"}).json()["id"]
    base = f"/api/projects/{project_id}/papers"
    monkeypatch.setattr(m1, "MAX_PDF_BYTES", 8)
    assert (
        client.post(
            base, files={"file": ("large.pdf", b"a" * 9, "application/pdf")}
        ).status_code
        == 413
    )
    assert list((tmp_path / "files").iterdir()) == []
    monkeypatch.setattr(m1, "MAX_PDF_BYTES", 50 * 1024 * 1024)
    output = BytesIO()
    doc = canvas.Canvas(output)
    doc.drawString(10, 700, "plain document")
    doc.save()
    paper = client.post(
        base, files={"file": ("plain.pdf", output.getvalue(), "application/pdf")}
    ).json()
    assert client.get(f"{base}/{paper['id']}/outline").json() == {"items": []}


def test_parse_state_section_content_and_retry(tmp_path):
    url = f"sqlite:///{tmp_path / 'data.sqlite'}"
    client = TestClient(create_app(url, tmp_path / "files"))
    project_id = client.post("/api/projects", json={"name": "PDF"}).json()["id"]
    base = f"/api/projects/{project_id}/papers"
    payload = pdf_bytes()
    paper = client.post(base, files={"file": ("paper.pdf", payload)}).json()
    path = f"{base}/{paper['id']}"
    assert client.get(f"{path}/parse").json()["status"] == "queued"
    assert client.get(f"{path}/sections/s1").status_code == 409

    engine = create_engine(url)
    with Session(engine) as db:
        job = db.scalars(select(ParseJob)).one()
        job.status = "failed"
        job.error = "模型加载失败"
        db.commit()
    assert client.get(f"{path}/parse").json()["error"] == "模型加载失败"
    assert client.get(f"{path}/pdf").content == payload
    assert client.post(f"{path}/parse/retry").json()["status"] == "queued"
    assert client.post(f"{path}/parse/retry").json()["status"] == "queued"

    block = {
        "kind": "text",
        "text": "An observation",
        "page": 2,
        "bbox": [5, 10, 30, 45],
    }
    section = {
        "id": "s1",
        "title": "Results",
        "level": 1,
        "start_page": 1,
        "end_page": 2,
    }
    with Session(engine) as db:
        job = db.scalars(select(ParseJob)).one()
        job.status = "ready"
        job.result = {
            "parser_version": "unit-test",
            "ocr_used": False,
            "warnings": [],
            "sections": [{**section, "blocks": [block]}],
        }
        db.commit()
    summary = client.get(f"{path}/parse").json()
    assert summary["sections"] == [section]
    assert summary["parser_version"] == "unit-test"
    assert client.get(f"{path}/sections/s1").json() == {**section, "blocks": [block]}
    assert client.get(f"{path}/sections/absent").status_code == 404
    assert client.post(f"{path}/parse/retry").json()["status"] == "ready"
    engine.dispose()
