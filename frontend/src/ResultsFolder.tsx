import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { formatDateTime } from './datetime';
import { t, useLocale } from './i18n';
import type { Exam } from './types';
import { ErrorBox, Modal } from './ui';

export type FolderRule = {
  id: number;
  exam: Pick<Exam, 'id' | 'title' | 'record_id'>;
  folder: string;
  file_name: string;
  rows: number;
  written_at: string | null;
  error: string;
  retry_at: string | null;
};
export type FolderSettings = {
  account: string;
  password_set: boolean;
  refused: boolean;
  rules: FolderRule[];
};

export default function ResultsFolder({ exams }: { exams: Exam[] }) {
  const locale = useLocale();
  const [data, setData] = useState<FolderSettings | null>(null);
  const [dialog, setDialog] = useState<'account' | 'exam' | null>(null);
  const [watch, setWatch] = useState<{ until: number; forced: boolean } | null>(null);
  const [acting, setActing] = useState(false), [checking, setChecking] = useState(false);
  const [error, setError] = useState(''), [notice, setNotice] = useState('');
  const initial = useRef<Promise<FolderSettings> | null>(null);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    let active = true;
    // Reuse the initial read during StrictMode's effect replay.
    initial.current ??= api<FolderSettings>('results-folder/');
    void initial.current.then(value => {
      if (!active) return;
      setData(value);
      if (value.rules.some(rule => !rule.written_at && !rule.error)) {
        setWatch({ until: Date.now() + 120_000, forced: false });
      }
    }).catch(() => { if (active) setData(null); });
    return () => { active = false; mounted.current = false; };
  }, []);

  const visible = data !== null;
  const pending = !!data?.rules.some(rule => !rule.written_at && !rule.error);
  useEffect(() => {
    if (!visible || !watch || (!pending && !watch.forced)) return;
    let active = true;
    let inFlight = false;
    let timer: ReturnType<typeof setTimeout>;
    function schedule() {
      const remaining = watch!.until - Date.now();
      if (!active || document.hidden || remaining <= 0) return;
      timer = setTimeout(load, Math.min(10_000, remaining));
    }
    async function load() {
      schedule();
      if (!active || document.hidden || inFlight) return;
      inFlight = true;
      try {
        const value = await api<FolderSettings>('results-folder/');
        if (active) setData(value);
      } catch {
        // An unavailable or refused GET removes every trace of this section.
        if (active) setData(null);
      } finally { inFlight = false; }
    }
    function visibility() {
      clearTimeout(timer);
      if (!document.hidden && Date.now() < watch!.until) void load();
    }
    document.addEventListener('visibilitychange', visibility);
    schedule();
    return () => {
      active = false;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', visibility);
    };
  }, [visible, pending, watch]);

  function changed() {
    setWatch({ until: Date.now() + 120_000, forced: true });
    setError(''); setNotice('');
  }
  async function testFolder(folder: string) {
    setChecking(true); setError(''); setNotice('');
    try {
      await api('results-folder/test/', 'POST', { folder });
      if (!mounted.current) return;
      setData(previous => previous && { ...previous, refused: false });
      setNotice(t('Sign-in and folder confirmed.'));
    } catch (reason) {
      if (!mounted.current) return;
      const message = (reason as Error).message;
      if (message === t('The account or password was not accepted.')) {
        setData(previous => previous && { ...previous, refused: true });
      } else setError(message);
    } finally { if (mounted.current) setChecking(false); }
  }
  async function act(rule: FolderRule, remove: boolean) {
    setActing(true); setError('');
    try {
      await api(`results-folder/rules/${rule.id}/${remove ? '' : 'write/'}`, remove ? 'DELETE' : 'POST');
      if (!mounted.current) return;
      if (remove) setData(previous => previous && { ...previous, rules: previous.rules.filter(row => row.id !== rule.id) });
      changed();
    } catch (reason) { if (mounted.current) setError((reason as Error).message); }
    finally { if (mounted.current) setActing(false); }
  }

  if (!data) return null;
  const available = exams.filter(exam => !data.rules.some(rule => rule.exam.id === exam.id));
  const busy = acting || checking;
  return <section className="panel settings-section results-folder" aria-label={t('Results folder')}>
    <div className="management-section-heading">
      <h2>{t('Results folder')}</h2>
      <button className="btn small" disabled={busy} onClick={() => setDialog('account')}>{t('Change')}</button>
    </div>
    <div className="settings-body">
      <p className="muted">{t('Passed results are written to a network folder for AS/400 import whenever they change.')}</p>
      <div className="settings-state">
        {!data.account ? <span>{t('Not configured')}</span> : <>
          <span>{data.account}</span>
          {data.refused ? <ErrorBox message={t('The account or password was not accepted.')} /> :
            <span>{t(data.password_set ? 'Password saved' : 'Password required')}</span>}
        </>}
      </div>
      {data.rules.map(rule => <div className="results-folder-rule" key={rule.id}>
        <strong>{rule.exam.title}</strong>
        <span>{rule.folder}</span>
        {rule.error ? <ErrorBox message={rule.error} /> : rule.written_at ? <>
          <span>{t('Last export {time} · {count} passed', { time: formatDateTime(rule.written_at, locale), count: rule.rows })}</span>
          <span className="muted">{rule.file_name}</span>
        </> : <span className="muted">{t('No export yet.')}</span>}
        <div className="settings-state">
          <button className="text-btn" disabled={busy} onClick={() => void act(rule, false)}>{t('Export again')}</button>
          <button className="text-btn" disabled={busy} onClick={() => void act(rule, true)}>{t('Remove')}</button>
        </div>
      </div>)}
      {available.length > 0 && <div className="settings-state">
        <button className="text-btn" disabled={!data.account || busy} aria-describedby={!data.account ? 'results-folder-account-required' : undefined}
          onClick={() => setDialog('exam')}>{t('Add exam')}</button>
        {!data.account && <span className="muted" id="results-folder-account-required">{t('Save an account first.')}</span>}
      </div>}
      {checking && <p role="status">{t('Checking the folder…')}</p>}
      {notice && <p role="status">{notice}</p>}
      <ErrorBox message={error} />
    </div>
    {dialog === 'account' && <AccountDialog data={data} onClose={() => setDialog(null)} onSaved={value => {
      setData(value); setDialog(null); changed();
      if (value.rules.length) void testFolder(value.rules[0].folder);
    }} />}
    {dialog === 'exam' && <ExamDialog exams={available} onClose={() => setDialog(null)} onAdded={rule => {
      setData(previous => previous && { ...previous, rules: [...previous.rules, rule] });
      setDialog(null); changed(); void testFolder(rule.folder);
    }} />}
  </section>;
}

