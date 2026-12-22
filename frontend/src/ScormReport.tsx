import { useEffect, useState } from 'react';
import { api } from './api';
import { formatDateTime } from './datetime';
import { t, useLocale } from './i18n';
import type { Course } from './types';
import { Empty, ErrorBox, Modal, Spinner } from './ui';

type Interaction = { id?: string; description?: string; response?: string; type?: string; result?: string; latency?: string };
type Session = {
  id: number; learner: string; activity?: string; package: string; version: string; started_at: string; saved_at: string | null;
  centiseconds: number; feedback: string; status: string | null; success: string | null;
  score: string | null; scaled: boolean; interactions: Interaction[]; comments: string[];
};
type Page = { items: Session[]; next: number | null };

function outcome(value?: string | null) {
  switch (value) {
    case 'completed': return t('Completed');
    case 'incomplete': return t('Incomplete');
    case 'passed': return t('Passed');
    case 'failed': return t('Failed');
    case 'correct': return t('Correct');
    case 'wrong':
    case 'incorrect': return t('Incorrect');
    case 'not attempted': return t('Not attempted');
    case 'unknown': return t('Unknown');
    default: return value || '—';
  }
}

export default function ScormReport({ course, mine = false, onClose }: {
  course: Course; mine?: boolean; onClose: () => void;
}) {
  const locale = useLocale();
  const [search, setSearch] = useState('');
  const [cursors, setCursors] = useState<number[]>([]);
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<number | null>(null);
  const path = `courses/${course.id}/scorm-sessions/`;
  useEffect(() => {
    let active = true;
    const params = new URLSearchParams();
    if (mine) params.set('mine', '1');
    if (search) params.set('search', search);
    if (cursors.length) params.set('before', String(cursors[cursors.length - 1]));
    setError('');
    setPage(null);
    api<Page>(path + '?' + params, 'GET', undefined, 15000)
      .then(data => { if (active) setPage(data); })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, mine, search, cursors, refresh]);

  async function submit(session: number, feedback: string) {
    setSaving(true); setError(''); setSaved(null);
    try {
      await api(path, 'POST', { session, feedback }, 15000);
      setSaved(session);
      setRefresh(n => n + 1);
    } catch (err) { setError((err as Error).message); }
    finally { setSaving(false); }
  }

  return <Modal title={mine ? t('My SCORM activity') : t('SCORM activity')} wide onClose={onClose} closeDisabled={saving}>
    <div className="modal-form" style={{ overflowWrap: 'anywhere' }}>
      <h3>{course.title}</h3>
      {!mine && <form onSubmit={e => {
        e.preventDefault(); setCursors([]); setSearch(String(new FormData(e.currentTarget).get('search') || '').trim());
      }}>
        <label>{t('Search people')}<input name="search" type="search" maxLength={100} disabled={saving} /></label>
        <button type="submit" disabled={saving}>{t('Search')}</button>
      </form>}
      <ErrorBox message={error} />
      {error && !page && <button type="button" onClick={() => setRefresh(n => n + 1)}>{t('Try again')}</button>}
      {!page && !error && <Spinner />}
      {page && !page.items.length && <Empty />}
      {page?.items.map(row => <details key={row.id} open={saved === row.id}>
        <summary>{row.learner} · {row.activity && row.activity + ' · '}{formatDateTime(row.started_at, locale)} · {row.saved_at ? outcome(row.status) : t('Not saved')}</summary>
        <p>{row.package} (SCORM {row.version})</p>
        <p>{t('Duration')} · {(row.centiseconds / 100).toLocaleString(locale)} {t('seconds')}
          {row.saved_at && <> · {t('Last saved')} {formatDateTime(row.saved_at, locale)}</>}</p>
        {row.success && <p>{t('Result')} · {outcome(row.success)}</p>}
        {row.score != null && <p>{row.scaled ? t('Scaled score') : t('Score')} · {row.score}</p>}
        {row.interactions.map((item, i) => <div key={i}>
          <strong>{i + 1}. {item.description || item.id || item.type}</strong>
          <p>{t('Response')} · {item.response || '—'} · {t('Result')} · {outcome(item.result)} {item.latency}</p>
        </div>)}
        {row.comments.length > 0 && <h4>{t('Learner comments')}</h4>}
        {row.comments.map((message, i) => <p key={i}>{message}</p>)}
        {!mine && row.saved_at ? <form onSubmit={e => {
          e.preventDefault(); void submit(row.id, String(new FormData(e.currentTarget).get('feedback') || ''));
        }}>
          <label>{row.activity ? t('Feedback for this learner and lesson') : t('Feedback for this learner and package')}
            <textarea disabled={saving} name="feedback" rows={3} maxLength={4000} defaultValue={row.feedback} onChange={() => setSaved(null)} />
          </label>
          <button type="submit" disabled={saving}>{t('Save feedback')}</button>
          {saved === row.id && <span role="status">{t('Saved')}</span>}
        </form> : row.feedback && <p>{t('Feedback')} · {row.feedback}</p>}
      </details>)}
      <div className="actions">
        {cursors.length > 0 && <button type="button" disabled={saving} onClick={() => setCursors(cursors.slice(0, -1))}>{t('Previous')}</button>}
        {page?.next && <button type="button" disabled={saving} onClick={() => setCursors([...cursors, page.next!])}>{t('Next')}</button>}
      </div>
    </div>
  </Modal>;
}
