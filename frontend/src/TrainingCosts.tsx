import { useEffect, useRef, useState } from 'react';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer } from 'recharts';
import { api, downloadFile } from './api';
import { t, useLocale } from './i18n';
import { Modal, ErrorBox, Spinner } from './ui';
import type { Course } from './types';

type Entry = {id: number; date: string; title: string; description: string; kind: 'expense' | 'income'; cents: number};
type Monthly = {month: number; expense: number; income: number};
type Report = {months: Monthly[]; total: number; items: Entry[]};

export default function TrainingCosts({courses, close}: {courses: Course[]; close: () => void}) {
  const locale = useLocale();
  const [year, setYear] = useState(String(new Date().getFullYear()));
  const [currency, setCurrency] = useState(locale === 'zh-TW' ? 'TWD' : 'USD');
  const [page, setPage] = useState(1);
  const [version, setVersion] = useState(0);
  const [report, setReport] = useState<Report>();
  const [confirm, setConfirm] = useState<number>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const key = useRef('');
  const query = 'year=' + year + '&currency=' + currency;
  const valid = /^\d{4}$/.test(year) && +year >= 1900 && +year <= 9998;
  useEffect(() => {
    setReport(undefined);
    setConfirm(undefined);
    setLoading(valid);
    setError('');
    if (!valid) return;
    const controller = new AbortController();
    api<Report>(`dashboard/costs/?${query}&page=${page}`, 'GET', undefined, 20000, undefined, controller.signal)
      .then(next => { if (!controller.signal.aborted) setReport(next); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [query, page, version, valid]);
  const money = new Intl.NumberFormat(locale, {style: 'currency', currency, minimumFractionDigits: 2});
  const monthName = new Intl.DateTimeFormat(locale, {month: 'short'});
  const chart = Array.from({length:12}, (_, i) => {
    const row = report?.months.find(item => item.month === i + 1);
    return {month: monthName.format(new Date(2000, i, 1)), income: row?.income || 0, expense: row?.expense || 0};
  });
  const sum = (kind: 'income' | 'expense') => money.format(chart.reduce((v, m) => v + m[kind], 0) / 100);

  async function change(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try { await action(); }
    catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }

  return <Modal title={t('Training costs')} onClose={close} closeDisabled={busy} wide>
    <div className="modal-form">
      <div className="form-grid">
        <label>{t('Year')}<input type="number" min="1900" max="9998" value={year} disabled={busy}
          onChange={e => { setYear(e.target.value); setPage(1); key.current = ''; }} /></label>
        <label>{t('Currency')}<select value={currency} disabled={busy}
          onChange={e => { setCurrency(e.target.value); setPage(1); key.current = ''; }}>
          <option>USD</option><option>TWD</option>
        </select></label>
      </div>
      {!valid && <p role="alert">{t('Invalid date range.')}</p>}
      <ErrorBox message={error}/>
      {loading && <Spinner/>}
      {!loading && valid && !report && <button className="btn" onClick={() => setVersion(v => v + 1)}>{t('Retry')}</button>}
      {report && valid && <>
        <div className="heading-actions">
          <strong>{t('Income')} · {sum('income')}</strong>
          <strong>{t('Expense')} · {sum('expense')}</strong>
          <button disabled={busy || !report.total} className="btn"
            onClick={() => void change(() => downloadFile(`dashboard/costs/?${query}&export=csv`, 'training-costs.csv'))}>
            {t('Download CSV')}
          </button>
        </div>
        {report.total > 0 && <div className="chart-area">
          <ResponsiveContainer width="100%" height={190}>
            <BarChart data={chart}>
              <XAxis dataKey="month" minTickGap={8}/>
              <YAxis tickFormatter={v => String(v / 100)} width={55}/>
              <Tooltip formatter={value => money.format(Number(value) / 100)}/>
              <Bar name={t('Income')} dataKey="income" fill="var(--brand-green-accent)" />
              <Bar name={t('Expense')} dataKey="expense" fill="var(--brand-pink)" />
            </BarChart>
          </ResponsiveContainer>
        </div>}
        <form className="modal-form" onChange={() => {key.current = '';}} onSubmit={event => {
          event.preventDefault();
          const form = event.currentTarget;
          const fields = Object.fromEntries(new FormData(form));
          void change(async () => {
            key.current ||= crypto.randomUUID();
            await api('dashboard/costs/', 'POST', {...fields, currency, key:key.current}, 20000);
            key.current = '';
            form.reset();
            setPage(1);
            setVersion(v => v + 1);
          });
        }}>
          <fieldset disabled={busy} className="form-grid" style={{minWidth:0}}>
            <legend>{t('Record training costs')}</legend>
            <label>{t('Course')}<select name="course" required defaultValue="">
              <option value="" disabled>{t('Select a course')}</option>
              {courses.map(c => <option key={c.id} value={c.id}>{c.title}</option>)}
            </select></label>
            <label>{t('Date')}<input name="date" type="date" required min={year+'-01-01'} max={year+'-12-31'}/></label>
            <label>{t('Type')}<select name="kind">
              <option value="expense">{t('Expense')}</option><option value="income">{t('Income')}</option>
            </select></label>
            <label>{t('Amount')} ({currency})<input name="amount" inputMode="decimal" required
              pattern="(0|[1-9][0-9]{0,8})([.][0-9]{1,2})?" placeholder="0.00"/></label>
            <label>{t('Description')}<input name="description" required maxLength={180}/></label>
            <button className="btn primary" type="submit" disabled={!courses.length}>{t('Record entry')}</button>
          </fieldset>
        </form>
        {report.total === 0 && <p className="muted">{t('No entries for this year and currency.')}</p>}
        {report.items.map(item => <article key={item.id} className="form-section">
          <strong>{item.title} · {item.date}</strong>
          <p>{item.description} · {item.kind === 'income' ? t('Income') : t('Expense')} · {money.format(item.cents / 100)}</p>
          {confirm === item.id ? <div className="heading-actions">
            <button className="btn" disabled={busy} onClick={() => setConfirm(undefined)}>{t('Cancel')}</button>
            <button className="btn danger" disabled={busy} onClick={() => void change(async () => {
              await api(`dashboard/costs/${item.id}/`, 'DELETE', undefined, 20000);
              if (report.items.length === 1 && page > 1) setPage(page - 1);
              setVersion(v => v + 1);
            })}>{t('Confirm void')}</button>
          </div> : <button className="btn" disabled={busy} onClick={() => setConfirm(item.id)}>{t('Void entry')}</button>}
        </article>)}
        {(report.total > 25 || page > 1) && <div className="heading-actions">
          <button className="btn" disabled={busy || page === 1} onClick={() => setPage(page - 1)}>{t('Previous')}</button>
          <span>{page} / {Math.max(page, Math.ceil(report.total / 25))}</span>
          <button className="btn" disabled={busy || page * 25 >= report.total} onClick={() => setPage(page + 1)}>{t('Next')}</button>
        </div>}
      </>}
    </div>
  </Modal>;
}
