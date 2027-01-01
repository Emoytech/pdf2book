"""FastAPI application for pdf2book."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .config import BOOKS_DIR, LLMConfig, ensure_dirs
from .converter import convert_pdf_to_book
from .db import (
    create_job,
    delete_book_records,
    get_job,
    get_progress,
    index_chapter,
    init_db,
    list_jobs,
    save_progress,
    search_book,
    update_job,
    upsert_book_record,
)
from .models import (
    BookManifest,
    BookSummary,
    ChapterContent,
    ChapterUpdate,
    JobStatus,
    ProgressUpdate,
    SearchHit,
)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_UPLOAD_BYTES = int(os.getenv("PDF2BOOK_MAX_UPLOAD_MB", "200")) * 1024 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024
DEFAULT_CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
_env_origins = os.getenv("PDF2BOOK_CORS_ORIGINS", "").strip()
CORS_ORIGINS = (
    [o.strip() for o in _env_origins.split(",") if o.strip()]
    if _env_origins
    else DEFAULT_CORS_ORIGINS
)

app = FastAPI(title="pdf2book", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


executor = ThreadPoolExecutor(max_workers=2)


@app.on_event("startup")
def on_startup() -> None:
    ensure_dirs()
    init_db()


def _book_dir(slug: str) -> Path:
    if not SLUG_RE.match(slug):
        raise HTTPException(status_code=400, detail="Invalid book slug")
    path = (BOOKS_DIR / slug).resolve()
    if path.parent != BOOKS_DIR:
        raise HTTPException(status_code=400, detail="Invalid book slug")
    return path


def _manifest_path(slug: str) -> Path:
    return _book_dir(slug) / "book.json"


def _chapter_path(slug: str, rel_file: str) -> Path:
    book_dir = _book_dir(slug)
    chapters_dir = (book_dir / "chapters").resolve()
    rel = Path(rel_file)
    if rel.is_absolute() or len(rel.parts) != 2 or rel.parts[0] != "chapters" or rel.suffix.lower() != ".md":
        raise HTTPException(status_code=400, detail="Invalid chapter file path")
    ch_path = (book_dir / rel).resolve()
    if ch_path.parent != chapters_dir:
        raise HTTPException(status_code=400, detail="Invalid chapter file path")
    return ch_path


def _find_chapter(slug: str, chapter_id: str):
    manifest = _load_manifest(slug)
    for idx, ch in enumerate(manifest.chapters):
        if ch.id == chapter_id:
            ch_path = _chapter_path(slug, ch.file)
            prev_id = manifest.chapters[idx - 1].id if idx > 0 else None
            next_id = manifest.chapters[idx + 1].id if idx + 1 < len(manifest.chapters) else None
            return manifest, ch, ch_path, prev_id, next_id
    raise HTTPException(status_code=404, detail="Chapter not found")


def _load_manifest(slug: str) -> BookManifest:
    path = _manifest_path(slug)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Book '{slug}' not found")
    return BookManifest(**json.loads(path.read_text(encoding="utf-8")))


def _save_manifest(manifest: BookManifest) -> None:
    path = _manifest_path(manifest.slug)
    path.write_text(
        json.dumps(manifest.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    upsert_book_record(manifest)


def _run_conversion_job(job_id: str, pdf_path: Path, filename: str, use_llm: bool) -> None:
    try:
        update_job(job_id, status="running", progress=0.02, message="Starting conversion…")
        manifest = convert_pdf_to_book(
            pdf_path,
            filename,
            use_llm_cleanup=use_llm,
            progress_cb=lambda pct, msg: update_job(job_id, progress=round(pct, 3), message=msg),
        )
        update_job(
            job_id,
            status="completed",
            progress=1.0,
            message=f"Converted {len(manifest.chapters)} chapters",
            book_slug=manifest.slug,
        )
    except Exception as exc:
        update_job(
            job_id,
            status="failed",
            message="Conversion failed",
            error=str(exc),
        )
    finally:
        pdf_path.unlink(missing_ok=True)


@app.get("/api/health")
def health() -> dict[str, object]:
    cfg = LLMConfig.from_env()
    return {"status": "ok", "llm_cleanup_configured": cfg.enabled, "llm_model": cfg.model or None}


@app.get("/api/books", response_model=list[BookSummary])
def list_books() -> list[BookSummary]:
    ensure_dirs()
    summaries: list[BookSummary] = []
    for entry in sorted(BOOKS_DIR.iterdir()):
        manifest_file = entry / "book.json"
        if not entry.is_dir() or not manifest_file.is_file():
            continue
        try:
            manifest = BookManifest(**json.loads(manifest_file.read_text(encoding="utf-8")))
        except Exception:
            continue
        last_cid, last_pct, completed = get_progress(manifest.slug)
        summaries.append(
            BookSummary(
                slug=manifest.slug,
                title=manifest.title,
                author=manifest.author,
                page_count=manifest.page_count,
                chapter_count=len(manifest.chapters),
                last_chapter_id=last_cid,
                last_scroll_pct=last_pct,
                read_chapters=len(completed),
            )
        )
    return summaries


@app.post("/api/books/upload", response_model=JobStatus)
async def upload_book(
    file: UploadFile = File(...),
    use_llm_cleanup: bool = Form(False),
) -> JobStatus:
    filename = file.filename or "book.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are supported")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp_path = Path(tmp.name)
            total = 0
            first_chunk = True
            while True:
                chunk = await file.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                if first_chunk:
                    first_chunk = False
                    if not chunk.startswith(b"%PDF-"):
                        raise HTTPException(status_code=400, detail="File does not appear to be a valid PDF")
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="PDF exceeds maximum allowed upload size")
                tmp.write(chunk)
            if total == 0:
                raise HTTPException(status_code=400, detail="Uploaded file is empty")
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    job_id = uuid.uuid4().hex[:12]
    job = create_job(job_id, filename)
    executor.submit(_run_conversion_job, job_id, tmp_path, filename, use_llm_cleanup)
    return job


@app.get("/api/jobs", response_model=list[JobStatus])
def get_jobs() -> list[JobStatus]:
    return list_jobs()


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
def get_job_status(job_id: str) -> JobStatus:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/books/{slug}", response_model=BookManifest)
def get_book(slug: str) -> BookManifest:
    return _load_manifest(slug)


@app.put("/api/books/{slug}/manifest", response_model=BookManifest)
def update_manifest(slug: str, manifest: BookManifest) -> BookManifest:
    if manifest.slug != slug:
        raise HTTPException(status_code=400, detail="Slug mismatch")
    _load_manifest(slug)  # ensure book already exists and slug is valid
    seen_ids: set[str] = set()
    for ch in manifest.chapters:
        if ch.id in seen_ids:
            raise HTTPException(status_code=400, detail=f"Duplicate chapter id: {ch.id}")
        seen_ids.add(ch.id)
        _chapter_path(slug, ch.file)  # validate safe path under chapters/*.md
    _save_manifest(manifest)
    return manifest


@app.delete("/api/books/{slug}")
def delete_book(slug: str) -> dict[str, str]:
    book_dir = _book_dir(slug)
    if not book_dir.is_dir():
        raise HTTPException(status_code=404, detail="Book not found")
    shutil.rmtree(book_dir)
    delete_book_records(slug)
    return {"deleted": slug}


@app.get("/api/books/{slug}/chapters/{chapter_id}", response_model=ChapterContent)
def get_chapter(slug: str, chapter_id: str) -> ChapterContent:
    _, ch, ch_path, prev_id, next_id = _find_chapter(slug, chapter_id)
    if not ch_path.is_file():
        raise HTTPException(status_code=404, detail="Chapter file missing")
    return ChapterContent(
        book_slug=slug,
        chapter=ch,
        markdown=ch_path.read_text(encoding="utf-8"),
        prev_id=prev_id,
        next_id=next_id,
    )


@app.put("/api/books/{slug}/chapters/{chapter_id}", response_model=ChapterContent)
def update_chapter(slug: str, chapter_id: str, payload: ChapterUpdate) -> ChapterContent:
    manifest, ch, ch_path, prev_id, next_id = _find_chapter(slug, chapter_id)
    ch_path.write_text(payload.markdown, encoding="utf-8")
    if payload.title is not None and payload.title.strip():
        ch.title = payload.title.strip()
        _save_manifest(manifest)
    index_chapter(slug, ch.id, ch.title, payload.markdown)
    return ChapterContent(
        book_slug=slug,
        chapter=ch,
        markdown=payload.markdown,
        prev_id=prev_id,
        next_id=next_id,
    )


@app.get("/api/books/{slug}/search", response_model=list[SearchHit])
def search_in_book(slug: str, q: str = Query(..., min_length=1)) -> list[SearchHit]:
    _load_manifest(slug)
    return search_book(slug, q)


@app.get("/api/books/{slug}/progress")
def read_progress(slug: str) -> dict[str, object]:
    _load_manifest(slug)
    last_cid, last_pct, completed = get_progress(slug)
    return {
        "last_chapter_id": last_cid,
        "last_scroll_pct": last_pct,
        "completed_chapters": sorted(completed),
    }


@app.post("/api/books/{slug}/progress")
def write_progress(slug: str, payload: ProgressUpdate) -> dict[str, object]:
    _load_manifest(slug)
    last_cid, last_pct, completed = save_progress(
        slug, payload.chapter_id, payload.scroll_pct, payload.completed
    )
    return {
        "last_chapter_id": last_cid,
        "last_scroll_pct": last_pct,
        "completed_chapters": sorted(completed),
    }


@app.get("/api/books/{slug}/images/{image_name}")
def get_image(slug: str, image_name: str) -> FileResponse:
    if Path(image_name).name != image_name or image_name in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid image name")
    images_dir = (_book_dir(slug) / "images").resolve()
    img_path = (images_dir / image_name).resolve()
    if img_path.parent != images_dir or not img_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(img_path)
