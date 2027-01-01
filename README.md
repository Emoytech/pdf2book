# pdf2book

A local-first, dark-mode web app that converts digital technical/programming book PDFs into a clean, faithful, **mdBook-style** reading interface.

## What It Does
- **Multi-book library:** Upload PDFs and convert them in the background with live progress status.
- **Faithful PDF conversion:** Uses PDF bookmarks/outline first, falls back to font-size/heading heuristics, extracts embedded images, and writes monospace blocks as fenced code blocks — no AI rewriting.
- **Editable on disk:** Each converted book is stored as human-readable files:
  - `books/<slug>/book.json` — TOC manifest & metadata
  - `books/<slug>/chapters/*.md` — Markdown chapters (editable in-app or in any editor)
  - `books/<slug>/images/*` — extracted figures
- **Instant full-text search:** Backed by SQLite FTS5 (`/` shortcut in the reader).
- **Reading progress:** Tracks read chapters and resumes where you left off.
- **Optional LLM cleanup (off by default):** Configure any OpenAI-compatible endpoint (`PDF2BOOK_LLM_BASE_URL`, `PDF2BOOK_LLM_API_KEY`, `PDF2BOOK_LLM_MODEL`) strictly to repair broken headings, code fences, or extraction artifacts without altering prose.

## Architecture

```text
PDF upload ──► FastAPI (main.py) ──► ThreadPoolExecutor (max_workers=2)
                                              │
                                              ▼
                                       converter.py (PyMuPDF)
                                       (optional llm_cleanup.py)
                                              │
                    ┌─────────────────────────┼─────────────────────────┐
                    ▼                         ▼                         ▼
         books/<slug>/book.json    books/<slug>/chapters/*.md   books/<slug>/images/*
                    │                         │
                    └──────────┬──────────────┘
                               ▼
                     SQLite + FTS5 (db.py)
               (search index, progress, job status)
                               │
                               ▼
                     React / Vite UI (Reader)
```

### Core Design Choices
- **Files as the source of truth:** Converted content lives on disk as plain JSON, Markdown, and raster images so you can version, back up, or hand-edit any chapter outside the app.
- **SQLite for derived & stateful data:** `data/pdf2book.db` holds the FTS5 full-text search index, per-book reading progress, and background conversion job status.
- **Non-blocking ingestion:** Uploads stream to a temporary PDF (with a `%PDF-` magic-byte check and size limit), enqueue a background job in a `ThreadPoolExecutor`, and return immediately while the UI polls job progress.
- **Safe rendering:** FTS5 snippets use non-HTML sentinel characters (`char(0)` / `char(1)`) rendered as React JSX `<mark>` elements, and `react-markdown` delegates non-image links to `defaultUrlTransform` to prevent XSS.

## Repository Layout

```text
pdf2book/
├── .gitignore                 # Ignores venv, node_modules, dist, books/*, data/
├── LICENSE                    # MIT License
├── README.md
├── backend/
│   ├── pyproject.toml         # Python package metadata & dependencies
│   └── pdf2book/
│       ├── __init__.py
│       ├── config.py          # Paths & environment-based config (LLMConfig)
│       ├── models.py          # Pydantic request/response & manifest schemas
│       ├── db.py              # SQLite schema, FTS5 search, progress & jobs
│       ├── converter.py       # PyMuPDF PDF -> Markdown/images/book.json pipeline
│       ├── llm_cleanup.py     # Optional OpenAI-compatible formatting cleanup
│       └── main.py            # FastAPI app, security guards, REST API endpoints
├── frontend/
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts         # Dev proxy (/api -> http://127.0.0.1:8000)
│   └── src/
│       ├── main.tsx           # React root mount
│       ├── api.ts             # Typed REST client for /api/*
│       ├── styles.css         # Dark-mode mdBook-inspired styling
│       ├── App.tsx            # Library <-> Reader state & job polling
│       └── components/
│           ├── Library.tsx    # Upload panel, job progress bars, bookshelf grid
│           ├── Reader.tsx     # Sidebar TOC, Markdown view, editor, nav shortcuts
│           └── SearchModal.tsx# Debounced FTS5 search modal with JSX highlights
└── books/                     # Runtime storage for converted books (gitignored)
    └── .gitkeep
```

