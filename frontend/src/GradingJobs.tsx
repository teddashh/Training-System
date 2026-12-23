import { useEffect, useState } from 'react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Spinner } from './ui';

interface Failure {job: string; revision: string; exam: string; question: number}
interface Jobs {counts: {queued: number; running: number; failed: number}; items: Failure[]; pages: number}

export default function GradingJobs() {
  const locale = useLocale();
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Jobs>();
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError('');
    setSelected('');
    api<Jobs>(`grading/jobs/?page=${page}`, 'GET', undefined, 15000, undefined, controller.signal)
      .then(rows => { if (!controller.signal.aborted) setData(rows); })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [page, reload]);

  async function retry({job, revision}: Failure) {
    if (busy || selected !== job) return;
    setBusy(true);
    setError('');
    try {
      await api('grading/jobs/', 'POST', {job, revision}, 15000);
      if (page > 1 && data?.items.length === 1) setPage(page - 1);
      setReload(v => v + 1);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      setSelected('');
    }
  }

  return <section className="panel readiness-panel" aria-labelledby="grading-title">
    <div className="management-section-heading">
      <h2 id="grading-title">{t('Program grading queue')}</h2>
      <button className="btn small" disabled={busy} onClick={() => {
        if (!data) setPage(1);
        setReload(v => v + 1);
      }}>{t('Refresh')}</button>
    </div>
    <p>{t('Submitted exams only. Check the grading service before retrying a failed job.')}</p>
    <ErrorBox message={error}/>
    {!data && !error && <Spinner/>}
    {data && <>
      <p role="status">{t('{queued} queued, {running} running, {failed} failed', data.counts)}</p>
      {data.items.map(row => <article className="form-section" key={row.job}>
        <strong>{row.exam} · {t('Question')} #{row.question}</strong>
        <p>{new Date(row.revision).toLocaleString(locale)} · {row.job.slice(0, 8)}</p>
        {selected !== row.job
          ? <button className="btn" disabled={busy} onClick={() => setSelected(row.job)}>{t('Retry grading')}</button>
          : <div className="heading-actions">
              <button className="btn" disabled={busy} onClick={() => setSelected('')}>{t('Cancel')}</button>
              <button className="btn primary" disabled={busy} onClick={() => void retry(row)}>{t('Confirm retry')}</button>
            </div>}
      </article>)}
      {data.pages > 1 && <div className="heading-actions">
        <button className="btn" disabled={busy || page <= 1} onClick={() => setPage(page - 1)}>{t('Previous')}</button>
        <span>{page} / {data.pages}</span>
        <button className="btn" disabled={busy || page >= data.pages} onClick={() => setPage(page + 1)}>{t('Next')}</button>
      </div>}
    </>}
  </section>;
}
