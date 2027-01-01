"""Pydantic schemas for the pdf2book API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ChapterEntry(BaseModel):
    id: str
    title: str
    file: str
    level: int = Field(default=1, ge=1, le=6)
    page_start: int | None = None
    page_end: int | None = None


class BookManifest(BaseModel):
    slug: str
    title: str
    author: str = ""
    source_filename: str = ""
    page_count: int = 0
    created_at: str = ""
    chapters: list[ChapterEntry] = Field(default_factory=list)


class BookSummary(BaseModel):
    slug: str
    title: str
    author: str
    page_count: int
    chapter_count: int
    last_chapter_id: str | None = None
    last_scroll_pct: float = 0.0
    read_chapters: int = 0


class ChapterContent(BaseModel):
    book_slug: str
    chapter: ChapterEntry
    markdown: str
    prev_id: str | None = None
    next_id: str | None = None


class ChapterUpdate(BaseModel):
    markdown: str
    title: str | None = None


class ProgressUpdate(BaseModel):
    chapter_id: str
    scroll_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    completed: bool = False


class SearchHit(BaseModel):
    chapter_id: str
    chapter_title: str
    snippet: str


class JobStatus(BaseModel):
    id: str
    filename: str
    book_slug: str | None = None
    status: str  # queued | running | completed | failed
    progress: float = 0.0
    message: str = ""
    error: str | None = None
    created_at: str
    updated_at: str
