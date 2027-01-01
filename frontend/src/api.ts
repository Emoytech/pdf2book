export interface ChapterEntry {
  id: string;
  title: string;
  file: string;
  level: number;
  page_start: number | null;
  page_end: number | null;
}

export interface BookManifest {
  slug: string;
  title: string;
  author: string;
  source_filename: string;
  page_count: number;
  created_at: string;
  chapters: ChapterEntry[];
}

export interface BookSummary {
  slug: string;
  title: string;
  author: string;
  page_count: number;
  chapter_count: number;
  last_chapter_id: string | null;
  last_scroll_pct: number;
  read_chapters: number;
}

export interface ChapterContent {
  book_slug: string;
  chapter: ChapterEntry;
  markdown: string;
  prev_id: string | null;
  next_id: string | null;
}

export interface SearchHit {
  chapter_id: string;
  chapter_title: string;
  snippet: string;
}

export interface JobStatus {
  id: string;
  filename: string;
  book_slug: string | null;
  status: 'queued' | 'running' | 'completed' | 'failed';
  progress: number;
  message: string;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface BookProgress {
  last_chapter_id: string | null;
  last_scroll_pct: number;
  completed_chapters: string[];
}

export interface HealthInfo {
  status: string;
  llm_cleanup_configured: boolean;
  llm_model: string | null;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => req<HealthInfo>('/api/health'),
  listBooks: () => req<BookSummary[]>('/api/books'),
  listJobs: () => req<JobStatus[]>('/api/jobs'),
  uploadBook: (file: File, useLlmCleanup: boolean) => {
    const form = new FormData();
    form.append('file', file);
    form.append('use_llm_cleanup', String(useLlmCleanup));
    return req<JobStatus>('/api/books/upload', { method: 'POST', body: form });
  },
  deleteBook: (slug: string) =>
    req<{ deleted: string }>(`/api/books/${encodeURIComponent(slug)}`, { method: 'DELETE' }),
  getBook: (slug: string) => req<BookManifest>(`/api/books/${encodeURIComponent(slug)}`),
  getChapter: (slug: string, chapterId: string) =>
    req<ChapterContent>(`/api/books/${encodeURIComponent(slug)}/chapters/${encodeURIComponent(chapterId)}`),
  updateChapter: (slug: string, chapterId: string, markdown: string, title?: string) =>
    req<ChapterContent>(`/api/books/${encodeURIComponent(slug)}/chapters/${encodeURIComponent(chapterId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ markdown, title }),
    }),
  search: (slug: string, q: string) =>
    req<SearchHit[]>(`/api/books/${encodeURIComponent(slug)}/search?q=${encodeURIComponent(q)}`),
  getProgress: (slug: string) =>
    req<BookProgress>(`/api/books/${encodeURIComponent(slug)}/progress`),
  saveProgress: (slug: string, chapter_id: string, scroll_pct: number, completed = false) =>
    req<BookProgress>(`/api/books/${encodeURIComponent(slug)}/progress`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chapter_id, scroll_pct, completed }),
    }),
};
