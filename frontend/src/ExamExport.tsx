import { useState } from 'react';
import { downloadFile } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Modal } from './ui';
import type { Exam } from './types';
import { options } from './options';

export default function ExamExport({ exam, onClose }: { exam: Exam | null; onClose: () => void }) {
  useLocale();
  const [format, setFormat] = useState('csv'), [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function download(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true); setError('');
    try {
      const query = new URLSearchParams({ format });
      if (exam) query.set('exam', String(exam.id));
      await downloadFile(`exam-exports/?${query}`, `exams${format === 'ibmi' ? '-passed-as400' : ''}.csv`);
      onClose();
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title={t(exam ? 'Export exam' : 'Export all exams')} onClose={onClose} closeDisabled={busy}>
    <form className="modal-form" onSubmit={download}>
      {exam ? <><h3>{exam.title}</h3><p className="muted">{exam.record_id}</p></>
        : <p>{t('Export scope: all exams you can report on. Search and course filters do not limit this export.')}</p>}
      {options.as400_results && <label>{t('Export format')}{' '}<select value={format} onChange={event => setFormat(event.target.value)} disabled={busy}>
        <option value="csv">{t('CSV report')}</option>
        <option value="ibmi">{t('Passed only for AS/400')}</option>
      </select></label>}
      <p className="muted">{format === 'ibmi' ? t('Seven-column CSV of passed results, one row per employee and exam using the latest passing submission. Employee ID first; e-mail fallback. No passing results means headers only.') : t('CSV report with submitted results, exam IDs and versions, employee IDs and e-mail addresses.')}</p>
      <ErrorBox message={error} />
      <div className="modal-footer">
        <button type="button" className="btn" disabled={busy} onClick={onClose}>{t('Cancel')}</button>
        <button type="submit" className="btn primary" disabled={busy}>{t(busy ? 'Preparing…' : 'Download')}</button>
      </div>
    </form>
  </Modal>;
}
