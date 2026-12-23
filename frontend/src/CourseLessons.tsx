import { chapterTemplate } from './nativeLessons';
import { useEffect, useRef, useState } from 'react';
import { BookOpen } from 'lucide-react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { formatDateTime } from './datetime';
import { appPath } from './paths';
import { Modal, ErrorBox, Pagination, Spinner } from './ui';
import { MaterialVideo } from './VideoMaterialViewer';
import CourseMaterials from './CourseMaterials';
import { useDirectoryPage } from './useDirectoryPage';
import type { Course } from './types';
import type { ActivityRow, LessonContent, LessonOutline, Marker, NativeLesson, Watch } from './nativeLessons';
import './nativeLessons.css';


export function CourseLessons({course}:{course:Course}) {
  const [open,setOpen]=useState(false);
  useLocale();
  if (!course.can_manage || course.package || course.venue!=='online') return null;
  return <>
    <button type="button" onClick={()=>setOpen(true)}><BookOpen size={16}/>{t('Course lessons')}</button>
    {open && <Editor course={course} close={()=>setOpen(false)}/>}
  </>;
}

type Draft = LessonContent & Partial<Pick<NativeLesson,'id'|'revision'>>;
const blank:Draft={title:'',module:'',section:'',body:'',exam:null,resources:[],published:false,video:null,markers:[]};