## Code Walkthrough

### Backend (`backend/pdf2book/`)

1. **`config.py`**
   - Defines `BOOKS_DIR` (`books/`), `DATA_DIR` (`data/`), and `DB_PATH` (`data/pdf2book.db`).
   - `LLMConfig.from_env()` reads `PDF2BOOK_LLM_BASE_URL`, `PDF2BOOK_LLM_API_KEY`, and `PDF2BOOK_LLM_MODEL`. LLM cleanup is enabled only when both base URL and model are configured.

2. **`models.py`**
   - Shared Pydantic schemas used by FastAPI and persisted inside `book.json`: `ChapterEntry`, `BookManifest`, `BookSummary`, `ChapterContent`, `ChapterUpdate`, `ProgressUpdate`, `SearchHit`, and `JobStatus`.

3. **`converter.py`** *(PDF extraction pipeline)*
   - `_body_font_size()`: Samples up to 25 pages and computes the **median font size** to establish a baseline for body prose in each PDF.
   - `_toc_to_chapters()`: Extracts chapter boundaries from the PDF's built-in outline/bookmarks (`doc.get_toc()`), keeping levels 1–2 within valid page ranges.
   - `_heuristic_chapters()`: Fallback when a PDF has no bookmarks — detects chapter starts using font-size thresholds (`>= 1.45 * body_size`) and patterns like `Chapter N` / `Appendix X`.
   - `_extract_page_markdown()`: Walks PyMuPDF layout blocks per page:
     - **Images (`type == 1`):** Allowlists safe raster extensions (`png`, `jpg`, `jpeg`, `webp`, `gif`, `bmp`, `tif`, `tiff`; defaults to `png`), writes to `books/<slug>/images/p0001_01.<ext>`, and emits `![](../images/...)`.
     - **Running headers/footers:** Skips short text blocks (`< 80` chars) sitting in the top or bottom 4% of the page.
     - **Code blocks:** Buffers blocks where ≥ 72% of non-whitespace characters use a monospace font (`MONO_HINTS`) into fenced ```` ``` ```` blocks.
     - **Headings:** Maps relative font sizes (`1.55x` → `#`, `1.32x` → `##`, `1.16x` → `###`).
     - **Paragraphs:** Joins wrapped lines and repairs end-of-line hyphenation (`exam-\nple` → `example`).
   - `convert_pdf_to_book()`: Builds contiguous page ranges, writes `chapters/NNN-slug.md`, optionally calls `cleanup_markdown()`, writes `book.json`, and updates SQLite + FTS5 while reporting progress via a callback.

4. **`llm_cleanup.py`**
   - Sends a chapter's Markdown to `POST {base_url}/chat/completions` (`temperature: 0.0`) with a strict typesetting prompt forbidding rewriting, summarizing, or omitting prose — strictly repairing headings, line wraps, and code fences.
   - If the optional LLM call fails, `converter.py` falls back to the local PyMuPDF output so conversion still completes.

5. **`db.py`**
   - Manages four tables: `books`, `chapters_fts` (SQLite **FTS5** virtual table with `porter unicode61` tokenizer), `reading_progress`, and `jobs`.
   - `search_book()` converts whitespace-separated terms into escaped prefix queries (`"term"*`) and uses `snippet(chapters_fts, 3, char(0), char(1), '…', 20)` so highlighted excerpts never inject raw HTML.

