"""SQLite + FTS5 storage for search index, reading progress, and conversion jobs."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from .config import DB_PATH, ensure_dirs
from .models import BookManifest, JobStatus, SearchHit


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS books (
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                author TEXT NOT NULL DEFAULT '',
                page_count INTEGER NOT NULL DEFAULT 0,
                chapter_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
                book_slug UNINDEXED,
                chapter_id UNINDEXED,
                title,
                body,
                tokenize = 'porter unicode61'
            );

            CREATE TABLE IF NOT EXISTS reading_progress (
                book_slug TEXT PRIMARY KEY,
                last_chapter_id TEXT,
                last_scroll_pct REAL NOT NULL DEFAULT 0.0,
                completed_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                book_slug TEXT,
                status TEXT NOT NULL,
                progress REAL NOT NULL DEFAULT 0.0,
                message TEXT NOT NULL DEFAULT '',
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )


def upsert_book_record(manifest: BookManifest) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO books (slug, title, author, page_count, chapter_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                title = excluded.title,
                author = excluded.author,
                page_count = excluded.page_count,
                chapter_count = excluded.chapter_count
            """,
            (
                manifest.slug,
                manifest.title,
                manifest.author,
                manifest.page_count,
                len(manifest.chapters),
                manifest.created_at or _utc_now(),
            ),
        )


def delete_book_records(slug: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM chapters_fts WHERE book_slug = ?", (slug,))
        conn.execute("DELETE FROM reading_progress WHERE book_slug = ?", (slug,))
        conn.execute("DELETE FROM books WHERE slug = ?", (slug,))


def index_chapter(book_slug: str, chapter_id: str, title: str, body: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM chapters_fts WHERE book_slug = ? AND chapter_id = ?",
            (book_slug, chapter_id),
        )
        conn.execute(
            "INSERT INTO chapters_fts (book_slug, chapter_id, title, body) VALUES (?, ?, ?, ?)",
            (book_slug, chapter_id, title, body),
        )


def reindex_book(book_slug: str, chapters: list[tuple[str, str, str]]) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM chapters_fts WHERE book_slug = ?", (book_slug,))
        conn.executemany(
            "INSERT INTO chapters_fts (book_slug, chapter_id, title, body) VALUES (?, ?, ?, ?)",
            [(book_slug, cid, title, body) for cid, title, body in chapters],
        )


def search_book(book_slug: str, query: str, limit: int = 20) -> list[SearchHit]:
    cleaned = query.strip()
    if not cleaned:
        return []
    # Escape quotes and build prefix query for responsive type-ahead search.
    tokens = [t.replace('"', '""') for t in cleaned.split() if t.strip()]
    fts_query = " ".join(f'"{t}"*' for t in tokens)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT chapter_id, title,
                   snippet(chapters_fts, 3, char(0), char(1), '…', 20) AS snippet
            FROM chapters_fts
            WHERE book_slug = ? AND chapters_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (book_slug, fts_query, limit),
        ).fetchall()
    return [
        SearchHit(
            chapter_id=row["chapter_id"],
            chapter_title=row["title"],
            snippet=row["snippet"],
        )
        for row in rows
    ]


def get_progress(book_slug: str) -> tuple[str | None, float, set[str]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT last_chapter_id, last_scroll_pct, completed_json FROM reading_progress WHERE book_slug = ?",
            (book_slug,),
        ).fetchone()
    if not row:
        return None, 0.0, set()
    completed = set(json.loads(row["completed_json"] or "[]"))
    return row["last_chapter_id"], float(row["last_scroll_pct"]), completed


def save_progress(
    book_slug: str,
    chapter_id: str,
    scroll_pct: float,
    completed: bool,
) -> tuple[str, float, set[str]]:
    _, _, existing = get_progress(book_slug)
    if completed:
        existing.add(chapter_id)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO reading_progress (book_slug, last_chapter_id, last_scroll_pct, completed_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(book_slug) DO UPDATE SET
                last_chapter_id = excluded.last_chapter_id,
                last_scroll_pct = excluded.last_scroll_pct,
                completed_json = excluded.completed_json,
                updated_at = excluded.updated_at
            """,
            (book_slug, chapter_id, scroll_pct, json.dumps(sorted(existing)), _utc_now()),
        )
    return chapter_id, scroll_pct, existing


def create_job(job_id: str, filename: str) -> JobStatus:
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, filename, status, progress, message, created_at, updated_at)
            VALUES (?, ?, 'queued', 0.0, 'Queued', ?, ?)
            """,
            (job_id, filename, now, now),
        )
    return JobStatus(
        id=job_id,
        filename=filename,
        status="queued",
        progress=0.0,
        message="Queued",
        created_at=now,
        updated_at=now,
    )


def update_job(
    job_id: str,
    *,
    status: str | None = None,
    progress: float | None = None,
    message: str | None = None,
    book_slug: str | None = None,
    error: str | None = None,
) -> None:
    fields: list[str] = ["updated_at = ?"]
    values: list[object] = [_utc_now()]
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if progress is not None:
        fields.append("progress = ?")
        values.append(progress)
    if message is not None:
        fields.append("message = ?")
        values.append(message)
    if book_slug is not None:
        fields.append("book_slug = ?")
        values.append(book_slug)
    if error is not None:
        fields.append("error = ?")
        values.append(error)
    values.append(job_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", values)


def list_jobs(limit: int = 20) -> list[JobStatus]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [JobStatus(**dict(row)) for row in rows]


def get_job(job_id: str) -> JobStatus | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return JobStatus(**dict(row)) if row else None
