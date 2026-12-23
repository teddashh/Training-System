import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Spinner } from './ui';
import type { Course } from './types';
import type { LessonOutline, NativeLesson, Study } from './nativeLessons';
import { MaterialVideo } from './VideoMaterialViewer';
import MaterialList from './MaterialList';
import AssessmentBlock from './AssessmentBlock';
import './nativeLessons.css';

type ReaderProps = {course:Course; onComplete:(progress:number, section:string)=>void};

export function LessonReader({course, onComplete}:ReaderProps) {
  useLocale();
  const [outline,setOutline] = useState<LessonOutline>(), [error,setError] = useState('');
  const [selected,setSelected] = useState(0), [reload,setReload] = useState(0);
  useEffect(()=>{
    let active = true;
    setError('');
    api<LessonOutline>(`courses/${course.id}/lessons/`,'GET',undefined,30_000)
      .then(data=>{ if (active) setOutline(data); })
      .catch(e=>{ if (active) setError(e.message); });
    return ()=>{ active=false; };
  },[course.id,reload]);
  if (error) return <><ErrorBox message={error}/><button className="btn" onClick={()=>setReload(v=>v+1)}>{t('Reload')}</button></>;
  if (!outline) return <Spinner/>;
  const rows=outline.lessons.filter(l=>l.published);
  if (!rows.length) return null;
  const lesson = rows[selected] || rows[0];
  return <section className="lesson-reader">
    <nav aria-label={t('Course lessons')}>
      {rows.map((unit,i)=><button key={unit.id} type="button" className="btn" aria-current={lesson.id===unit.id?'step':undefined}
        onClick={()=>setSelected(i)}>{i+1}. {unit.module} · {unit.title}{unit.completed?' ✓':''}</button>)}
    </nav>
    <LessonContent key={lesson.id} course={course} lesson={lesson} outline={outline} onComplete={onComplete}
      onStudy={patch=>setOutline(o=>o && ({...o, lessons:o.lessons.map(l=>l.id===lesson.id?{...l,...patch}:l)}))}/>
    <div className="lesson-actions">
      <button type="button" className="btn" disabled={selected===0} onClick={()=>setSelected(i=>i-1)}>{t('Previous lesson')}</button>
      <button type="button" className="btn" disabled={selected>=rows.length-1} onClick={()=>setSelected(i=>i+1)}>{t('Next lesson')}</button>
    </div>
  </section>;
}

