import hashlib
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

import pypdfium2 as pdfium
from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from research_agent.m1.jobs import enqueue, get_job, retry_failed, upgrade
from research_agent.m1.models import Material, Paper, ParseJob, Project

MAX_PDF_BYTES = 50 * 1024 * 1024
_PDFIUM_LOCK = Lock()


@contextmanager
def open_pdf(path: Path) -> Iterator[pdfium.PdfDocument]:
    # PDFium calls cannot overlap across FastAPI's synchronous request threads.
    with _PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(str(path))
        try:
            yield pdf
        finally:
            pdf.close()


class ProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=4000)


class SectionSummary(BaseModel):
    id: str
    title: str
    level: int
    start_page: int | None
    end_page: int | None


class ReadingBlock(BaseModel):
    kind: str
    text: str
    page: int | None
    bbox: tuple[float, float, float, float] | None


class SectionContent(SectionSummary):
    blocks: list[ReadingBlock]


class ParseStatus(BaseModel):
    status: Literal["queued", "running", "ready", "failed"]
    recipe: str
    parser_version: str | None
    ocr_used: bool | None
    warnings: list[str]
    error: str | None
    sections: list[SectionSummary]


def parse_status(job: ParseJob) -> ParseStatus:
    data = job.result or {}
    return ParseStatus.model_validate(
        {
            "status": job.status,
            "recipe": job.recipe,
            "parser_version": data.get("parser_version"),
            "ocr_used": data.get("ocr_used"),
            "warnings": data.get("warnings", []),
            "error": job.error,
            "sections": data.get("sections", []),
        }
    )


