import { useEffect, useState } from 'react';
import { GraduationCap } from 'lucide-react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Modal, Spinner } from './ui';
import { PeoplePagination } from './PeopleDirectory';
import { useDirectoryPage } from './useDirectoryPage';
import TimeDisplay from './TimeDisplay';
import SessionAttendance from './SessionAttendance';
import type { TeachingDuty, TeachingMember, TeachingRole, TeachingSubject, TeachingTeam } from './teaching';
import type { Course, User } from './types';
import './teaching.css';

const roles = {instructor: 'Instructor', assistant: 'Teaching assistant'};
const blank = {title: '', plan: ''};
type Candidate = Pick<User, 'id' | 'display_name' | 'username' | 'department'>;
type CourseRef = Pick<Course, 'id' | 'title'>;

export function TeachingTeamButton({course}: {course: CourseRef}) {
  const [open, setOpen] = useState(false);
  useLocale();
  return <>
    <button type="button" onClick={() => setOpen(true)}><GraduationCap size={16} />{t('Teaching team')}</button>
    {open && <TeamEditor course={course} close={() => setOpen(false)} />}
  </>;
}

function TeamEditor({course, close}: {course: CourseRef; close: () => void}) {
  useLocale();
  const path = `courses/${course.id}/teaching-team/`;
  const [team, setTeam] = useState<TeachingTeam>();
  const [error, setError] = useState(''), [busy, setBusy] = useState(false), [retry, setRetry] = useState(0);
  const [subject, setSubject] = useState<Partial<Pick<TeachingSubject, 'id'>> & typeof blank>(blank);
  const [staff, setStaff] = useState<{user: number; name: string}>();
  const [responsibility, setResponsibility] = useState<TeachingRole>('instructor');
  const [subjects, setSubjects] = useState<number[]>([]);
  const [search, setSearch] = useState(''), [page, setPage] = useState(1);
  const options = useDirectoryPage<Candidate>(`courses/${course.id}/teaching-options/`, {search, page, page_size: 10});
  useEffect(() => {
    let active = true;
    api<TeachingTeam>(path, 'GET', undefined, 30_000)
      .then(data => { if (active) setTeam(data); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [path, retry]);

  function select(person?: {user: number; name: string}) {
    const member = team?.members.find(m => m.user === person?.user);
    setStaff(person);
    setResponsibility(member?.role ?? 'instructor');
    setSubjects(member?.subjects ?? []);
  }
  async function save(change: Record<string, unknown>) {
    if (busy || !team) return;
    setBusy(true); setError('');
    try {
      const updated = await api<TeachingTeam>(path, 'POST', {...change, revision: team.revision}, 30_000);
      setTeam(updated);
      if (change.action === 'subject' || (change.action === 'delete_subject' && change.subject === subject.id)) setSubject(blank);
      if (change.action === 'assign' || (change.action === 'remove' && change.user === staff?.user)) select();
      if (change.action === 'delete_subject') setSubjects(ids => ids.filter(id => id !== change.subject));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  function reload() {
    setTeam(undefined); setError(''); select(); setRetry(v => v + 1);
    if (subject.id) setSubject(blank);
    options.reload();
  }
  return <Modal title={t('Teaching team')} wide onClose={close} closeDisabled={busy}>
    <div className="modal-form teaching">
      <h3>{course.title}</h3>
      <p className="muted">{t('Instructors can edit assigned plans. Assistants can read them. Both can mark individual attendance for this course.')}</p>
      {error && <div className="teaching-error"><ErrorBox message={error} /><button className="btn" onClick={reload}>{t('Reload')}</button></div>}
      {!team ? !error && <Spinner /> : <>
        <fieldset className="teaching-section" disabled={busy}>
          <legend>{t('Subjects')}</legend>
          {team.subjects.map(row => <div key={row.id} className="teaching-member teaching-subject">
            <div><strong>{row.title}</strong>{row.plan && <p>{row.plan}</p>}</div>
            <button type="button" className="btn" onClick={() => setSubject(row)}>{t('Edit')}</button>
            <button type="button" className="btn" onClick={() => {
              if (window.confirm(t('Delete subject “{title}”?', {title: row.title}))) void save({action: 'delete_subject', subject: row.id});
            }}>{t('Delete')}</button>
          </div>)}
          <label>{t('Subject name')}<input maxLength={100} value={subject.title}
            onChange={e => setSubject({...subject, title: e.target.value})} /></label>
          <label>{t('Teaching plan')}<textarea maxLength={5000} rows={3} value={subject.plan}
            onChange={e => setSubject({...subject, plan: e.target.value})} /></label>
          <div className="teaching-actions">
            <button type="button" className="btn" disabled={!subject.title.trim()}
              onClick={() => void save({action: 'subject', subject: subject.id, title: subject.title, plan: subject.plan})}>
              {t(subject.id ? 'Save subject' : 'Add subject')}
            </button>
            {subject.id && <button type="button" className="btn" onClick={() => setSubject(blank)}>{t('Cancel')}</button>}
          </div>
        </fieldset>
        <fieldset className="teaching-section" disabled={busy}>
          <legend>{t('Teaching staff')}</legend>
          {team.members.map((m: TeachingMember) => <div key={m.user} className="teaching-member">
            <div><strong>{m.name}</strong> · {t(roles[m.role])} {!m.active && t('Inactive')}
              <p>{team.subjects.filter(s => m.subjects.includes(s.id)).map(s => s.title).join(' · ')}</p>
            </div>
            <button type="button" className="btn" disabled={!m.active} onClick={() => select(m)}>{t('Edit')}</button>
            <button type="button" className="btn" onClick={() => {
              if (window.confirm(t('Remove {name} from the teaching team?', {name: m.name}))) void save({action: 'remove', user: m.user});
            }}>{t('Remove')}</button>
          </div>)}
          <label>{t('Find teaching staff')}<input type="text" value={search}
            onChange={e => { setSearch(e.target.value); setPage(1); }} /></label>
          {options.error ? <><ErrorBox message={options.error} /><button type="button" className="btn" onClick={options.reload}>{t('Try again')}</button></>
            : options.loading ? <Spinner /> : !options.data.total && <p>{t('No eligible teaching staff found.')}</p>}
          {options.data.results.map(u => <label className="checkbox-label" key={u.id}>
            <input type="radio" name="teacher" checked={u.id === staff?.user}
              onChange={() => select({user: u.id, name: u.display_name || u.username})} />
            <span>{u.display_name || u.username} · {u.username} {u.department}</span>
          </label>)}
          {options.data.total > 10 && <PeoplePagination page={options.data.page} total={options.data.total} pageSize={10}
            onPage={setPage} loading={options.loading} />}
          {staff && <strong>{staff.name}</strong>}
          <label>{t('Teaching role')}<select aria-label={t('Teaching role')} value={responsibility}
            onChange={e => setResponsibility(e.target.value as TeachingRole)}>
            <option value="instructor">{t('Instructor')}</option>
            <option value="assistant">{t('Teaching assistant')}</option>
          </select></label>
          {team.subjects.map(s => <label key={s.id} className="checkbox-label">
            <input type="checkbox" checked={subjects.includes(s.id)} onChange={e =>
              setSubjects(e.target.checked ? [...subjects, s.id] : subjects.filter(id => id !== s.id))} />{s.title}
          </label>)}
          <div className="teaching-actions">
            <button type="button" className="btn primary" disabled={!staff}
              onClick={() => void save({action: 'assign', user: staff?.user, role: responsibility, subjects})}>{t('Save assignment')}</button>
            {staff && <button type="button" className="btn" onClick={() => select()}>{t('Cancel')}</button>}
          </div>
        </fieldset>
      </>}
    </div>
  </Modal>;
}

export function MyTeachingAssignments() {
  useLocale();
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn" onClick={() => setOpen(true)}><GraduationCap size={16} />{t('My teaching assignments')}</button>
    {open && <Duties close={() => setOpen(false)} />}
  </>;
}

function Duties({close}: {close: () => void}) {
  useLocale();
  const [duties, setDuties] = useState<TeachingDuty[]>(), [retry, setRetry] = useState(0);
  const [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<number>(), [session, setSession] = useState<number>();
  useEffect(() => {
    let active = true;
    api<TeachingDuty[]>('courses/teaching/', 'GET', undefined, 30_000)
      .then(result => { if (active) setDuties(result); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [retry]);

  async function save(duty: TeachingDuty, subject: TeachingSubject) {
    setBusy(true); setError(''); setSaved(undefined);
    try {
      const {revision} = await api<{revision: number}>(`courses/${duty.id}/teaching-team/`, 'POST',
        {action: 'plan', revision: duty.revision, subject: subject.id, plan: subject.plan}, 30_000);
      setDuties(rows => rows?.map(d => d.id === duty.id ? {...d, revision} : d));
      setSaved(subject.id);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title={t('My teaching assignments')} wide onClose={close} closeDisabled={busy}>
    <div className="modal-form teaching">
      {error && <div className="teaching-error"><ErrorBox message={error} />
        <button className="btn" type="button" onClick={() => {
          setError(''); setDuties(undefined); setSaved(undefined); setRetry(v => v + 1);
        }}>{t('Reload')}</button></div>}
      {!duties ? !error && <Spinner /> : !duties.length ? <p>{t('No teaching assignments.')}</p> :
        duties.map(duty => {
          const responsibility = duty.role;
          return <section key={duty.id} className="teaching-section">
            <h3>{duty.title} · {t(roles[responsibility])}</h3>
            {duty.subjects.map(s => <div className="teaching-section" key={s.id}>
              <strong>{s.title}</strong>
              {responsibility === 'instructor' ? <>
                <label>{t('Teaching plan')}<textarea rows={4} value={s.plan} maxLength={5000} disabled={busy}
                  onChange={e => {
                    setSaved(undefined);
                    const plan = e.target.value;
                    setDuties(duties.map(d => d.id !== duty.id ? d : {...d, subjects: d.subjects.map(row =>
                      row.id === s.id ? {...row, plan} : row)}));
                  }} /></label>
                <div className="teaching-actions">
                  <button type="button" className="btn primary" disabled={busy} onClick={() => void save(duty, s)}>{t('Save plan')}</button>
                  {saved === s.id && <p role="status">{t('Plan saved')}</p>}
                </div>
              </> : <p>{s.plan || t('No teaching plan yet.')}</p>}
            </div>)}
            {duty.sessions.map(row => <section key={row.id} className="teaching-section">
              <strong>{row.title}</strong>
              <TimeDisplay start={row.starts_at} end={row.ends_at} venueZone={row.time_zone}/>
              {row.location && <p>{row.location}</p>}
              {row.meeting_url && <a href={row.meeting_url} target="_blank" rel="noopener noreferrer">{t('Join meeting')}</a>}
              <button type="button" className="btn" aria-expanded={session === row.id}
                onClick={() => setSession(session === row.id ? undefined : row.id)}>{t('Attendance')}</button>
              {session === row.id && <SessionAttendance delegated heading={false} course={duty}
                session={row} refreshKey={0} onSaved={() => {}} />}
            </section>)}
          </section>;
        })}
    </div>
  </Modal>;
}
