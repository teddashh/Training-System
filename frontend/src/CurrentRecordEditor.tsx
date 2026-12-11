import { useEffect, useState, type ReactNode } from 'react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Modal, Spinner } from './ui';

/** Mount the form only after a fresh management response. List rows are never a fallback. */
export default function CurrentRecordEditor<T extends { can_manage: boolean }>({ resource, id, title, onClose, children }: {
  resource: 'exams' | 'courses';
  id: number;
  title: string;
  onClose: () => void;
  children: (record: T) => ReactNode;
}) {
  useLocale();
  const path = `${resource}/${id}/`;
  const [result, setResult] = useState<{ path: string; record?: T; error?: string }>();
  useEffect(() => {
    let active = true;
    api<T>(path).then(record => {
      // A learner may still retrieve a reduced response after management access is removed.
      if (!record.can_manage) throw new Error(t('The operation could not be completed. Please try again.'));
      if (active) setResult({ path, record });
    }).catch(reason => {
      if (active) setResult({ path, error: reason.message || t('The operation could not be completed. Please try again.') });
    });
    return () => { active = false; };
  }, [path]);
  const current = result?.path === path ? result : undefined;
  if (current?.record) return children(current.record);
  // The loading frame has the form's size, so nothing moves when the form arrives. A failure is a short dialog.
  if (!current?.error) return <Modal title={title} onClose={onClose} wide className="record-editor">
    <div className="modal-form" aria-busy="true"><Spinner /></div>
  </Modal>;
  return <Modal title={title} onClose={onClose} wide>
    <div className="modal-form">
      <ErrorBox message={current.error} />
      <div className="modal-footer"><button type="button" className="btn" onClick={onClose}>{t('Close')}</button></div>
    </div>
  </Modal>;
}
