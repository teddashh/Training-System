import { qualificationLabels } from './courseProgress';
import {useEffect, useState} from 'react';
import {api} from './api';
import CalendarControls from './CalendarControls';
import {calendarPeriod, type CalendarView} from './trainingCalendar';
import {calendarDay, formatDate, formatDateTime} from './datetime';
import {countLabel, t, useLocale} from './i18n';
import type {Level, Person, Profile, Records, Structure} from './learningTypes';
import {PeoplePagination} from './PeopleDirectory';
import TimeDisplay from './TimeDisplay';
import {LevelSelect,RosterChooser} from './TrainingCohorts';
import type {User} from './types';
import {ErrorBox, Modal, Spinner} from './ui';
import {useDirectoryPage} from './useDirectoryPage';

function ProfilePanel({profile,levels,editable,admin,busy,save}:{
  profile:Profile; levels:Level[]; editable:boolean; admin:boolean; busy:boolean; save:(changes:Record<string,unknown>)=>void;
}) {
  const [level,setLevel] = useState(String(profile.level?.id || ''));
  const [supervisor,setSupervisor] = useState<Person[]>(profile.supervisor ? [profile.supervisor] : []);
  const fields = [
    ['goals', t('Learning goals'),1000], ['bio',t('Professional background'),1000],
    ['expertise',t('Areas of expertise'),500], ['office_hours',t('Office hours'),300],
  ] as const;
  function submit(event:React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const changes:Record<string,unknown> = Object.fromEntries(new FormData(event.currentTarget));
    if (admin) {
      if (supervisor[0]?.id !== profile.supervisor?.id) changes.supervisor = supervisor[0]?.id ?? null;
      if (level !== String(profile.level?.id || '')) changes.level = level ? Number(level) : null;
    }
    save({...changes,revision:profile.revision});
  }
  return <form className="learning-stack" onSubmit={submit}>
    {admin ? <>
      <LevelSelect levels={levels} value={level} onChange={setLevel} disabled={busy}/>
      <p>{t('A supervisor can see current members’ learning goals, results and schedules.')}</p>
      <RosterChooser supervisor people={supervisor} onChange={setSupervisor} disabled={busy}/>
    </> : <>
      <div>{t('Training level')} · {profile.level?.name || '—'}</div>
      <div>{t('Supervisor')} · {profile.supervisor?.name || '—'}</div>
    </>}
    {profile.cohorts.length>0 && <section className="learning-list">
      <strong>{t('Training cohorts')}</strong>
      {profile.cohorts.map(row=><div key={row.id} className="cohort-row">
        <span>{row.name} · {row.level.name}</span><span>{t('Supervisor')} · {row.supervisor?.name || '—'}</span>
      </div>)}
    </section>}
    {editable && <p>{t('Learners in your courses can read your background, expertise and office hours. Your learning goals stay private to you, your supervisors and administrators.')}</p>}
    {fields.map(([key,label,maxLength])=>editable ? <label key={key}>{label}
      <textarea name={key} defaultValue={profile[key]} maxLength={maxLength} disabled={busy} rows={2}/>
    </label> : profile[key] && <div key={key}><strong>{label}</strong><p>{profile[key]}</p></div>)}
    {editable && <div className="modal-footer">
      <button type="submit" className="btn primary" disabled={busy}>{t('Save training profile')}</button>
    </div>}
  </form>;
}

