import { browserTimeZone } from './datetime';
import TrainingLinks from './TrainingLinks';
import ActionMenu from './ActionMenu';
import { appPath } from "./paths";
import AddToCalendar from "./AddToCalendar";
import TimeDisplay from "./TimeDisplay";
import VenueTimeZone from "./VenueTimeZone";
import { zoneName, validTimeZone, localDateTimeToIso, toLocalDateTime } from "./datetime";
import CourseIntro, {SessionCard, SessionsHeading} from "./CourseIntro";
export {sessionLabel} from "./CourseIntro";
import AssessmentBlock from "./AssessmentBlock";
import {useState} from 'react';
import CourseMaterials from './CourseMaterials';
import {api} from './api';
import {countLabel,t,useLocale} from './i18n';
import {ErrorBox,Modal} from './ui';
import type {Course,CourseSession} from './types';

const iso=localDateTimeToIso;


export function SessionEditor({course,session,onClose,onSaved}:{course:Course;session:CourseSession|null;onClose:()=>void;onSaved:()=>void}){
  const locale=useLocale();
  const [title,setTitle]=useState(session?.title||''),[start,setStart]=useState(session?.starts_at ? toLocalDateTime(session.starts_at) : ''),[end,setEnd]=useState(session?.ends_at ? toLocalDateTime(session.ends_at) : '');
  const [venueZone,setVenueZone]=useState(session?.time_zone||'');
  const [location,setLocation]=useState(session?.location||''),[meeting,setMeeting]=useState(session?.meeting_url||'');
  const [opens,setOpens]=useState(session?.registration_opens_at ? toLocalDateTime(session.registration_opens_at) : ''),[closes,setCloses]=useState(session?.registration_closes_at ? toLocalDateTime(session.registration_closes_at) : '');
  const [capacity,setCapacity]=useState(session?.capacity||100),[cancelled,setCancelled]=useState(session?.cancelled||false),[busy,setBusy]=useState(false),[error,setError]=useState('');
  async function save(e:React.FormEvent){e.preventDefault();e.stopPropagation();setBusy(true);setError('');try{
    await api(`courses/${course.id}/sessions/${session?`${session.id}/`:''}`,session?'PATCH':'POST',{title,time_zone:course.venue==='onsite'?venueZone:'',location:course.venue==='onsite'?location:'',meeting_url:meeting,starts_at:iso(start,session?.starts_at),ends_at:iso(end,session?.ends_at),registration_opens_at:iso(opens,session?.registration_opens_at),registration_closes_at:iso(closes,session?.registration_closes_at),capacity,cancelled,revision:session?.revision||0});
    onSaved();onClose();
  }catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  return <Modal title={t(session?'Edit session':'Add session')} onClose={onClose} closeDisabled={busy} wide><form className="modal-form" onSubmit={save}>
    <p className="muted">{t('Enter dates and times in your computer time zone: {zone}.',{zone:zoneName(locale)})}</p>
    <fieldset className="course-editor-fields" disabled={busy}><div className="form-grid">
      <label className="span-2">{t('Session name')}<input required maxLength={100} value={title} onChange={e=>setTitle(e.target.value)}/></label>
      {course.venue==='onsite'&&<label className="span-2">{t('Location')}<input required maxLength={200} value={location} onChange={e=>setLocation(e.target.value)}/></label>}
      {course.venue==='onsite'&&<VenueTimeZone value={venueZone} onChange={setVenueZone}/>}
      {course.venue!=='onsite'&&<label className="span-2">{t('Meeting link')}<input type="url" pattern="https://.*" maxLength={2000} placeholder="https://" value={meeting} onChange={e=>setMeeting(e.target.value)}/></label>}

      <label>{t('Session starts')}<input type="datetime-local" required value={start} onChange={e=>setStart(e.target.value)}/></label>
      <label>{t('Session ends')}<input type="datetime-local" required value={end} onChange={e=>setEnd(e.target.value)}/></label>
      {start && end && <div className="span-2"><TimeDisplay start={iso(start,session?.starts_at)!} end={iso(end,session?.ends_at)!} venueZone={validTimeZone(venueZone)}/></div>}
      <label>{t('Seat limit')}<input type="number" min={1} max={10000} required value={capacity} onChange={e=>setCapacity(Number(e.target.value))}/></label>
    </div><details className="course-options"><summary>{t('More options')}</summary><div className="form-grid">
      <label>{t('Registration opens')}<input type="datetime-local" value={opens} onChange={e=>setOpens(e.target.value)}/></label>
      {opens && <div className="span-2"><TimeDisplay start={iso(opens,session?.registration_opens_at)!}/></div>}
      <label>{t('Registration closes')}<input type="datetime-local" value={closes} onChange={e=>setCloses(e.target.value)}/></label>
      {closes && <div className="span-2"><TimeDisplay start={iso(closes,session?.registration_closes_at)!}/></div>}
      {course.venue==='onsite'&&<label className="span-2">{t('Meeting link')}<input type="url" pattern="https://.*" maxLength={2000} placeholder="https://" value={meeting} onChange={e=>setMeeting(e.target.value)}/></label>}
    </div>{session&&<label className="checkbox-label"><input type="checkbox" checked={cancelled} onChange={e=>setCancelled(e.target.checked)}/>{t('Cancel this session')}</label>}</details>
    <ErrorBox message={error}/><div className="modal-footer"><button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button><button className="btn primary" disabled={busy}>{t(busy?'Saving…':'Save session')}</button></div></fieldset>
  </form></Modal>;
}

export function SessionEnrollment({course:initial,initialSessionId,onClose,onSaved,onReady,message}:{initialSessionId?:number;message?:string;course:Course;onClose:()=>void;onSaved:()=>void;onReady:(course:Course)=>void}){
  useLocale();const [course,setCourse]=useState(initial),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [choice,setChoice]=useState<number|null>(initial.sessions.find(s=>(initialSessionId===undefined||s.id===initialSessionId)&&s.state==='open'&&s.remaining>0)?.id??null);
  const row=course.enrollment, reserved=row&&['approved','pending'].includes(row.status)&&row.session;
  async function refresh(){const next=await api<Course>(`courses/${course.id}/`);setCourse(next);setChoice(current=>next.sessions.some(s=>s.id===current&&s.state==='open'&&s.remaining>0)?current:next.sessions.find(s=>s.state==='open'&&s.remaining>0)?.id??null);onSaved();return next;}
  async function change(session?:number){setBusy(true);setError('');try{await api(`courses/${course.id}/${session?'enroll':'cancel-registration'}/`,'POST',{session,revision:row?.revision||0,...(session?{time_zone:browserTimeZone()}:{})});await refresh();}catch(e){setError((e as Error).message);await refresh().catch(()=>{});}finally{setBusy(false);}}
  return <Modal title={t(reserved?'Sessions':'Choose a session')} onClose={onClose} closeDisabled={busy} wide><div className="modal-form"><CourseIntro course={course} dialog/>
    {message&&!reserved&&<p className="notice" role="status">{message}</p>}
    {row?.status==='removed'&&<p className="notice">{t('Enrollment was removed. Contact the course organizer.')}</p>}
    {reserved&&<p role="status" className="notice">{t(row.status==='pending'?'Waiting for approval':"You're registered")}</p>}
    <fieldset className="registration-choices" disabled={busy}>
    <SessionsHeading legend={t('Sessions')}/>
    <div className="session-list">{course.sessions.map(s=>{
      const selected=!!reserved&&row.session?.id===s.id;
      const bookable=!course.enrollment_block&&s.state==='open'&&s.remaining>0&&row?.status!=='removed';
      return <SessionCard key={s.id} session={s} selected={selected} meetingUrl={s.meeting_url}
        seats={s.remaining>0&&s.remaining<=5?countLabel(s.remaining, '{count} seat left', '{count} seats left'):undefined}
        selection={!reserved?<input type="radio" name="session" value={s.id} checked={choice===s.id} disabled={!bookable} onChange={()=>setChoice(s.id)}/>:undefined}>
        {selected?<><AddToCalendar course={course}/>{course.venue!=='onsite' && row.status==='approved' && !s.cancelled && course.published && (!course.release_at || Date.parse(course.release_at)<=Date.now()) && Date.parse(s.starts_at)<=Date.now() && Date.now()<Date.parse(s.ends_at)&&<button type="button" className="btn primary" disabled={busy} onClick={()=>onReady(course)}>{t('Start learning')}</button>}{Date.parse(s.starts_at)>Date.now()&&<button type="button" className="text-btn" disabled={busy} onClick={()=>void change()}>{t('Cancel registration')}</button>}</>:reserved&&bookable?<button type="button" className="btn" onClick={()=>void change(s.id)}>{t('Switch to this session')}</button>:null}
      </SessionCard>;
    })}</div>{!course.sessions.length&&<p>{t('No sessions available.')}</p>}
    </fieldset>
    <ErrorBox message={error}/>
    {!reserved&&<div className="registration-action-bar"><button type="button" className="btn primary" disabled={busy||!!course.enrollment_block||!choice||row?.status==='removed'} onClick={()=>choice&&void change(choice)}>{t(busy?'Processing…':course.requires_approval?'Request a seat':'Register')}</button></div>}
    {reserved&&<a className="text-btn" href={appPath('/my-training')}>{t('Go to My Training')}</a>}
    {(course.can_manage||row?.status==='approved')&&<CourseMaterials course={course}/>}
    <AssessmentBlock course={course} onChanged={refresh}/>
    <div className="modal-footer"><button type="button" className="text-btn" disabled={busy} onClick={()=>{setBusy(true);void refresh().catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>{t('Refresh status')}</button><button type="button" className="btn" onClick={onClose}>{t('Close')}</button></div>
  </div></Modal>;
}

/** `registrationUrl` is left out where the page has not read it: the button then shows the link, creating one only if none exists. */
export function RegistrationShare({ registrationUrl, course, onChanged }: { registrationUrl?: string | null; course: Course; onChanged?: () => void }) {
  useLocale();
  const [copied, setCopied] = useState(false), [fallback, setFallback] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [rotating, setRotating] = useState(false);
  const [newLink, setNewLink] = useState<string | null>(null);
  const rawLink = newLink || registrationUrl;
  const link = rawLink && new URL(rawLink, window.location.origin).href;
  async function copy() {
    if (!link) return;
    setCopied(false);
    try { await navigator.clipboard.writeText(link); setCopied(true); setFallback(false); }
    catch { setFallback(true); }
  }
  async function create(rotate = false) {
    setBusy(true); setError('');
    try { const result = await api<{ url: string }>(`courses/${course.id}/registration-link/`, 'POST', { rotate }); setNewLink(result.url); setCopied(false); setFallback(false); setRotating(false); onChanged?.(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  return <section className="training-section" aria-label={t('Registration link')}>
    <div className="heading-actions training-share">
      {link ? <button type="button" className="btn primary" disabled={busy} onClick={() => void copy()}>{t(copied ? 'Copied' : 'Copy link')}</button>
        : <button type="button" className="btn primary" disabled={busy} onClick={() => void create()}>{t(registrationUrl === undefined ? 'Show registration link' : 'Create registration link')}</button>}
      {link && <><a className="btn" href={link} target="_blank" rel="noopener noreferrer">{t('Open page')}</a>
        <ActionMenu title={t('Registration link')}>
          <button type="button" disabled={busy} onClick={() => { setError(''); setRotating(true); }}>{t('Create new link')}</button>
        </ActionMenu></>}
      {link && <p className="muted" title={link}>{link}</p>}
      <div className="training-share-guest"><TrainingLinks courseId={course.id} hasQuiz={!!course.assessments?.length}/></div>
    </div>
    {course.hidden && link && <label>{t('Registration code')}<input readOnly value={new URL(link).hash.slice(1)} onFocus={e => e.target.select()}/></label>}
    {fallback && link && <div className="registration-share"><label>{t('Registration link')}<input readOnly value={link} onFocus={e => e.target.select()} /></label></div>}
    {!rotating && <ErrorBox message={error} />}
    {rotating && <Modal title={t('Create new link')} closeDisabled={busy} onClose={() => setRotating(false)}>
      <div className="modal-form">
        <p>{t('The old registration link will stop working immediately.')}</p>
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={() => setRotating(false)}>{t('Cancel')}</button>
          <button type="button" className="btn primary" disabled={busy} onClick={() => void create(true)}>{t('Create new link')}</button>
        </div>
      </div>
    </Modal>}
  </section>;
}
