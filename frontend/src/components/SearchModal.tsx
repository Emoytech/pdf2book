import { useEffect, useState } from 'react';
import { Search, X } from 'lucide-react';
import { api, SearchHit } from '../api';

interface Props {
  bookSlug: string;
  onSelectChapter: (chapterId: string) => void;
  onClose: () => void;
}

const MARK_START = '\u0000';
const MARK_END = '\u0001';

function renderSnippet(snippet: string) {
  const parts: Array<{ text: string; hit: boolean }> = [];
  let cursor = 0;
  while (cursor < snippet.length) {
    const start = snippet.indexOf(MARK_START, cursor);
    if (start === -1) {
      parts.push({ text: snippet.slice(cursor), hit: false });
      break;
    }
    if (start > cursor) {
      parts.push({ text: snippet.slice(cursor, start), hit: false });
    }
    const end = snippet.indexOf(MARK_END, start + 1);
    if (end === -1) {
      parts.push({ text: snippet.slice(start + 1), hit: true });
      break;
    }
    parts.push({ text: snippet.slice(start + 1, end), hit: true });
    cursor = end + 1;
  }
  return parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>));
}

export function SearchModal({ bookSlug, onSelectChapter, onClose }: Props) {
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setHits([]);
      return;
    }
    const timer = window.setTimeout(async () => {
      setLoading(true);
      try {
        setHits(await api.search(bookSlug, trimmed));
      } catch {
        setHits([]);
      } finally {
        setLoading(false);
      }
    }, 180);
    return () => window.clearTimeout(timer);
  }, [bookSlug, query]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="search-input-row">
          <Search size={18} color="var(--fg-muted)" />
          <input
            autoFocus
            placeholder="Search this book…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button className="btn-icon" onClick={onClose} title="Close">
            <X size={18} />
          </button>
        </div>
        <div className="search-results">
          {loading && <div className="empty-state">Searching…</div>}
          {!loading && query.trim() && hits.length === 0 && (
            <div className="empty-state">No matches found.</div>
          )}
          {!loading && !query.trim() && (
            <div className="empty-state">Type keywords to search across all chapters.</div>
          )}
          {hits.map((hit, idx) => (
            <button
              key={`${hit.chapter_id}-${idx}`}
              className="search-hit"
              onClick={() => {
                onSelectChapter(hit.chapter_id);
                onClose();
              }}
            >
              <div className="search-hit-title">{hit.chapter_title}</div>
              <div className="search-hit-snippet">{renderSnippet(hit.snippet)}</div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
