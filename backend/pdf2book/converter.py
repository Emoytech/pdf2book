"""PDF -> mdBook-style filesystem converter using PyMuPDF.

Strategy:
1. Extract chapter boundaries from PDF outline/bookmarks first.
2. Fall back to font-size / heading heuristics when bookmarks are missing.
3. Extract text with layout awareness (headings, monospace code blocks, paragraphs)
   plus embedded images saved under books/<slug>/images/.
4. Optionally run OpenAI-compatible cleanup strictly to fix formatting artifacts.
5. Persist editable book.json + chapters/*.md and index into SQLite FTS5.
"""

from __future__ import annotations

import json
import re
import statistics
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import fitz  # PyMuPDF

from .config import BOOKS_DIR, LLMConfig
from .db import reindex_book, upsert_book_record
from .llm_cleanup import cleanup_markdown
from .models import BookManifest, ChapterEntry

ALLOWED_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff"}

MONO_HINTS = (
    "mono",
    "courier",
    "consolas",
    "menlo",
    "fira",
    "sourcecode",
    "jetbrains",
    "inconsolata",
    "dejavusansmono",
    "hack",
    "code",
)


def slugify(text: str, fallback: str = "book") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:64] or fallback


def unique_slug(base_text: str) -> str:
    base = slugify(base_text)
    candidate = base
    n = 2
    while (BOOKS_DIR / candidate).exists():
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _is_mono_font(font_name: str) -> bool:
    low = font_name.lower()
    return any(hint in low for hint in MONO_HINTS)


def _body_font_size(doc: fitz.Document, sample_pages: int = 25) -> float:
    sizes: list[float] = []
    limit = min(len(doc), sample_pages)
    for idx in range(limit):
        data = doc[idx].get_text("dict")
        for block in data.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    txt = span.get("text", "").strip()
                    if len(txt) >= 3:
                        sizes.append(round(float(span["size"]), 1))
    return statistics.median(sizes) if sizes else 10.5


def _toc_to_chapters(doc: fitz.Document) -> list[tuple[str, int, int]]:
    """Return list of (title, level, start_page_1idx) from PDF bookmarks."""
    raw = doc.get_toc(simple=True) or []
    entries: list[tuple[str, int, int]] = []
    total = len(doc)
    for lvl, title, page in raw:
        clean = " ".join(title.split()).strip()
        if not clean or page < 1 or page > total or lvl > 2:
            continue
        entries.append((clean, max(1, min(lvl, 2)), page))
    return entries


def _heuristic_chapters(doc: fitz.Document, body_size: float) -> list[tuple[str, int, int]]:
    """Fallback: detect chapter/section starts by font size and chapter patterns."""
    heading_re = re.compile(r"^(chapter\s+\d+|appendix\s+[a-z0-9]+|\d+\.\s+\S+)", re.IGNORECASE)
    found: list[tuple[str, int, int]] = []
    threshold = body_size * 1.45
    for page_idx in range(len(doc)):
        data = doc[page_idx].get_text("dict")
        for block in data.get("blocks", []):
            if block.get("type") != 0:
                continue
            lines = block.get("lines", [])
            if not lines:
                continue
            first_spans = lines[0].get("spans", [])
            if not first_spans:
                continue
            max_size = max(float(s["size"]) for s in first_spans)
            text = " ".join("".join(s["text"] for s in ln.get("spans", [])).strip() for ln in lines[:2]).strip()
            text = " ".join(text.split())
            if not text or len(text) > 120:
                continue
            if max_size >= threshold or (max_size >= body_size * 1.25 and heading_re.match(text)):
                found.append((text, 1, page_idx + 1))
                break
    # Deduplicate consecutive identical pages
    deduped: list[tuple[str, int, int]] = []
    seen_pages: set[int] = set()
    for item in found:
        if item[2] not in seen_pages:
            deduped.append(item)
            seen_pages.add(item[2])
    if not deduped:
        return [("Full Book", 1, 1)]
    return deduped