function LessonContent({course,lesson,outline,onStudy,onComplete}:ReaderProps & {
  lesson:NativeLesson; outline:LessonOutline; onStudy:(patch:Partial<Study>)=>void;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const queued = useRef(Promise.resolve());
  const session = useRef(''), sequence = useRef(0), last = useRef(-1);
  const [error,setError] = useState(''), [busy,setBusy] = useState(false);
  const [checkpoint,setCheckpoint] = useState<number>(), [choice,setChoice] = useState<number>();
  const [unavailable,setUnavailable] = useState(false);
  const path = `courses/${course.id}/lessons/${lesson.id}/activity/`;
  const item=outline.materials.find(m=>m.id===lesson.video);
  const current=lesson.markers.find(m=>m.at===checkpoint && !lesson.answers[m.at]?.correct);
  const resume=useRef(false);
  useEffect(()=>{
    if (resume.current && !current) {
      resume.current=false;
      void video.current?.play().catch(()=>setError(t('Press play to continue.')));
    }
  },[current]);
  const sectionIndex=outline.sections.findIndex(s=>s.id===lesson.section);
  const blocks=sectionIndex<0 ? [] : course.blocks.slice((outline.sections[sectionIndex-1]?.end ?? -1)+1,outline.sections[sectionIndex].end+1);
  const allowed=!lesson.video_locked && !unavailable && (!item || lesson.finished_video) &&
    lesson.markers.every(m=>!m.question || lesson.answers[m.at]?.correct);

  function observe(force=false) {
    const node=video.current;
    if (course.can_manage || !node || !node.getAttribute('src') || !Number.isFinite(node.duration) || !node.duration) return;
    const position_ms=Math.round(node.currentTime*1000), duration_ms=Math.round(node.duration*1000);
    if (last.current===position_ms || (!force && last.current>=0 && Math.abs(position_ms-last.current)<5000)) return;
    let played=0;
    for (let i=0;i<node.played.length;i++) played+=node.played.end(i)-node.played.start(i);
    if (!played) return;
    last.current=position_ms;
    session.current ||= crypto.randomUUID();
    const seq=++sequence.current;
    // A single playback can fire timeupdate, pause and ended together.
    // Keep these writes ordered, including the last observation before an answer.
    queued.current = queued.current.then(()=>api<Study>(path,'POST',{
      kind:'watch',revision:lesson.revision,sequence:seq,session:session.current,
      duration_ms, position_ms:Math.min(position_ms,duration_ms), watched_ms:Math.min(Math.round(played*1000),duration_ms)},15_000))
      .then(state=>{
        // A delayed observation must never overwrite a newer answer or another session's position.
        if (sequence.current===seq) onStudy({position_ms:state.position_ms,finished_video:state.finished_video});
      }).catch(e=>{ if (sequence.current===seq) { setError(e.message); last.current=-1; } });
  }
  function inspect() {
    const node=video.current;
    if (!node || course.can_manage) return;
    const next=lesson.markers.find(m=>m.question && !lesson.answers[m.at]?.correct && m.at<=node.currentTime);
    if (next) {
      node.pause();
      if (node.currentTime>next.at+0.25) node.currentTime=next.at;
      setCheckpoint(next.at);
    }
    observe();
  }
  async function submit(kind:'answer'|'complete') {
    setError(''); setBusy(true);
    try {
      if (kind==='answer') observe(true);
      await queued.current;
      const state=await api<Study & {progress:number}>(path,'POST',{kind,revision:lesson.revision,option:choice,
        at:checkpoint,attempt:checkpoint===undefined?undefined:(lesson.answers[checkpoint]?.attempts||0)+1},20_000);
      if (kind==='complete') {
        onStudy({completed:true}); onComplete(state.progress,lesson.section);
      } else {
        onStudy({answers:state.answers});
        if (current && state.answers[current.at]?.correct) {
          resume.current=true;
          setCheckpoint(undefined); setChoice(undefined);
        }
      }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <article className="native-lesson">
    <h2>{lesson.title}</h2>
    {lesson.body && <p className="lesson-body">{lesson.body}</p>}
    {blocks.map((block,i)=>block.type==='heading' ? <h3 key={i}>{block.text}</h3> :
      <p key={i} className={block.type==='callout'?'lesson-callout':''}>{block.text}</p>)}
    <MaterialList items={outline.materials.filter(m=>lesson.resources.includes(m.id))}/>
    {(lesson.video_locked || unavailable) && <p>{t('This material is not available now.')}</p>}
    {item?.stream_url && !unavailable && <>
      <MaterialVideo item={item} player={video} onUnavailable={()=>setUnavailable(true)} events={{
        controls:!current, onLoadedMetadata:e=>{
          const node=e.currentTarget;
          if (lesson.position_ms && !lesson.finished_video) node.currentTime=lesson.position_ms/1000;
          inspect();
        },onTimeUpdate:inspect,onPlay:inspect,onSeeking:inspect,onPause:()=>observe(true),onEnded:()=>observe(true),
      }}/>
      <div className="lesson-actions">{lesson.markers.map(m=><button type="button" className="btn" key={m.at}
        disabled={!!current} onClick={()=>{if (video.current) video.current.currentTime=m.at;}}>
        {Math.floor(m.at/60)}:{String(m.at%60).padStart(2,'0')} · {m.title}{lesson.answers[m.at]?.correct?' ✓':''}
      </button>)}</div>
      {current && <fieldset className="lesson-question" disabled={busy}>
        <legend>{current.question}</legend>
        {current.choices?.map((option,index)=><label key={index} className="checkbox-label">
          <input type="radio" name="checkpoint" checked={choice===index} onChange={()=>setChoice(index)}/>{option}
        </label>)}
        <button type="button" className="btn primary" disabled={choice===undefined} onClick={()=>void submit('answer')}>{t('Check answer')}</button>
        {lesson.answers[current.at] && !lesson.answers[current.at].correct && <p role="status">{t('Try again')}</p>}
      </fieldset>}
    </>}
    {lesson.exam && <AssessmentBlock variant="learner" course={{...course,assessments:course.assessments.filter(a=>a.id===lesson.exam)}}/>}
    {error && <><ErrorBox message={error}/>{video.current && <button type="button" className="btn" onClick={()=>{ setError(''); observe(true); }}>{t('Retry playback save')}</button>}</>}
    {course.can_manage ? <p>{t('Preview only. No learning activity is recorded.')}</p> : lesson.completed ?
      <p role="status">{t('Lesson completed')}</p> : <>
        {(item || lesson.video_locked) && !allowed && <p className="muted">{t('Finish the video and answer each checkpoint correctly.')}</p>}
        <button type="button" className="btn primary" disabled={busy || !allowed} onClick={()=>void submit('complete')}>{t('Complete lesson')}</button>
      </>}
  </article>;
}