function Editor({course,close}:{course:Course; close:()=>void}) {
  useLocale();
  const path=`courses/${course.id}/lessons/`;
  const [outline,setOutline]=useState<LessonOutline>(), [draft,setDraft]=useState<Draft>();
  const [error,setError]=useState(''), [busy,setBusy]=useState(false), [retry,setRetry]=useState(0);
  const [report,setReport]=useState<number>();
  const [duration,setDuration]=useState<number>();
  const player=useRef<HTMLVideoElement>(null);
  useEffect(()=>{
    let active=true;
    api<LessonOutline>(path,'GET',undefined,30_000).then(value=>{if(active)setOutline(value);})
      .catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[path,retry]);

  function edit(item?:Draft) {
    setError(''); setDuration(undefined); setDraft(item); setReport(undefined);
  }
  async function save(data:unknown) {
    setBusy(true);setError('');
    try {
      setOutline(await api<LessonOutline>(path,'POST',data,30_000));
      edit();
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  function reorder(index:number,delta:number) {
    const previous=outline!.lessons.map(l=>l.id), order=[...previous];
    [order[index],order[index+delta]]=[order[index+delta],order[index]];
    void save({previous,order});
  }
  function updateMarker(index:number,patch:Partial<Marker>) {
    if (draft) setDraft({...draft,markers:draft.markers.map((m,i)=>i===index?{...m,...patch}:m)});
  }
  async function load(file?:File) {
    if (!file || !draft) return;
    setBusy(true);
    try {
      if (file.size>512_000) throw new Error();
      const markers=JSON.parse(await file.text());
      if (!Array.isArray(markers) || markers.length>100 || markers.some(m=>!m || !Number.isInteger(m.at) || m.at<0 ||
          typeof m.title!=='string' || 'question' in m && (typeof m.question!=='string' ||
          !Array.isArray(m.choices) || m.choices.length<2 || m.choices.length>8 ||
          m.choices.some((choice:unknown)=>typeof choice!=='string') || !Number.isInteger(m.answer) || !m.choices[m.answer])))
        throw new Error();
      if (!draft.markers.length || window.confirm(t('Replace the current chapters?'))) {
        setDraft({...draft,markers:markers.map(m=>m.question?{at:m.at,title:m.title,question:m.question,choices:m.choices,answer:m.answer}:{at:m.at,title:m.title})});
        setError('');
      }
    } catch { setError(t('Use a chapter JSON file like the sample, up to 500 KB.')); }
    finally { setBusy(false); }
  }
  const video=outline?.materials.find(m=>m.id===draft?.video);
  const invalidTime=draft?.markers.some((m,i)=>m.at<0 || duration!==undefined && m.at>=duration ||
    draft.markers.some((n,j)=>j<i && n.at===m.at));
  return <Modal title={t('Course lessons')} onClose={close} closeDisabled={busy} wide>
    <div className="modal-form native-editor">
      <h3>{course.title}</h3>
      {error && <div className="lesson-error"><ErrorBox message={error}/><button type="button" className="btn"
        onClick={()=>{edit();setOutline(undefined);setRetry(v=>v+1);}}>{t('Reload')}</button></div>}
      {!outline ? !error && <Spinner/> : <>
        {(course.delivery_mode==='scheduled' || !!outline.lessons.length || !!outline.materials.length)
          ? <details><summary>{t('Lesson materials')}</summary>
              <CourseMaterials course={course} edit onItems={materials=>setOutline(old=>old && {...old,materials})}/>
            </details>
          : <p>{t('Save a draft lesson first to upload files and video.')}</p>}
        {!draft ? <>
          {outline.lessons.map((row,index)=><article key={row.id} className="native-lesson">
            <strong>{index+1}. {row.module} · {row.title} · {t(row.published?'Published':'Draft')}</strong>
            <div className="lesson-actions">
              <button type="button" className="btn" disabled={busy} onClick={()=>edit(row)}>{t('Edit lesson')}</button>
              <button type="button" className="btn" disabled={busy || !index} onClick={()=>reorder(index,-1)}>{t('Move lesson up')}</button>
              <button type="button" className="btn" disabled={busy || index===outline.lessons.length-1} onClick={()=>reorder(index,1)}>{t('Move lesson down')}</button>
              {outline.can_report && <button type="button" className="btn" aria-expanded={report===row.id}
                onClick={()=>setReport(report===row.id?undefined:row.id)}>{t('Lesson activity')}</button>}
              <button type="button" className="btn danger-text" disabled={busy} onClick={()=>{
                if (window.confirm(t('Delete lesson “{title}”?',{title:row.title}))) void save({delete:row.id,revision:row.revision});
              }}>{t('Delete')}</button>
            </div>
            {report===row.id && <Report course={course.id} lesson={row}/>}
          </article>)}
          <button type="button" className="btn primary" disabled={busy} onClick={()=>edit({...blank,module:outline.lessons.at(-1)?.module||''})}>{t('Add lesson')}</button>
        </> : <fieldset className="native-lesson" disabled={busy}>
          <label>{t('Module name')}<input maxLength={100} value={draft.module} onChange={e=>setDraft({...draft,module:e.target.value})}/></label>
          <label>{t('Lesson title')}<input maxLength={200} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label>
          <label>{t('Lesson text')}<textarea rows={4} maxLength={20000} value={draft.body} onChange={e=>setDraft({...draft,body:e.target.value})}/></label>
          <label>{t('Course section')}<select value={draft.section} onChange={e=>setDraft({...draft,section:e.target.value})}>
            <option value="">{t('None')}</option>
            {outline.sections.map((s,i)=><option value={s.id} key={s.id}>{s.title || t('Section {number}',{number:i+1})}</option>)}
          </select></label>
          {draft.section && !outline.sections.some(s=>s.id===draft.section) && <p role="alert">{t('This section changed. Open the course again.')}</p>}
          <label>{t('Linked assessment')}<select value={draft.exam??''} onChange={e=>setDraft({...draft,exam:Number(e.target.value)||null})}>
            <option value="">{t('None')}</option>
            {course.assessments.map(a=><option value={a.id} key={a.id}>{a.title}</option>)}
          </select></label>
          {outline.materials.filter(m=>!('stream_url' in m)).map(m=><label key={m.id} className="checkbox-label">
            <input type="checkbox" checked={draft.resources.includes(m.id)} onChange={e=>setDraft({...draft,
              resources:e.target.checked?[...draft.resources,m.id]:draft.resources.filter(id=>id!==m.id)})}/>{m.title}
          </label>)}
          <label>{t('Lesson video')}<select value={draft.video??''} onChange={e=>{
            const id=Number(e.target.value)||null;
            if (draft.markers.length && !window.confirm(t('Replace the current chapters?'))) return;
            setDraft({...draft,video:id,markers:[]});setDuration(undefined);
          }}>
            <option value="">{t('None')}</option>
            {outline.materials.filter(m=>'stream_url' in m).map(m=><option value={m.id} key={m.id}>{m.title}</option>)}
          </select></label>
          {video && <>
            {video.stream_url && <MaterialVideo key={video.id} player={player} item={video} events={{onLoadedMetadata:e=>setDuration(e.currentTarget.duration)}}/>}
            <h3>{t('Video chapters')}</h3>
            <a href={chapterTemplate} download="chapters.json">{t('Download sample chapters')}</a>
            <label>{t('Import chapters')}<input type="file" accept="application/json,.json" onChange={e=>{void load(e.target.files?.[0]);e.target.value='';}}/></label>
            {draft.markers.map((marker,index)=><div key={index} className="lesson-question">
              <label>{t('Start time (seconds)')}<input type="number" min={0} step={1} value={marker.at}
                onChange={e=>updateMarker(index,{at:Number(e.target.value)})}/></label>
              <label>{t('Chapter title')}<input maxLength={160} value={marker.title} onChange={e=>updateMarker(index,{title:e.target.value})}/></label>
              <label>{t('Checkpoint question')}<input maxLength={1000} value={marker.question??''} onChange={e=>updateMarker(index,
                e.target.value?{question:e.target.value,choices:marker.choices??['',''],answer:marker.answer??0}:
                  {question:undefined,choices:undefined,answer:undefined})}/></label>
              {marker.choices && <>
                {marker.choices.map((choice,n)=><label key={n}>{t('Choice {number}',{number:n+1})}
                  <input value={choice} maxLength={300} onChange={e=>updateMarker(index,{choices:marker.choices!.map((v,j)=>j===n?e.target.value:v)})}/>
                </label>)}
                <label>{t('Correct choice')}<select value={marker.answer} onChange={e=>updateMarker(index,{answer:Number(e.target.value)})}>
                  {marker.choices.map((choice,n)=><option value={n} key={n}>{n+1}. {choice}</option>)}
                </select></label>
                <div className="lesson-actions">
                  <button type="button" className="btn" disabled={marker.choices.length>=8} onClick={()=>updateMarker(index,{choices:[...marker.choices!,'']})}>{t('Add choice')}</button>
                  <button type="button" className="btn" disabled={marker.choices.length<=2} onClick={()=>updateMarker(index,
                    {choices:marker.choices!.slice(0,-1),answer:Math.min(marker.answer!,marker.choices!.length-2)})}>{t('Remove last choice')}</button>
                </div>
              </>}
              <button type="button" className="btn" onClick={()=>setDraft({...draft,markers:draft.markers.filter((_,i)=>i!==index)})}>{t('Delete chapter')}</button>
            </div>)}
            <button type="button" className="btn" disabled={draft.markers.length>=100} onClick={()=>setDraft({...draft,
              markers:[...draft.markers,{at:Math.floor(player.current?.currentTime||0),title:''}]})}>{t('Add chapter')}</button>
            {invalidTime && <p role="alert">{t('Use distinct chapter times before the end of the video.')}</p>}
          </>}
          <label className="checkbox-label"><input type="checkbox" checked={draft.published}
            onChange={e=>setDraft({...draft,published:e.target.checked})}/>{t('Publish lesson')}</label>
          <div className="lesson-actions">
            <button type="button" className="btn primary" disabled={!draft.module.trim() || !draft.title.trim() || invalidTime}
              onClick={()=>void save(draft)}>{t('Save lesson')}</button>
            <button type="button" className="btn" onClick={()=>edit()}>{t('Cancel')}</button>
          </div>
        </fieldset>}
      </>}
    </div>
  </Modal>;
}

function Report({course,lesson}:{course:number;lesson:NativeLesson}) {
  const locale=useLocale();
  const [page,setPage]=useState(1), [learner,setLearner]=useState<number>(), [history,setHistory]=useState(1);
  const path=`courses/${course}/lessons/${lesson.id}/statistics/`;
  const overview=useDirectoryPage<ActivityRow>(path,{page,page_size:20});
  const detail=useDirectoryPage<Watch>(path,{learner:learner||0,page:history,page_size:20},!!learner);
  return <div className="lesson-report">
    <p>{t('Playback time comes from the learner’s player. Each visit counts separately.')}</p>
    <a href={appPath('/api/'+path+'?csv=1')}>{t('Download CSV')}</a>
    <ErrorBox message={overview.error}/>
    {overview.error && <button className="btn" onClick={overview.reload}>{t('Try again')}</button>}
    {overview.loading ? <Spinner/> : !overview.data.total && <p>{t('No lesson activity yet.')}</p>}
    {overview.data.results.map(row=><div className="lesson-question" key={row.user}>
      <strong>{row.person} · {row.completed_at ? t('Lesson completed') : t('In progress')}</strong>
      <p>{t('Visits {count} · Playback {seconds} s',{count:row.sessions,seconds:Math.round(row.watched_ms/1000)})}</p>
      {lesson.markers.filter(m=>m.question).map(m=><p key={m.at}>{m.title} · {t('Attempts')}: {row.answers[m.at]?.attempts||0}
        {' · '}{t(row.answers[m.at]?.correct?'Correct':'Not yet correct')}</p>)}
      {row.sessions>0 && <button type="button" className="btn" aria-expanded={learner===row.user}
        onClick={()=>{setLearner(learner===row.user?undefined:row.user);setHistory(1);}}>{t('Watch history')}</button>}
      {learner===row.user && <>
        <ErrorBox message={detail.error}/>
        {detail.error && <button className="btn" onClick={detail.reload}>{t('Try again')}</button>}
        {detail.loading && <Spinner/>}
        {detail.data.results.map((w,i)=><p className="watch-entry" key={i}>{formatDateTime(w.started_at,locale)}
          {' · '}{t('Played {seconds} s · Position {position} / {duration} s',{seconds:Math.round(w.watched_ms/1000),
            position:Math.round(w.position_ms/1000),duration:Math.round(w.duration_ms/1000)})}</p>)}
        {detail.data.total>20 && <Pagination page={detail.data.page} total={detail.data.total} pageSize={20}
          onPage={setHistory} loading={detail.loading} countText="Page {page} of {pages}"/>}
      </>}
    </div>)}
    {overview.data.total>20 && <Pagination page={overview.data.page} total={overview.data.total} pageSize={20}
      onPage={setPage} loading={overview.loading} countText="Page {page} of {pages}"/>}
  </div>;
}
