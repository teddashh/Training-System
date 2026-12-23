import {useEffect, useRef, useState} from 'react';
import {api} from './api';
import {t, useLocale} from './i18n';
import type {Cohort, Level, Person, Structure} from './learningTypes';
import {PeoplePicker} from './PeopleDirectory';
import {ErrorBox, Modal, Spinner} from './ui';
import './learning.css';

export function RosterChooser({people, onChange, supervisor=false, disabled}:{
  people:Person[]; onChange:(value:Person[])=>void; supervisor?:boolean; disabled:boolean;
}) {
  const names = useRef<Record<number,Person>>({});
  const [expanded,setExpanded] = useState(false);
  const selected = people.map(row=>row.id);
  return <section className="learning-chooser">
    <strong>{supervisor ? t('Supervisor') : t('Members')} · {people.length}</strong>
    <div className="toolbar">{people.map(person=><button type="button" disabled={disabled} className="btn" key={person.id}
      aria-label={t('Remove {name}', {name:person.name})} onClick={()=>onChange(people.filter(row=>row.id!==person.id))}>
      {person.name}{!person.active && ' · '+t('Disabled')} ×</button>)}</div>
    <details onToggle={e=>setExpanded(e.currentTarget.open)}>
      <summary>{supervisor ? t('Choose supervisor') : t('Choose members')}</summary>
      {expanded && <PeoplePicker selected={selected} disabled={disabled} maxSelected={supervisor ? 1 : undefined}
        onPerson={user=>{
          names.current[user.id] = {id:user.id,name:user.display_name||user.username,department:user.department,job_title:'',active:true};
        }}
        onChange={ids=>onChange(ids.map(id=>people.find(row=>row.id===id) || names.current[id]))}/>}
    </details>
  </section>;
}

export function LevelSelect({levels,value,onChange,required=false,disabled}:{
  levels:Level[]; value:string; onChange:(value:string)=>void; required?:boolean; disabled:boolean;
}) {
  return <label>{t('Training level')}
    <select value={value} disabled={disabled} required={required} onChange={e=>onChange(e.target.value)}>
      <option value="">—</option>
      {levels.map(row=><option key={row.id} value={row.id}>{row.name}</option>)}
    </select>
  </label>;
}