function Transcript({data}:{data:Records}) {
  const locale = useLocale();
  return <>
    <section className="learning-list">
      <h3>{t('Courses')}</h3>
      {!data.courses.length && <p>{t('No current enrollments.')}</p>}
      {data.courses.map(row=><article key={row.id} className="learning-line">
        <strong>{row.title}</strong>
        <p>{t('Progress')} · {row.progress===null ? '—' : row.progress+'%'}
          {row.completed_at && ' · '+t('Completed')+' '+formatDate(row.completed_at,locale)}
          {row.qualification && ' · '+t(qualificationLabels[row.qualification])}
          {row.attendance && ' · '+t('Attendance')+' · '+(row.attendance==='present' ? t('Present') : t('Absent'))}
        </p>
        {row.score!==null && <p>{t('Score')} · {row.score}% · {row.grade}</p>}
        {row.instructor && <details><summary>{t('Instructor')} · {row.instructor.name}</summary>
          <p>{row.instructor.bio}</p>
          {row.instructor.expertise && <p>{t('Areas of expertise')} · {row.instructor.expertise}</p>}
          {row.instructor.office_hours && <p>{t('Office hours')} · {row.instructor.office_hours}</p>}
        </details>}
      </article>)}
    </section>
    <section className="learning-list">
      <h3>{t('Exams')}</h3>
      {!data.exams.length && <p>{t('No completed exams.')}</p>}
      {data.exams.map((item,index)=><div key={index} className="cohort-row">
        <div><strong>{item.title} · {t('Attempt {number}',{number:item.number})}</strong>
          {(item.graded_at || item.submitted_at) && <p>{formatDateTime(item.graded_at || item.submitted_at!,locale)}</p>}
        </div>
        <span>{item.score}%{item.passed!==null && ' · '+(item.passed ? t('Passed') : t('Not passed'))}</span>
      </div>)}
    </section>
  </>;
}

function Schedule({data}:{data:Records}) {
  const locale = useLocale();
  const events = data.calendar.map(row=>{
    const start = Date.parse(row.starts_at);
    return {...row,start,end:row.ends_at ? Math.max(start+1, Date.parse(row.ends_at)) : start+1};
  });
  const now = Date.now(), weekStart = locale==='es' ? 1 : 0;
  const [date,setDate] = useState(()=>{
    const next = events.find(row=>row.end>now);
    return calendarDay(next ? Math.max(now,next.start) : events.at(-1)?.start ?? now);
  });
  const [view,setView] = useState<CalendarView>('month'), [all,setAll] = useState(false);
  const {days,events:visible} = calendarPeriod(events,date,view,weekStart,calendarDay);
  const items = all ? events : visible;
  const kind = {teaching:t('Teaching'),session:t('Session'),exam:t('Exam'),due:t('Assignment due')};
  return <section className="learning-list">
    <button className="btn" aria-pressed={all} onClick={()=>{if (all) {setDate(calendarDay(now));setView('month');} setAll(!all);}}>{all ? t('This month') : t('All dates')}</button>
    {!all && <CalendarControls date={date} today={calendarDay(now)} days={days} view={view} weekStart={weekStart}
      shift={(day,mode=view)=>{setDate(day);setView(mode);}}
      countText={count=>countLabel(count,'{count} calendar item','{count} calendar items')}/>}
    {!items.length && <p>{t('No sessions or deadlines.')}</p>}
    {items.map((event,index)=><div className="cohort-row" key={index}>
      <div><strong>{event.title}</strong><p>{kind[event.kind]}{event.detail && ' · '+event.detail}</p></div>
      <TimeDisplay start={event.starts_at} end={event.ends_at || undefined} venueZone={event.time_zone}/>
    </div>)}
  </section>;
}

function Team({open}:{open:(id:number)=>void}) {
  const [search,setSearch] = useState(''), [page,setPage] = useState(1);
  const {data,loading,error,reload} = useDirectoryPage<Person>('learning/team/',{page,search});
  return <>
    <div className="toolbar">
      <input type="search" value={search} aria-label={t('Search people')} placeholder={t('Search people')}
        onChange={e=>{setPage(1);setSearch(e.target.value);}}/>
      <button className="btn" onClick={reload} disabled={loading}>{t('Refresh')}</button>
    </div>
    <ErrorBox message={error}/>
    {loading ? <Spinner/> : !error && !data.total && <p>{t('No learners match your current supervision.')}</p>}
    <section className="learning-list">
      {data.results.map(row=><div className="cohort-row" key={row.id}>
        <button className="text-btn" onClick={()=>open(row.id)}>{row.name}</button>
        <span>{[row.department,row.job_title].filter(Boolean).join(' · ')}</span>
      </div>)}
    </section>
    <PeoplePagination page={data.page} total={data.total} pageSize={data.page_size} loading={loading} onPage={setPage}/>
  </>;
}

