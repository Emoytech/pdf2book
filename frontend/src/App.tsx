import { useCallback, useEffect, useState } from 'react';
import { api, BookSummary, HealthInfo, JobStatus } from './api';
import { Library } from './components/Library';
import { Reader } from './components/Reader';

export default function App() {
  const [books, setBooks] = useState<BookSummary[]>([]);
  const [jobs, setJobs] = useState<JobStatus[]>([]);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [activeBook, setActiveBook] = useState<{ slug: string; chapterId?: string | null } | null>(null);

  const refresh = useCallback(async () => {
    const [b, j, h] = await Promise.all([api.listBooks(), api.listJobs(), api.health()]);
    setBooks(b);
    setJobs(j);
    setHealth(h);
  }, []);

  useEffect(() => {
    refresh().catch(() => {});
  }, [refresh]);

  useEffect(() => {
    const hasRunning = jobs.some((j) => j.status === 'queued' || j.status === 'running');
    if (!hasRunning) return;
    const timer = window.setInterval(() => {
      refresh().catch(() => {});
    }, 1500);
    return () => window.clearInterval(timer);
  }, [jobs, refresh]);

  if (activeBook) {
    return (
      <Reader
        slug={activeBook.slug}
        initialChapterId={activeBook.chapterId}
        onBackToLibrary={() => {
          setActiveBook(null);
          refresh().catch(() => {});
        }}
      />
    );
  }

  return (
    <Library
      books={books}
      jobs={jobs}
      health={health}
      onOpenBook={(slug, chapterId) => setActiveBook({ slug, chapterId })}
      onRefresh={refresh}
    />
  );
}
