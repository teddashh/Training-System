import TimeDisplay from "./TimeDisplay";
import {useEffect, useState} from 'react';
import {Check} from 'lucide-react';
import {api, downloadFile} from './api';
import {t, useLocale} from './i18n';
import {ErrorBox} from './ui';
import type {SessionOverview} from './simpleTraining';
import type {Course, CourseSession, Enrollment} from './types';

export type SessionFile='sign-in'|'sign-in-pdf'|'attendance';
/** Sheets are rendered in the reader's language and time zone; the PDF is the printable sign-in sheet. */
export async function downloadSessionFile(courseId:number,sessionId:number,kind:SessionFile){
  const params=new URLSearchParams({kind,timezone:Intl.DateTimeFormat().resolvedOptions().timeZone});
  await downloadFile(`courses/${courseId}/sessions/${sessionId}/export/?${params}`,
    kind==='sign-in-pdf'?`session-${sessionId}-sign-in.pdf`:`session-${sessionId}-${kind}.xlsx`);
}
type Row=Pick<Enrollment,'id'|'attendance'|'effective_attendance'>&{person:string;department?:string;employee_id?:string|null};
type Attendance={results:Row[];counts:{present:number;absent:number;no_record:number};can_mark:boolean};
type Mark = keyof Attendance['counts'];
const marks = ['present', 'absent', 'no_record'] as const;
const markNames = {present: 'Present', absent: 'Absent', no_record: 'No record'};

export function AttendanceComparison({sessions, onOpen}: {sessions: SessionOverview[]; onOpen: (session: SessionOverview) => void}) {
  const started = sessions.filter(session => !session.cancelled && Date.parse(session.starts_at) <= Date.now());
  if (!started.length) return null;
  return <details className="attendance-comparison">
    <summary>{t('Attendance by session')}</summary>
    {started.map(session => {
      const {registered, present, absent} = session.counts;
      const counts = {present, absent, no_record: registered - present - absent};
      return <button key={session.id} type="button" onClick={() => onOpen(session)}>
        <strong>{session.title}</strong>
        <span className="attendance-track" aria-hidden="true">{marks.map(mark =>
          <span key={mark} data-mark={mark} style={{flexGrow: counts[mark]}} />
        )}</span>
        <span>{marks.map(mark => t(markNames[mark]) + ' ' + counts[mark]).join(' · ')}</span>
      </button>;
    })}
  </details>;
}

/** One line per person; a mark is saved at once and pressing it again clears it. */
export default function SessionAttendance({course,session,onSaved,refreshKey,heading=true,delegated=false}:{course:Pick<Course,'id'>;delegated?:boolean;session:CourseSession;onSaved:()=>void;refreshKey:number;
  /** False inside a dialog that already names the session (the sign-in sheet is on its card there). */
  heading?:boolean}) {
  useLocale();
  const [data,setData]=useState<Attendance|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[search,setSearch]=useState(''),[page,setPage]=useState(1),[retry,setRetry]=useState(0);
  const [filter, setFilter] = useState<Mark>();
  const base=`courses/${course.id}/sessions/${session.id}/`;
  useEffect(()=>{let active=true;setData(null);setPage(1);setError('');void api<Attendance>(base+'attendance/').then(result=>{if(active)setData(result);}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[base,refreshKey,retry]);
  async function mark(attendance:string,enrollment?:number){setBusy(true);setError('');try{setData(await api<Attendance>(base+'attendance/','POST',{attendance,enrollment,all_present:!enrollment}));onSaved();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function download(kind:SessionFile){setBusy(true);setError('');try{await downloadSessionFile(course.id,session.id,kind);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  const query = search.trim().toLocaleLowerCase();
  const rows = (data?.results || []).filter(row =>
    (!filter || (row.effective_attendance || 'no_record') === filter) &&
    (!query || [row.person, row.department, row.employee_id].join(' ').toLocaleLowerCase().includes(query)));
  const current = Math.min(page, Math.max(1, Math.ceil(rows.length / 20)));
  return <section className="form-section attendance">{heading&&<h3>{t('Attendance')} · {session.title}</h3>}
    <p className="muted"><TimeDisplay start={session.starts_at} end={session.ends_at} venueZone={session.time_zone}/>{session.location?` · ${session.location}`:''}</p>
    <ErrorBox message={error}/>{data?<>
      <div className="attendance-chart" role="group" aria-label={t('Attendance chart')} aria-live="polite">
        {marks.map(mark => {
          const count = data.counts[mark];
          const percent = data.results.length ? 100 * count / data.results.length : 0;
          return <button key={mark} type="button" aria-pressed={filter === mark}
            onClick={() => { setFilter(filter === mark ? undefined : mark); setPage(1); }}>
            <span>{t(markNames[mark])}</span>
            <span className="attendance-track" aria-hidden="true"><span data-mark={mark} style={{width: percent + '%'}} /></span>
            <span>{count} · {Math.round(percent)}%</span>
          </button>;
        })}
      </div>
      <div className="attendance-bar">
        <p role="status">{t('{shown} of {total} participants', {shown: rows.length, total: data.results.length})}</p>
        {!delegated && <button type="button" className="btn" disabled={busy || !data.can_mark || !data.results.length || !!filter || !!query}
          onClick={() => void mark('present')}>{t('Mark all present')}</button>}
      </div>
      {!data.can_mark && <p className="field-hint">{t(session.cancelled ? 'Session cancelled' : 'Attendance opens when the session starts.')}</p>}
      {data.results.length>10&&<label className="attendance-search">{t('Search participants')}<input value={search} onChange={e=>{setSearch(e.target.value);setPage(1);}}/></label>}
      <ul className="attendance-list">{rows.slice((current-1)*20,current*20).map(row=><li key={row.id}>
        <div><strong>{row.person}</strong><span className="muted">{[row.employee_id,row.department].filter(Boolean).join(' · ')}</span></div>
        <div className="attendance-marks" role="group" aria-label={row.person}>{(['present','absent'] as const).map(value=>{
          const on=row.effective_attendance===value;
          return <button key={value} type="button" className="btn" disabled={busy||!data.can_mark} aria-pressed={on} onClick={()=>void mark(row.attendance===value?'':value,row.id)}>{on&&<Check size={14} aria-hidden="true"/>}{t(value==='present'?'Present':'Absent')}</button>;
        })}</div>
      </li>)}</ul>
      {!rows.length&&<p className="muted">{t('No matching enrollments')}</p>}
      {rows.length>20&&<div className="enrollment-pagination"><button type="button" className="btn" disabled={current===1} onClick={()=>setPage(current-1)}>{t('Previous')}</button><span>{current} / {Math.ceil(rows.length/20)}</span><button type="button" className="btn" disabled={current*20>=rows.length} onClick={()=>setPage(current+1)}>{t('Next')}</button></div>}
      {!delegated && <div className="heading-actions attendance-files">
        {heading&&<button type="button" className="text-btn" disabled={busy} onClick={()=>void download('sign-in')}>{t('Sign-in sheet (.xlsx)')}</button>}
        <button type="button" className="text-btn" disabled={busy||Date.now()<Date.parse(session.starts_at)} onClick={()=>void download('attendance')}>{t('Attendance results (.xlsx)')}</button>
      </div>}
    </>:error?<button type="button" className="btn" onClick={()=>setRetry(n=>n+1)}>{t('Try again')}</button>:<p role="status">{t('Loading…')}</p>}
  </section>;
}
