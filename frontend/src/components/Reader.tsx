import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown, { defaultUrlTransform } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Edit3,
  Library as LibraryIcon,
  Menu,
  Save,
  Search,
  X,
} from 'lucide-react';
import { api, BookManifest, ChapterContent } from '../api';
import { SearchModal } from './SearchModal';

interface Props {
  slug: string;
  initialChapterId?: string | null;
  onBackToLibrary: () => void;
}

export function Reader({ slug, initialChapterId, onBackToLibrary }: Props) {
  const [manifest, setManifest] = useState<BookManifest | null>(null);
  const [chapterId, setChapterId] = useState<string | null>(initialChapterId ?? null);
  const [content, setContent] = useState<ChapterContent | null>(null);
  const [completed, setCompleted] = useState<Set<string>>(new Set());
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [searchOpen, setSearchOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draftTitle, setDraftTitle] = useState('');
  const [draftMd, setDraftMd] = useState('');
  const [saving, setSaving] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      const [m, prog] = await Promise.all([api.getBook(slug), api.getProgress(slug)]);
      if (!active) return;
      setManifest(m);
      setCompleted(new Set(prog.completed_chapters));
      const target =
        initialChapterId && m.chapters.some((c) => c.id === initialChapterId)
          ? initialChapterId
          : prog.last_chapter_id && m.chapters.some((c) => c.id === prog.last_chapter_id)
            ? prog.last_chapter_id
            : m.chapters[0]?.id ?? null;
      setChapterId(target);
    })();
    return () => {
      active = false;
    };
  }, [slug, initialChapterId]);

  useEffect(() => {
    if (!chapterId) return;
    let active = true;
    setEditing(false);
    (async () => {
      const ch = await api.getChapter(slug, chapterId);
      if (!active) return;
      setContent(ch);
      setDraftTitle(ch.chapter.title);
      setDraftMd(ch.markdown);
      scrollRef.current?.scrollTo({ top: 0 });
      api.saveProgress(slug, chapterId, 0, false).catch(() => {});
    })();
    return () => {
      active = false;
    };
  }, [slug, chapterId]);

  const markReadAndSave = useCallback(
    async (cid: string, isDone: boolean, pct = 0) => {
      const prog = await api.saveProgress(slug, cid, pct, isDone);
      setCompleted(new Set(prog.completed_chapters));
    },
    [slug]
  );

  const handleSaveEdit = async () => {
    if (!chapterId) return;
    setSaving(true);
    try {
      const updated = await api.updateChapter(slug, chapterId, draftMd, draftTitle);
      setContent(updated);
      setManifest((prev) =>
        prev
          ? {
              ...prev,
              chapters: prev.chapters.map((c) => (c.id === chapterId ? updated.chapter : c)),
            }
          : prev
      );
      setEditing(false);
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (editing || searchOpen) return;
      const target = e.target as HTMLElement | null;
      if (target && ['INPUT', 'TEXTAREA'].includes(target.tagName)) return;
      if (e.key === '/') {
        e.preventDefault();
        setSearchOpen(true);
      } else if (e.key === 'ArrowRight' && content?.next_id) {
        setChapterId(content.next_id);
      } else if (e.key === 'ArrowLeft' && content?.prev_id) {
        setChapterId(content.prev_id);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [editing, searchOpen, content]);

  const isCompleted = chapterId ? completed.has(chapterId) : false;

  return (
    <div className="reader-shell">
      {sidebarOpen && (
        <aside className="sidebar">
          <div className="sidebar-header">
            <span className="sidebar-title" title={manifest?.title}>
              {manifest?.title ?? 'Loading…'}
            </span>
            <button className="btn-icon" title="Back to library" onClick={onBackToLibrary}>
              <LibraryIcon size={17} />
            </button>
          </div>
          <nav className="sidebar-toc">
            {manifest?.chapters.map((ch) => (
              <button
                key={ch.id}
                className={`toc-item level-${ch.level} ${ch.id === chapterId ? 'active' : ''}`}
                onClick={() => setChapterId(ch.id)}
              >
                <span>{ch.title}</span>
                {completed.has(ch.id) && <CheckCircle2 size={14} color="#16a34a" />}
              </button>
            ))}
          </nav>
        </aside>
      )}

      <div className="reader-main">
        <header className="topbar">
          <div className="topbar-group">
            <button className="btn-icon" title="Toggle sidebar" onClick={() => setSidebarOpen((v) => !v)}>
              <Menu size={18} />
            </button>
            <button className="btn-icon" title="Search (/)" onClick={() => setSearchOpen(true)}>
              <Search size={17} />
            </button>
          </div>
          <div className="topbar-title">{content?.chapter.title ?? manifest?.title ?? ''}</div>
          <div className="topbar-group">
            {chapterId && !editing && (
              <>
                <button
                  className="btn"
                  onClick={() => markReadAndSave(chapterId, true, 100)}
                  disabled={isCompleted}
                >
                  <CheckCircle2 size={15} />
                  {isCompleted ? 'Read' : 'Mark read'}
                </button>
                <button className="btn-icon" title="Edit Markdown" onClick={() => setEditing(true)}>
                  <Edit3 size={17} />
                </button>
              </>
            )}
            {editing && (
              <>
                <button className="btn btn-primary" disabled={saving} onClick={handleSaveEdit}>
                  <Save size={15} />
                  {saving ? 'Saving…' : 'Save'}
                </button>
                <button className="btn-icon" title="Cancel edit" onClick={() => setEditing(false)}>
                  <X size={18} />
                </button>
              </>
            )}
          </div>
        </header>

        <main className="reader-scroll" ref={scrollRef}>
          {editing ? (
            <div className="chapter-editor">
              <input
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                placeholder="Chapter title"
              />
              <textarea
                value={draftMd}
                onChange={(e) => setDraftMd(e.target.value)}
                spellCheck={false}
              />
            </div>
          ) : (
            content && (
              <>
                <article className="chapter-article">
                  <ReactMarkdown
                    remarkPlugins={[remarkGfm]}
                    urlTransform={(url) => {
                      if (url.startsWith('../images/')) {
                        const name = url.slice('../images/'.length);
                        if (name && !name.includes('/') && !name.includes('\\') && !name.includes('..')) {
                          return `/api/books/${encodeURIComponent(slug)}/images/${encodeURIComponent(name)}`;
                        }
                        return '';
                      }
                      return defaultUrlTransform(url);
                    }}
                  >
                    {content.markdown}
                  </ReactMarkdown>
                </article>
                <nav className="chapter-nav">
                  {content.prev_id ? (
                    <button className="btn" onClick={() => setChapterId(content.prev_id)}>
                      <ChevronLeft size={16} />
                      Previous
                    </button>
                  ) : (
                    <span />
                  )}
                  {content.next_id ? (
                    <button
                      className="btn btn-primary"
                      onClick={() => {
                        if (chapterId) markReadAndSave(chapterId, true, 100);
                        setChapterId(content.next_id);
                      }}
                    >
                      Next
                      <ChevronRight size={16} />
                    </button>
                  ) : (
                    <span />
                  )}
                </nav>
              </>
            )
          )}
        </main>
      </div>

      {searchOpen && (
        <SearchModal
          bookSlug={slug}
          onSelectChapter={(cid) => setChapterId(cid)}
          onClose={() => setSearchOpen(false)}
        />
      )}
    </div>
  );
}
