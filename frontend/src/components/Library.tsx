import { useRef, useState } from 'react';
import { BookOpen, Trash2, Upload } from 'lucide-react';
import { api, BookSummary, HealthInfo, JobStatus } from '../api';

interface Props {
  books: BookSummary[];
  jobs: JobStatus[];
  health: HealthInfo | null;
  onOpenBook: (slug: string, chapterId?: string | null) => void;
  onRefresh: () => Promise<void>;
}

export function Library({ books, jobs, health, onOpenBook, onRefresh }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [useLlm, setUseLlm] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleUpload = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    setUploading(true);
    try {
      await api.uploadBook(file, useLlm);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  };

  const handleDelete = async (slug: string, title: string) => {
    if (!window.confirm(`Delete "${title}" and all converted chapters?`)) return;
    await api.deleteBook(slug);
    await onRefresh();
  };

  const activeJobs = jobs.filter((j) => j.status === 'queued' || j.status === 'running' || j.status === 'failed').slice(0, 5);

  return (
    <div className="library-page">
      <header className="library-header">
        <div>
          <h1>pdf2book</h1>
          <p className="library-subtitle">
            Local-first PDF to mdBook-style reader. Convert once, read cleanly, edit anytime.
          </p>
        </div>
      </header>

      <section className="upload-panel">
        <div>
          <strong>Add a technical book PDF</strong>
          <div className="book-meta">
            Splits by PDF bookmarks first, falls back to heading heuristics, and saves editable Markdown.
          </div>
        </div>
        <div className="upload-controls">
          <label className="book-meta" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <input
              type="checkbox"
              checked={useLlm}
              disabled={!health?.llm_cleanup_configured}
              onChange={(e) => setUseLlm(e.target.checked)}
            />
            Optional LLM cleanup
            {!health?.llm_cleanup_configured && ' (not configured)'}
          </label>
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,application/pdf"
            hidden
            onChange={(e) => handleUpload(e.target.files?.[0])}
          />
          <button
            className="btn btn-primary"
            disabled={uploading}
            onClick={() => inputRef.current?.click()}
          >
            <Upload size={16} />
            {uploading ? 'Uploading…' : 'Upload PDF'}
          </button>
        </div>
      </section>

      {error && <div className="job-card" style={{ borderColor: '#f87171', color: '#fca5a5' }}>{error}</div>}

      {activeJobs.length > 0 && (
        <section className="jobs-list">
          {activeJobs.map((job) => (
            <div key={job.id} className="job-card">
              <div className="job-row">
                <strong>{job.filename}</strong>
                <span>{job.status === 'failed' ? `Failed: ${job.error}` : job.message}</span>
              </div>
              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{
                    width: `${Math.round(job.progress * 100)}%`,
                    background: job.status === 'failed' ? '#dc2626' : undefined,
                  }}
                />
              </div>
            </div>
          ))}
        </section>
      )}

      <section>
        {books.length === 0 ? (
          <div className="empty-state">
            No books yet. Upload a PDF above to generate your first book.
          </div>
        ) : (
          <div className="books-grid">
            {books.map((book) => {
              const pct = book.chapter_count
                ? Math.round((book.read_chapters / book.chapter_count) * 100)
                : 0;
              return (
                <article key={book.slug} className="book-card">
                  <h3>{book.title}</h3>
                  <div className="book-meta">
                    {book.author ? `${book.author} · ` : ''}
                    {book.page_count} pages · {book.chapter_count} chapters
                  </div>
                  <div className="progress-track" title={`${pct}% chapters read`}>
                    <div className="progress-fill" style={{ width: `${pct}%` }} />
                  </div>
                  <div className="book-meta">
                    {book.read_chapters}/{book.chapter_count} chapters read ({pct}%)
                  </div>
                  <div className="book-actions">
                    <button
                      className="btn btn-primary"
                      onClick={() => onOpenBook(book.slug, book.last_chapter_id)}
                    >
                      <BookOpen size={15} />
                      {book.last_chapter_id ? 'Resume' : 'Read'}
                    </button>
                    <button
                      className="btn-icon"
                      title="Delete book"
                      onClick={() => handleDelete(book.slug, book.title)}
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