type Tab = 'profile'|'schedule'|'transcript'|'team';
export default function LearningRecord({user,admin=false,onClose}:{user:User;admin?:boolean;onClose:()=>void}) {
  useLocale();
  const [target,setTarget] = useState(user.id), [tab,setTab] = useState<Tab>('profile');
  const [profile,setProfile] = useState<Profile>(), [levels,setLevels] = useState<Level[]>([]);
  const [records,setRecords] = useState<Records>(), [error,setError] = useState(''), [busy,setBusy] = useState(false);
  const [retry,setRetry] = useState(0);
  const personal = target===user.id;
  const showTeam = !admin && !user.learner_view;
  useEffect(()=>{
    if (tab==='team') return;
    let active = true;
    setError(''); setProfile(undefined); setRecords(undefined);
    async function load() {
      try {
        if (tab==='profile') {
          const [record,structure] = await Promise.all([
            api<Profile>('learning/profiles/'+target+'/','GET',undefined,30000),
            admin ? api<Structure>('learning/structure/','GET',undefined,30000) : null,
          ]);
          if (active) {setProfile(record);setLevels(structure?.levels || []);}
        } else {
          const value = await api<Records>('learning/records/'+target+'/','GET',undefined,30000);
          if (active) setRecords(value);
        }
      } catch(e) {if (active) setError((e as Error).message);}
    }
    void load();
    const refresh = ()=>setRetry(value=>value+1);
    if (!personal) window.addEventListener('focus',refresh);
    return ()=>{active=false;window.removeEventListener('focus',refresh);};
  },[target,tab,retry,admin,personal]);
  async function save(changes:Record<string,unknown>) {
    if (busy || !personal) return;
    setBusy(true);setError('');
    try {
      await api('learning/profiles/'+target+'/','PATCH',changes);
      onClose();
    } catch(e) {setError((e as Error).message);} finally {setBusy(false);}
  }
  function change(next:Tab,id=target) {
    if (next===tab && id===target) return;
    setTarget(id);setTab(next);setProfile(undefined);setRecords(undefined);setError('');
  }
  const name = profile?.person || records?.person;
  return <Modal title={t('Training record')} onClose={onClose} wide closeDisabled={busy} className="management-dialog">
    <div className="modal-form learning-body">
      <div className="tabs">
        {showTeam && <button className={tab==='team' ? 'active' : ''} disabled={busy} onClick={()=>change('team')}>{t('My team')}</button>}
        {(tab==='team'||!personal) && <button onClick={()=>change('profile',user.id)}>{t('My record')}</button>}
        {tab!=='team' && (['profile','schedule','transcript'] as const).map(key=>
          <button key={key} disabled={busy} className={tab===key ? 'active' : ''} onClick={()=>change(key)}>
            {key==='profile' ? t('Training profile') : key==='schedule' ? t('Schedule') : t('Training transcript')}
          </button>)}
      </div>
      {name && <div><h3>{name.name}</h3><p>{[name.department,name.job_title].filter(Boolean).join(' · ')}</p></div>}
      <ErrorBox message={error}/>
      {tab==='team' ? <Team open={id=>change('profile',id)}/> : <>
        {!name && (!error ? <Spinner/> : <button className="btn" onClick={()=>setRetry(v=>v+1)}>{t('Refresh')}</button>)}
        {tab==='profile' && profile && <ProfilePanel profile={profile} levels={levels} editable={personal} admin={admin} busy={busy} save={save}/>}
        {tab==='transcript' && records && <Transcript data={records}/>}
        {tab==='schedule' && records && <Schedule data={records}/>}
      </>}
    </div>
  </Modal>;
}
