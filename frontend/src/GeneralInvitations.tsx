import { invitationExam } from './invitationExam';
import {quizLinkOptions} from './materialSettings';
import { useEffect, useState } from 'react';
import { Ban, Check, Copy } from 'lucide-react';
import { api, ApiError } from './api';
import { ExamWindowFields, AttemptRuleFields } from './ExamRuleFields';
import { formatDateTime, localDateTimeToIso, toLocalDateTime } from './datetime';
import { retryPolicyText } from './RetryPolicy';
import { countLabel, getLocale, t, useLocale } from './i18n';
import type { Exam, GeneralInvitation } from './types';
import { Badge, ErrorBox, Modal } from './ui';

export default function GeneralInvitations({ exams, requestedExam, open, onClose, refresh, onSaved, onError }: {
  exams: Exam[];
  requestedExam?: string | null;
  open: boolean;
  onClose: () => void;
  refresh: number;
  onSaved: () => void;
  onError: (message: string) => void;
}) {
  const locale = useLocale();
  const defaultExam = invitationExam(exams, requestedExam);
  const [materials,setMaterials]=useState<NonNullable<GeneralInvitation["materials"]>>("set");
  const [rows, setRows] = useState<GeneralInvitation[]>([]);
  const [created, setCreated] = useState<GeneralInvitation | null>(null);
  const [revoking, setRevoking] = useState<GeneralInvitation | null>(null);
  const [exam, setExam] = useState(defaultExam);
  const [useExamRules, setUseExamRules] = useState(true);
  const [start, setStart] = useState(''), [end, setEnd] = useState('');
  const [limit, setLimit] = useState(2), [retryInterval, setRetryInterval] = useState(0);
  const [renew, setRenew] = useState(false), [renewUnit, setRenewUnit] = useState(1440), [renewValue, setRenewValue] = useState(1);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const selectedExam = exams.find(row => String(row.id) === exam);
  function prefill(selected?: Exam) {
    const reset = selected?.attempt_reset_minutes || 0;
    const unit = !reset || reset % 1440 === 0 ? 1440 : reset % 60 === 0 ? 60 : 1;
    setStart(selected?.starts_at ? toLocalDateTime(selected.starts_at) : '');
    setEnd(selected?.ends_at ? toLocalDateTime(selected.ends_at) : '');
    setLimit(selected?.max_attempts || 2); setRetryInterval(selected?.retry_interval_minutes || 0);
    setRenew(!!reset); setRenewUnit(unit); setRenewValue(reset ? reset / unit : 1); setFieldErrors({});
  }
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [copied, setCopied] = useState(''), [manualUrl, setManualUrl] = useState('');
  useEffect(() => {
    let alive = true;
    setLoading(true);
    api<GeneralInvitation[]>('general-invitations/')
      .then(value => { if (alive) setRows(value); })
      .catch(e => { if (alive) onError(e.message); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [refresh, locale, onError]);
  useEffect(() => {
    if (!open) return;
    setCreated(null); setUseExamRules(true); setFieldErrors({}); setError(''); setCopied(''); setManualUrl('');
    setExam(defaultExam); setMaterials("set");
    prefill(exams.find(row => String(row.id) === defaultExam));
  }, [open, defaultExam]);
  function fail(reason: unknown) {
    // Shown in the open dialog; the page's own error box is for the list and for copying from it.
    setError((reason as Error).message);
  }
  async function copy(row: GeneralInvitation) {
    if (!row.url) return;
    setError(''); onError(''); setManualUrl(''); setCopied('');
    try {
      await navigator.clipboard.writeText(row.url);
      setCopied(row.id);
    } catch {
      const message = t('Clipboard unavailable. Select and copy the link manually.');
      // In the dialog the address is in the field above the button; in the list a field appears under it.
      if (open) setError(message); else { onError(message); setManualUrl(row.url); }
    }
  }
  // A date left as the exam's is not stored, so the link keeps following the exam when its dates change.
  function ownDate(value: string, examDate?: string | null) {
    const iso = localDateTimeToIso(value, examDate);
    return iso && iso === examDate ? null : iso;
  }
  async function create(e: React.FormEvent) {
    e.preventDefault();
    if (busy || created) return;
    setBusy(true); setError(''); setFieldErrors({}); onError('');
    try {
      setCreated(await api<GeneralInvitation>('general-invitations/', 'POST', {
        exam: Number(exam), materials, own_rules: !useExamRules,
        ...(!useExamRules ? {starts_at: ownDate(start, selectedExam?.starts_at),
          ends_at: ownDate(end, selectedExam?.ends_at), max_attempts: limit,
          attempt_reset_minutes: renew ? renewValue * renewUnit : 0, retry_interval_minutes: retryInterval} : {}),
      }));
      onSaved();
    } catch (e) {
      if (e instanceof ApiError && e.fields) {
        const dates = Object.fromEntries(['starts_at', 'ends_at'].filter(key => e.fields?.[key]).map(key => {
          const value = e.fields![key];
          return [key, Array.isArray(value) ? value.join(' ') : String(value)];
        }));
        setFieldErrors(dates);
        if (Object.keys(e.fields).some(key => !(key in dates))) fail(e);
      } else fail(e);
    }
    finally { setBusy(false); }
  }
  async function revoke() {
    if (!revoking) return;
    setBusy(true); setError(''); onError('');
    try {
      await api(`general-invitations/${revoking.id}/revoke/`, 'POST', {});
      setRevoking(null); setManualUrl(''); setCopied(''); onSaved();
    } catch (e) { fail(e); }
    finally { setBusy(false); }
  }
  const states = { active: t('Active'), expired: t('Expired'), revoked: t('Disabled') };
  return <>
    {rows.length > 0 && <section className="panel general-invitations" aria-label={t('General links')}>
      <h2>{t('General links')}</h2>
      <ul className="general-invitation-list">
        {rows.map(row => {const materialLabel=quizLinkOptions.find(([value])=>value===row.materials)?.[1];return <li key={row.id}>
          <div className="general-invitation-details">
            <strong>{row.exam_title}</strong>
            {row.materials !== 'set' && materialLabel && <small className="cell-note">{t(materialLabel)}</small>}
            <small className="cell-note">{countLabel(row.participants, '{count} participant', '{count} participants')}</small>
            <small className="cell-note">{row.own_rules ? [retryPolicyText({...row, effective_attempt_limit: row.max_attempts}), row.effective_ends_at ? `${t('Closes at')}: ${formatDateTime(row.effective_ends_at, getLocale())}` : ''].filter(Boolean).join(' · ') : t('Exam rules')}</small>
          </div>
          <Badge tone={row.state === 'active' ? 'teal' : 'neutral'}>{states[row.state]}</Badge>
          <div className="heading-actions">
            {row.state === 'active' && row.url && <button type="button" className="text-btn" onClick={() => void copy(row)}>
              {copied === row.id ? <Check size={14} /> : <Copy size={14} />}
              {copied === row.id ? t('Link copied') : t('Copy link')}
            </button>}
            {row.state !== 'revoked' && <button type="button" className="text-btn danger-text" disabled={busy||loading} onClick={() => {
              setError(''); onError(''); setRevoking(row);
            }}><Ban size={14} />{t('Disable')}</button>}
          </div>
        </li>;})}
      </ul>
      {manualUrl && !open && <label className="general-invitation-manual">{t('General link')}
        <input readOnly value={manualUrl} onFocus={e => e.target.select()} />
      </label>}
    </section>}
    {open && <Modal title={t(created ? 'General link created' : 'Create general link')} closeDisabled={busy} onClose={onClose}>
      <form className="modal-form" onSubmit={create}>
        {created ? <>
          <h2>{created.exam_title}</h2>
          <div className="success-icon"><Check size={28} /></div>
          <label>{t('General link')}<input readOnly value={created.url || ''} onFocus={e => e.target.select()} /></label>
          <button type="button" className="btn primary full" onClick={() => void copy(created)}>
            {copied === created.id ? <Check size={16} /> : <Copy size={16} />}
            {copied === created.id ? t('Link copied') : t('Copy link')}
          </button>
          <p className="notice">{t('Send this link to the group. Each person gets their own attempts.')}</p>
        </> : <>
          <label>{t('Select exam')}
            <select aria-label={t("Select exam")} required value={exam} onChange={e => {setExam(e.target.value); prefill(exams.find(row => String(row.id) === e.target.value));}}>
              <option value="">{t('Please select')}</option>
              {exams.filter(e => e.can_manage).map(e => <option key={e.id} value={e.id}>{e.title}</option>)}
            </select>
          </label>
          <label>{t('Materials')}<select aria-label={t('Materials')} value={materials} onChange={e=>setMaterials(e.target.value as NonNullable<GeneralInvitation['materials']>)}>{quizLinkOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>
          <label className="checkbox-label"><input type="checkbox" checked={useExamRules} onChange={e => {setUseExamRules(e.target.checked); prefill(selectedExam);}}/>{t("Use the exam's rules")}</label>
          {!useExamRules && <div className="general-link-rules">
            <ExamWindowFields start={start} end={end} setStart={setStart} setEnd={setEnd} originalStart={selectedExam?.starts_at} originalEnd={selectedExam?.ends_at} errors={fieldErrors}/>
            <div className="form-grid"><AttemptRuleFields limit={limit} setLimit={setLimit} retryInterval={retryInterval} setRetryInterval={setRetryInterval} renew={renew} setRenew={setRenew} renewUnit={renewUnit} setRenewUnit={setRenewUnit} renewValue={renewValue} setRenewValue={setRenewValue}/></div>
          </div>}
          <p className="notice">{t('Each person enters their own email and gets a code before the exam.')}</p>
          <div className="modal-footer"><button className="btn primary" disabled={busy}>
            {busy ? t('Creating…') : t('Create general link')}
          </button></div>
        </>}
        <ErrorBox message={error} />
      </form>
    </Modal>}
    {revoking && <Modal title={t('Disable general link?')} closeDisabled={busy} onClose={() => setRevoking(null)}>
      <div className="modal-form">
        <p>{revoking.exam_title}</p>
        <p>{t('This link stops working immediately for everyone who entered through it, including active attempts. Saved answers and attempt usage are retained.')}</p>
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={() => setRevoking(null)}>{t('Keep invitation')}</button>
          <button type="button" className="btn primary" disabled={busy||loading} onClick={() => void revoke()}>{t('Disable')}</button>
        </div>
      </div>
    </Modal>}
  </>;
}