type Edit = {kind:'level'; current?:Level} | {kind:'cohort'; current?:Cohort & {members:Person[]}};
function Editor({edit,levels,onClose,onSaved}:{edit:Edit; levels:Level[]; onClose:()=>void; onSaved:()=>void}) {
  const row = edit.current, group = edit.kind==='cohort', cohort = group ? edit.current : undefined;
  const [name,setName] = useState(row?.name || '');
  const [number,setNumber] = useState(String(group ? cohort?.capacity ?? 25 : edit.current?.position ?? (levels.at(-1)?.position || 0)+1));
  const [level,setLevel] = useState(String(cohort?.level.id || levels[0]?.id || ''));
  const [supervisor,setSupervisor] = useState<Person[]>(cohort?.supervisor ? [cohort.supervisor] : []);
  const [members,setMembers] = useState<Person[]>(cohort?.members || []);
  const [error,setError] = useState(''), [busy,setBusy] = useState(false), [removing,setRemoving] = useState(false);
  const over = group && members.length > Number(number);
  const path = group ? 'learning/cohorts/' : 'learning/levels/';
  async function submit(e:React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true); setError('');
    try {
      const payload = group ? {name, capacity:Number(number), level:Number(level), supervisor:supervisor[0]?.id ?? null,
        members:members.map(person=>person.id)} : {name, position:Number(number)};
      if (!row) await api(path,'POST',payload);
      else if (removing) await api(path+row.id+'/','DELETE',{revision:row.revision});
      else await api(path+row.id+'/','PUT',{revision:row.revision,...payload});
      onSaved();
    } catch(e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const title = group ? (row ? t('Edit cohort') : t('Add cohort')) : (row ? t('Edit level') : t('Add level'));
  return <Modal title={title} wide={group} className="management-dialog" closeDisabled={busy} onClose={onClose}>
    <form className="modal-form learning-body" onSubmit={submit}>
      {removing ? <p>{group ? t('Delete this cohort and end supervision through its membership?') : t('Delete this training level?')} <strong>{row?.name}</strong></p> : <>
        <div className="form-grid">
          <label>{group ? t('Cohort name') : t('Level name')}
            <input required maxLength={100} disabled={busy} value={name} onChange={e=>setName(e.target.value)}/>
          </label>
          <label>{group ? t('Seat limit') : t('Level number')}
            <input required type="number" min="1" max="10000" value={number} disabled={busy} onChange={e=>setNumber(e.target.value)}/>
          </label>
        </div>
        {group && <>
          <LevelSelect levels={levels} value={level} onChange={setLevel} required disabled={busy}/>
          <p>{t('A supervisor can see current members’ learning goals, results and schedules.')}</p>
          <RosterChooser people={supervisor} onChange={setSupervisor} supervisor disabled={busy}/>
          <RosterChooser people={members} onChange={setMembers} disabled={busy}/>
          {over && <p role="alert">{t('Increase capacity or remove people before saving.')}</p>}
        </>}
      </>}
      <ErrorBox message={error}/>
      <div className="modal-footer">
        {row && <button type="button" className="btn" disabled={busy} onClick={()=>{setRemoving(!removing);setError('');}}>
          {removing ? t('Cancel') : t('Delete')}</button>}
        <button type="submit" className="btn primary" disabled={busy || !removing && (over || !name.trim())}>
          {removing ? t('Confirm deletion') : group ? t('Save cohort') : t('Save level')}</button>
      </div>
    </form>
  </Modal>;
}

export default function TrainingCohorts() {
  useLocale();
  const [data,setData] = useState<Structure>(), [edit,setEdit] = useState<Edit>(), [version,setVersion] = useState(0);
  const [error,setError] = useState(''), [busy,setBusy] = useState(false);
  useEffect(()=>{
    let active = true;
    setData(undefined); setError('');
    api<Structure>('learning/structure/','GET',undefined,30000)
      .then(value=>{if (active) setData(value);}).catch(e=>{if(active) setError(e.message);});
    return ()=>{active=false;};
  },[version]);
  async function open(id:number) {
    setBusy(true); setError('');
    try {
      const current = await api<Cohort & {members:Person[]}>('learning/cohorts/'+id+'/','GET',undefined,30000);
      setEdit({kind:'cohort',current});
    } catch(e) {setError((e as Error).message);} finally {setBusy(false);}
  }
  return <section className="learning-body">
    <ErrorBox message={error}/>
    {error && <button className="btn" onClick={()=>setVersion(v=>v+1)}>{t('Refresh')}</button>}
    {!data && !error && <Spinner/>}
    {data && <>
      <section className="panel learning-list">
        <div className="toolbar"><h2>{t('Training levels')}</h2>
          <button className="btn" disabled={busy} onClick={()=>setEdit({kind:'level'})}>{t('Add level')}</button>
        </div>
        {data.levels.map(row=><div className="cohort-row" key={row.id}>
          <strong>{row.position} · {row.name}</strong>
          <button className="text-btn" disabled={busy} onClick={()=>setEdit({kind:'level',current:row})}>{t('Edit level')}</button>
        </div>)}
        {!data.levels.length && <p className="muted">{t('Add a level before creating a cohort.')}</p>}
      </section>
      <section className="panel learning-list">
        <div className="toolbar"><h2>{t('Training cohorts')}</h2>
          <button className="btn primary" disabled={busy || !data.levels.length} onClick={()=>setEdit({kind:'cohort'})}>{t('Add cohort')}</button>
        </div>
        {data.cohorts.map(row=><div className="cohort-row" key={row.id}>
          <div><strong>{row.name}</strong><p>{row.level.name} · {t('Supervisor')} · {row.supervisor?.name || '—'}</p></div>
          <span>{t('Seats used')} · {row.size} / {row.capacity}</span>
          <button className="text-btn" disabled={busy} onClick={()=>open(row.id)}>{t('Edit cohort')}</button>
        </div>)}
      </section>
      {edit && <Editor edit={edit} levels={data.levels} onClose={()=>setEdit(undefined)}
        onSaved={()=>{setEdit(undefined);setVersion(v=>v+1);}}/>}
    </>}
  </section>;
}
