import { useState } from 'react';
import { options } from './options';
import { api } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Modal } from './ui';

export default function DuplicateTraining<T extends { id: number }>({ kind, target, onDuplicated }: {
  kind: 'course' | 'exam'; target: { id: number }; onDuplicated: (copy: T) => void;
}) {
  useLocale();
  const [open, setOpen] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function duplicate() {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const copy = await api<T>(`${kind === 'course' ? 'courses' : 'exams'}/${target.id}/duplicate/`, 'POST', {});
      setOpen(false); onDuplicated(copy);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  if (!options.duplicate) return null;
  return <><button type="button" onClick={() => { setError(''); setOpen(true); }}>{t('Duplicate')}</button>
    {open && <Modal title={t('Duplicate')} onClose={() => setOpen(false)} closeDisabled={busy}>
      <div className="modal-form">
      <p>{t(kind === 'exam'
        ? 'A draft copy will be created with the same questions and settings. Results and invitations are not copied.'
        : 'A draft copy will be created with the same content, materials and exams. Sessions, registrations and results are not copied.')}</p>
      <ErrorBox message={error} />
      <div className="modal-footer">
        <button type="button" className="btn" disabled={busy} onClick={() => setOpen(false)}>{t('Cancel')}</button>
        <button type="button" className="btn primary" disabled={busy} onClick={() => void duplicate()}>{t('Duplicate')}</button>
      </div>
      </div>
    </Modal>}
  </>;
}