def create_app(database_url: str, storage_root: Path) -> FastAPI:
    root = storage_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    engine = create_engine(database_url, pool_pre_ping=True)
    upgrade(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    app = FastAPI(title="ResearchAgent M1")

    def db() -> Iterator[Session]:
        with sessions() as session:
            yield session

    def project(session: Session, project_id: str) -> Project:
        obj = session.get(Project, project_id)
        if obj is None:
            raise HTTPException(404, "课题不存在")
        return obj

    def material(session: Session, project_id: str, paper_id: str) -> Paper:
        obj = session.scalar(
            select(Paper)
            .join(Material)
            .where(Material.project_id == project_id, Paper.id == paper_id)
        )
        if obj is None:
            raise HTTPException(404, "课题中没有该论文")
        return obj

    def paper_data(obj: Paper) -> dict[str, object]:
        return {
            "id": obj.id,
            "filename": obj.filename,
            "sha256": obj.sha256,
            "page_count": obj.page_count,
        }

    @app.get("/api/projects")
    def list_projects(session: Session = Depends(db)) -> list[dict[str, str]]:
        return [
            {"id": p.id, "name": p.name, "goal": p.goal}
            for p in session.scalars(select(Project).order_by(Project.name))
        ]

    @app.post("/api/projects", status_code=201)
    def create_project(
        body: ProjectInput, session: Session = Depends(db)
    ) -> dict[str, str]:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "课题名称不能为空")
        obj = Project(id=str(uuid4()), name=name, goal=body.goal.strip())
        session.add(obj)
        session.commit()
        return {"id": obj.id, "name": obj.name, "goal": obj.goal}

    @app.get("/api/projects/{project_id}/papers")
    def list_papers(
        project_id: str, session: Session = Depends(db)
    ) -> list[dict[str, object]]:
        project(session, project_id)
        return [
            paper_data(p)
            for p in session.scalars(
                select(Paper)
                .join(Material)
                .where(Material.project_id == project_id)
                .order_by(Paper.filename)
            )
        ]

    @app.post("/api/projects/{project_id}/papers")
    def upload(
        project_id: str, file: UploadFile = File(...), session: Session = Depends(db)
    ) -> dict[str, object]:
        project(session, project_id)
        temp_path: Path | None = None
        try:
            digest = hashlib.sha256()
            size = 0
            with tempfile.NamedTemporaryFile(
                dir=root, suffix=".upload", delete=False
            ) as temp:
                temp_path = Path(temp.name)
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_PDF_BYTES:
                        raise HTTPException(413, "文件超过 50 MB")
                    digest.update(chunk)
                    temp.write(chunk)
            try:
                with open_pdf(temp_path) as pdf:
                    pages = len(pdf)
                    if pages < 1:
                        raise ValueError("empty PDF")
            except Exception as exc:
                raise HTTPException(422, "PDF 无法打开或需要密码") from exc
            sha = digest.hexdigest()
            target = root / (sha + ".pdf")
            # Atomic hard-link creation never overwrites a concurrent upload.
            try:
                os.link(temp_path, target)
            except FileExistsError:
                with target.open("rb") as existing:
                    existing_sha = hashlib.file_digest(existing, "sha256").hexdigest()
                if existing_sha != sha:
                    raise HTTPException(500, "已保存的原文件校验失败")
            obj = session.scalar(select(Paper).where(Paper.sha256 == sha))
            duplicate = obj is not None
            if obj is None:
                obj = Paper(
                    id=str(uuid4()),
                    sha256=sha,
                    filename=Path(
                        (file.filename or "paper.pdf").replace("\\", "/")
                    ).name,
                    page_count=pages,
                )
                session.add(obj)
                try:
                    session.flush()
                except IntegrityError:
                    session.rollback()
                    obj = session.scalar(select(Paper).where(Paper.sha256 == sha))
                    if obj is None:
                        raise
                    duplicate = True
            if session.get(Material, (project_id, obj.id)) is None:
                session.add(Material(project_id=project_id, paper_id=obj.id))
            try:
                enqueue(session, obj.id)
                session.commit()
            except IntegrityError:
                session.rollback()
                if session.get(Material, (project_id, obj.id)) is None:
                    raise
                enqueue(session, obj.id)
                session.commit()
            return {**paper_data(obj), "duplicate": duplicate}
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            file.file.close()

    @app.get("/api/projects/{project_id}/papers/{paper_id}/pdf")
    def read_pdf(
        project_id: str, paper_id: str, session: Session = Depends(db)
    ) -> FileResponse:
        obj = material(session, project_id, paper_id)
        path = root / (obj.sha256 + ".pdf")
        if not path.is_file():
            raise HTTPException(404, "原文件不可用")
        return FileResponse(
            path,
            media_type="application/pdf",
            headers={"Content-Disposition": "inline"},
        )

    @app.get("/api/projects/{project_id}/papers/{paper_id}/pages/{page_number}")
    def read_page(
        project_id: str, paper_id: str, page_number: int, session: Session = Depends(db)
    ) -> dict[str, object]:
        obj = material(session, project_id, paper_id)
        if page_number < 1 or page_number > obj.page_count:
            raise HTTPException(404, "页码超出范围")
        try:
            with open_pdf(root / (obj.sha256 + ".pdf")) as pdf:
                page = pdf[page_number - 1]
                try:
                    text_page = page.get_textpage()
                    try:
                        content = text_page.get_text_range()
                    finally:
                        text_page.close()
                finally:
                    page.close()
        except Exception as exc:
            raise HTTPException(500, "原文件读取失败") from exc
        return {
            "page": page_number,
            "page_count": obj.page_count,
            "text": content,
            "empty": not bool(content.strip()),
        }

    @app.get("/api/projects/{project_id}/papers/{paper_id}/outline")
    def outline(
        project_id: str, paper_id: str, session: Session = Depends(db)
    ) -> dict[str, object]:
        obj = material(session, project_id, paper_id)
        try:
            with open_pdf(root / (obj.sha256 + ".pdf")) as pdf:
                items = []
                for entry in pdf.get_toc():
                    destination = entry.get_dest()
                    index = destination.get_index() if destination is not None else None
                    items.append(
                        {
                            "title": entry.get_title(),
                            "depth": entry.level,
                            "page": index + 1
                            if index is not None and 0 <= index < len(pdf)
                            else None,
                        }
                    )
        except Exception as exc:
            raise HTTPException(500, "目录读取失败") from exc
        return {"items": items}

    @app.get("/api/projects/{project_id}/papers/{paper_id}/parse")
    def read_parse_status(
        project_id: str, paper_id: str, session: Session = Depends(db)
    ) -> ParseStatus:
        material(session, project_id, paper_id)
        return parse_status(get_job(session, paper_id))

    @app.post("/api/projects/{project_id}/papers/{paper_id}/parse/retry")
    def retry_parse(
        project_id: str, paper_id: str, session: Session = Depends(db)
    ) -> ParseStatus:
        material(session, project_id, paper_id)
        job = retry_failed(session, paper_id)
        session.commit()
        return parse_status(job)

    @app.get("/api/projects/{project_id}/papers/{paper_id}/sections/{section_id}")
    def read_section(
        project_id: str, paper_id: str, section_id: str, session: Session = Depends(db)
    ) -> SectionContent:
        material(session, project_id, paper_id)
        job = get_job(session, paper_id)
        if job.status != "ready" or job.result is None:
            raise HTTPException(409, "章节解析尚未就绪")
        for section in job.result["sections"]:
            if section["id"] == section_id:
                return SectionContent.model_validate(section)
        raise HTTPException(404, "论文中没有该章节")

    return app


def app_from_env() -> FastAPI:
    database_url = os.environ.get("RESEARCH_M1_DATABASE_URL")
    root = os.environ.get("RESEARCH_M1_STORAGE_ROOT")
    if not database_url or not root:
        raise RuntimeError("Set RESEARCH_M1_DATABASE_URL and RESEARCH_M1_STORAGE_ROOT")
    return create_app(database_url, Path(root))