def _extract_page_markdown(
    doc: fitz.Document,
    page_idx: int,
    body_size: float,
    images_dir: Path,
) -> str:
    page = doc[page_idx]
    blocks = page.get_text("dict").get("blocks", [])
    parts: list[str] = []
    code_buf: list[str] = []

    def flush_code() -> None:
        if code_buf:
            code = "\n".join(code_buf).rstrip()
            if code:
                parts.append(f"```\n{code}\n```")
            code_buf.clear()

    img_counter = 0
    for block in blocks:
        btype = block.get("type")
        if btype == 1:  # image block
            flush_code()
            raw_bytes = block.get("image")
            raw_ext = str(block.get("ext", "png") or "png").lower().lstrip(".")
            ext = raw_ext if raw_ext in ALLOWED_IMAGE_EXTS else "png"
            if raw_bytes:
                img_counter += 1
                img_name = f"p{page_idx + 1:04d}_{img_counter:02d}.{ext}"
                (images_dir / img_name).write_bytes(raw_bytes)
                parts.append(f"![Figure from page {page_idx + 1}](../images/{img_name})")
            continue
        if btype != 0:
            continue

        lines = block.get("lines", [])
        if not lines:
            continue

        # Determine if this text block is predominantly monospace (code).
        total_chars = 0
        mono_chars = 0
        line_texts: list[str] = []
        max_size = 0.0
        for line in lines:
            spans = line.get("spans", [])
            txt = "".join(s.get("text", "") for s in spans)
            line_texts.append(txt.rstrip("\n"))
            for s in spans:
                stxt = s.get("text", "")
                if stxt.strip():
                    total_chars += len(stxt)
                    max_size = max(max_size, float(s.get("size", body_size)))
                    if _is_mono_font(str(s.get("font", ""))):
                        mono_chars += len(stxt)

        joined_raw = "\n".join(line_texts).strip()
        if not joined_raw:
            continue

        # Ignore tiny running headers/footers at extreme margins when very short.
        bbox = block.get("bbox", [0, 0, 0, 0])
        page_h = page.rect.height or 800
        if len(joined_raw) < 80 and (bbox[1] < page_h * 0.04 or bbox[3] > page_h * 0.96):
            continue

        is_code = total_chars > 0 and (mono_chars / total_chars) >= 0.72
        if is_code:
            code_buf.extend(line_texts)
            continue

        flush_code()

        # Headings based on relative font size.
        if len(joined_raw) <= 140 and max_size >= body_size * 1.55:
            parts.append(f"# {' '.join(joined_raw.split())}")
        elif len(joined_raw) <= 160 and max_size >= body_size * 1.32:
            parts.append(f"## {' '.join(joined_raw.split())}")
        elif len(joined_raw) <= 180 and max_size >= body_size * 1.16:
            parts.append(f"### {' '.join(joined_raw.split())}")
        else:
            # Join wrapped lines gently, preserving hyphenated word breaks.
            para = ""
            for ln in line_texts:
                s = ln.strip()
                if not s:
                    continue
                if para.endswith("-") and s[0].islower():
                    para = para[:-1] + s
                elif para:
                    para = f"{para} {s}"
                else:
                    para = s
            if para:
                parts.append(para)

    flush_code()
    return "\n\n".join(parts)


def convert_pdf_to_book(
    pdf_path: Path,
    source_filename: str,
    *,
    use_llm_cleanup: bool = False,
    progress_cb: Callable[[float, str], None] | None = None,
) -> BookManifest:
    doc = fitz.open(pdf_path)
    try:
        meta = doc.metadata or {}
        title = (meta.get("title") or "").strip() or Path(source_filename).stem.replace("_", " ").replace("-", " ")
        author = (meta.get("author") or "").strip()
        total_pages = len(doc)

        slug = unique_slug(title)
        book_dir = BOOKS_DIR / slug
        chapters_dir = book_dir / "chapters"
        images_dir = book_dir / "images"
        chapters_dir.mkdir(parents=True, exist_ok=True)
        images_dir.mkdir(parents=True, exist_ok=True)

        if progress_cb:
            progress_cb(0.05, f"Analyzing structure ({total_pages} pages)…")

        body_size = _body_font_size(doc)
        raw_chapters = _toc_to_chapters(doc)
        if not raw_chapters:
            raw_chapters = _heuristic_chapters(doc, body_size)

        # Build contiguous page ranges for each chapter.
        chapter_ranges: list[tuple[str, int, int, int]] = []
        for idx, (ctitle, lvl, start_p) in enumerate(raw_chapters):
            if idx + 1 < len(raw_chapters):
                next_start = raw_chapters[idx + 1][2]
                end_p = max(start_p, next_start - 1) if next_start > start_p else start_p
            else:
                end_p = total_pages
            chapter_ranges.append((ctitle, lvl, start_p, end_p))

        llm_cfg = LLMConfig.from_env() if use_llm_cleanup else LLMConfig(False, "", "", "")
        entries: list[ChapterEntry] = []
        fts_rows: list[tuple[str, str, str]] = []

        for idx, (ctitle, lvl, start_p, end_p) in enumerate(chapter_ranges):
            cid = f"{idx + 1:03d}-{slugify(ctitle, fallback='chapter')}"
            filename = f"{cid}.md"
            page_chunks: list[str] = []
            for p in range(start_p - 1, end_p):
                md_chunk = _extract_page_markdown(doc, p, body_size, images_dir)
                if md_chunk:
                    page_chunks.append(md_chunk)

            body_md = "\n\n".join(page_chunks).strip()
            if not body_md.startswith("#"):
                heading_prefix = "#" * min(lvl, 3)
                body_md = f"{heading_prefix} {ctitle}\n\n{body_md}".strip()
            body_md += "\n"

            if llm_cfg.enabled:
                try:
                    body_md = cleanup_markdown(body_md, llm_cfg)
                except Exception:
                    # Keep faithful local output if optional LLM cleanup fails.
                    pass

            (chapters_dir / filename).write_text(body_md, encoding="utf-8")
            entries.append(
                ChapterEntry(
                    id=cid,
                    title=ctitle,
                    file=f"chapters/{filename}",
                    level=lvl,
                    page_start=start_p,
                    page_end=end_p,
                )
            )
            fts_rows.append((cid, ctitle, body_md))

            if progress_cb:
                pct = 0.1 + 0.85 * ((idx + 1) / max(1, len(chapter_ranges)))
                progress_cb(pct, f"Converted {idx + 1}/{len(chapter_ranges)}: {ctitle}")

        manifest = BookManifest(
            slug=slug,
            title=title,
            author=author,
            source_filename=source_filename,
            page_count=total_pages,
            created_at=datetime.now(timezone.utc).isoformat(),
            chapters=entries,
        )
        (book_dir / "book.json").write_text(
            json.dumps(manifest.model_dump(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        upsert_book_record(manifest)
        reindex_book(slug, fts_rows)

        if progress_cb:
            progress_cb(1.0, "Done")
        return manifest
    finally:
        doc.close()
