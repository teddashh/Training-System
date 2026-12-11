import { useEffect, useState } from 'react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { Badge, ErrorBox, Modal, Spinner } from './ui';
import TimeDisplay from './TimeDisplay';

export type RecordMetadata = { record_id?: string; current_version?: number | null };
type History = {
  record_id: string;
  current_version: number | null;
  versions: { number: number; created_at: string; actor: string | null; baseline: boolean; content_hash: string }[];
};

export function RecordIdentity({ record }: { record: RecordMetadata }) {
  useLocale();
  if (!record.record_id) return null;
  return <span>{record.record_id}{' · '}{record.current_version == null ? t('Version not recorded') : t('Version {number}', { number: record.current_version })}</span>;
}

/** Only metadata is requested or rendered here; historical questions and answers stay on the server. */
export default function RecordHistory({ kind, record, onClose }: {
  kind: 'exams' | 'courses'; record: RecordMetadata & { id: number; title: string }; onClose: () => void;
}) {
  useLocale();
  const [history, setHistory] = useState<History | null>(null), [error, setError] = useState(''), [reload, setReload] = useState(0);
  useEffect(() => {
    let alive = true;
    setHistory(null); setError('');
    api<History>(`${kind}/${record.id}/versions/`).then(value => { if (alive) setHistory(value); }).catch(reason => { if (alive) setError(reason.message); });
    return () => { alive = false; };
  }, [kind, record.id, reload]);
  return <Modal title={t('Version history')} onClose={onClose}>
    <div className="modal-form">
      <h3>{record.title}</h3>
      <p className="muted"><RecordIdentity record={history || record} /></p>
      <ErrorBox message={error} />
      {error && <button type="button" className="btn" onClick={() => setReload(value => value + 1)}>{t('Try again')}</button>}
      {!history && !error && <Spinner />}
      {history && <>
        <p className="muted">{t('A baseline records existing content when tracking began. Earlier edits and their authors are unknown.')}</p>
        {history.versions.length ? <div className="training-section">{history.versions.map(version => <div key={version.number}>
          <p><strong>{t('Version {number}', { number: version.number })}</strong>{' '}{version.baseline && <Badge tone="neutral">{t('Baseline')}</Badge>}</p>
          <p><TimeDisplay start={version.created_at} /></p>
          <p className="muted">{version.actor ? t('Recorded by {actor}', { actor: version.actor }) : t('Author unknown')}</p>
        </div>)}</div> : <p className="muted">{t('No versions recorded yet.')}</p>}
      </>}
      <div className="modal-footer"><button type="button" className="btn" onClick={onClose}>{t('Close')}</button></div>
    </div>
  </Modal>;
}