function AccountDialog({ data, onClose, onSaved }: {
  data: FolderSettings; onClose: () => void; onSaved: (value: FolderSettings) => void;
}) {
  const [account, setAccount] = useState(data.account);
  const password = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function save(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      const saving = api<FolderSettings>('results-folder/', 'PUT', { account, password: password.current!.value });
      // The request has serialized the secret. Keep it out of React state and clear the field on every attempt.
      password.current!.value = '';
      onSaved(await saving);
    } catch (reason) { setError((reason as Error).message); }
    finally { if (password.current) password.current.value = ''; setBusy(false); }
  }
  return <Modal title={t('Results folder')} className="management-dialog" closeDisabled={busy} onClose={onClose}>
    <form className="modal-form settings-form" onSubmit={save}>
      <label>{t('Account')}<input required maxLength={200} placeholder={'DOMAIN\\user'} autoComplete="off"
        value={account} onChange={event => setAccount(event.target.value)} /></label>
      <label>{t('Password')}<input ref={password} type="password" autoComplete="new-password" maxLength={256}
        required={!data.password_set} placeholder={data.password_set ? t('Saved') : undefined} /></label>
      <div className="modal-footer">
        <button type="button" className="btn" disabled={busy} onClick={onClose}>{t('Cancel')}</button>
        <button className="btn primary" disabled={busy}>{t(busy ? 'Saving…' : 'Save')}</button>
      </div>
      <ErrorBox message={error} />
    </form>
  </Modal>;
}

function ExamDialog({ exams, onClose, onAdded }: {
  exams: Exam[]; onClose: () => void; onAdded: (rule: FolderRule) => void;
}) {
  const [exam, setExam] = useState(String(exams[0]?.id ?? ''));
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function add(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try { onAdded(await api<FolderRule>('results-folder/rules/', 'POST', { exam: Number(exam), folder })); }
    catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title={t('Add exam')} className="management-dialog" closeDisabled={busy} onClose={onClose}>
    <form className="modal-form settings-form" onSubmit={add}>
      <label>{t('Exam')}<select required value={exam} onChange={event => setExam(event.target.value)}>
        {exams.map(row => <option key={row.id} value={row.id}>{row.title} · {row.record_id}</option>)}
      </select></label>
      <label>{t('Folder')}<input required maxLength={400} placeholder={'\\\\server\\share\\folder'}
        value={folder} onChange={event => setFolder(event.target.value)} /></label>
      <div className="modal-footer">
        <button type="button" className="btn" disabled={busy} onClick={onClose}>{t('Cancel')}</button>
        <button className="btn primary" disabled={busy}>{t('Add')}</button>
      </div>
      <ErrorBox message={error} />
    </form>
  </Modal>;
}