6. **`main.py`**
   - Serves the REST API under `/api/...` with restricted localhost CORS (`PDF2BOOK_CORS_ORIGINS`), security response headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`), and centralized path helpers (`_book_dir()`, `_chapter_path()`, `_find_chapter()`) that enforce strict slug and directory containment.
   - `POST /api/books/upload` streams uploads in 1 MB chunks up to `PDF2BOOK_MAX_UPLOAD_MB` (default `200` MB), validates the `%PDF-` magic bytes, creates a job row, and submits `_run_conversion_job` to the `ThreadPoolExecutor`. The temp PDF is deleted in `finally:`.
   - `PUT /api/books/{slug}/chapters/{chapter_id}` writes edited Markdown back to disk, updates `book.json` if the title changed, and immediately re-indexes the chapter in FTS5.
   - `GET /api/books/{slug}/images/{image_name}` restricts lookups to bare filenames inside `books/<slug>/images/`.

### Frontend (`frontend/src/`)

1. **`api.ts`**
   - Typed `fetch` wrapper for all backend endpoints (proxied from Vite's dev server to `http://127.0.0.1:8000` via `vite.config.ts`).

2. **`App.tsx`**
   - Switches between `<Library />` and `<Reader />` via `activeBook` state.
   - Polls `/api/books`, `/api/jobs`, and `/api/health` every 1.5s while any job is `queued` or `running`.

3. **`components/Library.tsx`**
   - Upload panel (PDF picker + optional LLM cleanup toggle, disabled until `/api/health` reports LLM configuration), live job progress bars, and bookshelf cards with reading progress and **Read / Resume / Delete** actions.

4. **`components/Reader.tsx`**
   - mdBook-style layout: collapsible left TOC sidebar (with green checkmarks for completed chapters), top toolbar (menu toggle, search, mark read, edit), scrollable reading pane, and bottom Previous/Next buttons.
   - Rewrites relative `../images/<name>` URLs to `/api/books/{slug}/images/{name}` while delegating all other URLs to `react-markdown`'s `defaultUrlTransform`.
   - Keyboard shortcuts: `←` / `→` navigate chapters, `/` opens search (disabled while typing or editing).
   - In-app editor toggles between rendered Markdown and a raw `<textarea>` + title input backed by `PUT`.

5. **`components/SearchModal.tsx`**
   - Debounces input by 180ms, calls `/api/books/{slug}/search`, and splits each snippet on `\u0000` / `\u0001` sentinels to render `<mark>` highlights safely in React JSX.

6. **`styles.css`**
   - CSS variables defining the dark palette (`#16181d` background, `#1e2128` sidebar, `#232730` code/editor surfaces, `#d6dae2` text, `#58a6ff` accent), fixed-sidebar flexbox reader shell, and modal styling.

## Quick Start

### 1. Backend (FastAPI + PyMuPDF)
```bash
cd backend
uv venv
source .venv/bin/activate
uv pip install -e .
uvicorn pdf2book.main:app --reload --port 8000
```

### 2. Frontend (React + Vite)
```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173).

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `PDF2BOOK_BOOKS_DIR` | `./books` | Directory where converted books are stored |
| `PDF2BOOK_DATA_DIR` | `./data` | Directory where `pdf2book.db` is stored |
| `PDF2BOOK_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed CORS origins |
| `PDF2BOOK_MAX_UPLOAD_MB` | `200` | Maximum allowed PDF upload size in MB |
| `PDF2BOOK_LLM_BASE_URL` | *(unset)* | OpenAI-compatible API base URL (enables optional cleanup) |
| `PDF2BOOK_LLM_API_KEY` | *(unset)* | Bearer API key for the LLM endpoint |
| `PDF2BOOK_LLM_MODEL` | *(unset)* | Model name for the LLM endpoint |

## Optional LLM Cleanup Configuration
Export these environment variables before starting the backend (works with OpenAI, OpenRouter, Ollama, etc.):

Example given with ollama

```bash
export PDF2BOOK_LLM_BASE_URL="http://localhost:11434/v1"
export PDF2BOOK_LLM_API_KEY="ollama"
export PDF2BOOK_LLM_MODEL="qwen2.5-coder:7b"
```

When configured, the **Optional LLM cleanup** checkbox in the upload panel becomes active.

## License

This project is licensed under the [MIT License](LICENSE).


## Credits

- Built with Google Antigravity (model Gemini Helium)
