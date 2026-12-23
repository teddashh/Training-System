import type {Course, Material} from '../src/types.ts';
import type {LessonContent, Study, Watch} from '../src/nativeLessons.ts';
import type {DemoData, DemoEnrollment} from './data.ts';
import {courseSections, reportCsv} from './courseGrades.ts';

export type DemoLesson = LessonContent & {id:number; edition:number; revision:number};
export type DemoStudy = Study & {completed_at:string|null; watches:Record<string,Watch & {sequence:number}>};
export const sampleClip = new URL('../e2e/fixtures/synthetic-video.mp4',import.meta.url).href;
export const sampleLesson:DemoLesson = {
  id:1, revision:1, edition:1, title:'Video walkthrough', module:'Practice', body:'', section:'', resources:[],
  video:8, exam:null, published:true, markers:[{at:2,title:'First step',question:'Which step comes first?',
    choices:['Check the situation','Skip the check'],answer:0}],
};
const blank = ():Study => ({answers:{},position_ms:0,completed:false,finished_video:false});
const key = (row:DemoLesson) => row.id + '/' + row.edition;
export const lessonId = (data:DemoData) => Math.max(0, ...Object.values(data.lessons).flat().map(row=>row.id))+1;

type LessonCourse = Pick<Course, 'id'|'package'|'venue'|'blocks'|'current_version'|'can_manage'|'can_learn'> & {
  lessons_state?:string; assessments:{id:number}[];
};

export function lessonSections(data:DemoData, course:LessonCourse, user:number) {
  return (data.lessons[course.id] || []).flatMap(row=>{
    const study = data.lessonStudies[key(row)]?.[user];
    return row.published ? [{id:key(row),end:-1,title:row.title,completed:!!study?.completed,completed_at:study?.completed_at ?? null}] : [];
  });
}
export function updateProgress(data:DemoData, course:LessonCourse, row:DemoEnrollment, now:string) {
  const all = [...courseSections(course,data.sectionDates?.[row.id]), ...lessonSections(data,course,row.user_id)];
  if (row.completed_at || !all.length) return;
  row.progress = Math.floor(100*all.filter(s=>s.completed).length/all.length);
  row.progress_known = true;
  if (row.progress === 100) row.completed_at = now;
}

type Body = Record<string,unknown>;
type Context = {
  data:DemoData; view:LessonCourse; materials:Pick<Material,'id'|'available'|'stream_url'>[]; method:string; body:Body; query:URLSearchParams;
  lessonId:number; report:boolean; now:string;
  json:(data:unknown)=>Response; changed:(data:unknown)=>Response; error:(message:string,status?:number)=>Response;
  paginate:<T>(rows:T[], params:URLSearchParams, size:number)=>unknown;
};
export function lessonRequest({data,view,materials,method,body,query,lessonId:target,report,now,json,changed,error,paginate}:Context) {
  const manager = view.can_manage, user = data.userId!;
  const enrollment = data.enrollments.find(e=>e.course===view.id && e.user_id===user && e.status==='approved');
  const invalid = () => error('Check the required fields.');
  const denied = () => error('Permission denied.',403);
  const stale = () => error('The lesson changed. Reload before saving.',409);
  if (view.venue==='onsite' || view.package || !manager && (!view.can_learn || !enrollment || view.lessons_state!=='open')) return denied();
  const rows = data.lessons[view.id] ??= [];
  if (target) {
    const lesson = rows.find(row=>row.id===target && (manager || row.published));
    if (!lesson) return error('Not found.',404);
    const studies = data.lessonStudies[key(lesson)] ??= {};
    if (report) {
      if (!manager) return denied();
      const people = data.enrollments.filter(e=>e.course===view.id && e.status==='approved' && studies[e.user_id]);
      if (query.has('learner')) {
        const person = people.find(e=>e.user_id===Number(query.get('learner')));
        return json(paginate(person ? Object.values(studies[person.user_id].watches).reverse() : [],query,20));
      }
      const results = people.map(e=>{
        const study = studies[e.user_id], watches = Object.values(study.watches);
        return {user:e.user_id,person:e.person,completed_at:study.completed_at,answers:study.answers,
          sessions:watches.length,watched_ms:watches.reduce((sum,w)=>sum+w.watched_ms,0),
          last_seen:watches.map(w=>w.updated_at).sort().at(-1) ?? null};
      });
      if (query.get('csv')==='1') {
        const questions = lesson.markers.filter(m=>m.question);
        return reportCsv('lesson-'+target+'-activity.csv', [
          ['person','sessions','watched_ms','last_seen','completed_at',...questions.flatMap(m=>['checkpoint_'+m.at+'s_attempts','checkpoint_'+m.at+'s_correct'])],
          ...results.map(r=>[r.person,r.sessions,r.watched_ms,r.last_seen,r.completed_at,
            ...questions.flatMap(m=>[r.answers[m.at]?.attempts,r.answers[m.at]?.correct])])]);
      }
      return json(paginate(results,query,20));
    }
    if (!enrollment || method!=='POST' || lesson.video && !materials.find(m=>m.id===lesson.video)?.available) return denied();
    if (body.revision!==lesson.revision) return stale();
    const study:DemoStudy = studies[user] ?? {...blank(),watches:{},completed_at:null};
    if (body.kind==='answer') {
      const marker = lesson.markers.find(m=>m.at===body.at);
      const option=Number(body.option), attempt=Number(body.attempt);
      if (!marker?.choices || !Number.isInteger(option) || option<0 || option>=marker.choices.length) return invalid();
      const last = study.answers[marker.at];
      if (!last?.correct && attempt===(last?.attempts||0)+1)
        study.answers[marker.at]={attempts:attempt,correct:marker.answer===option};
    } else if (body.kind==='watch') {
      const {session,sequence,duration_ms,position_ms,watched_ms} = body;
      if (!lesson.video || typeof session!=='string' || !/^[a-f0-9-]{36}$/i.test(session)
          || typeof sequence!=='number' || typeof duration_ms!=='number' || typeof position_ms!=='number' || typeof watched_ms!=='number'
          || ![sequence,duration_ms,position_ms,watched_ms].every(Number.isInteger) || duration_ms<=0 || sequence<1
          || Math.min(position_ms,watched_ms)<0 || Math.max(position_ms,watched_ms)>duration_ms) return invalid();
      const prior = study.watches[session];
      if (!prior || sequence>prior.sequence) {
        if (prior && (prior.duration_ms!==duration_ms || prior.watched_ms>watched_ms)) return invalid();
        study.watches[session]={started_at:prior?.started_at ?? now,updated_at:now,sequence,duration_ms,position_ms,watched_ms};
        study.position_ms=position_ms;
        if (watched_ms && position_ms>=duration_ms-Math.min(500,duration_ms/10)) study.finished_video=true;
      }
    } else if (body.kind==='complete') {
      if (lesson.video && !study.finished_video || lesson.markers.some(m=>m.question && !study.answers[m.at]?.correct))
        return error('Finish the video and answer each checkpoint correctly.');
      study.completed=true;
      study.completed_at ??= now;
      if (lesson.section) ((data.sectionDates ??= {})[enrollment.id] ??= {})[lesson.section] ??= now;
    } else return invalid();
    studies[user]=study;
    if (study.completed) updateProgress(data,view,enrollment,now);
    const {answers,completed,position_ms,finished_video}=study;
    return changed({answers,completed,position_ms,finished_video,progress:enrollment.progress});
  }
  const sections = courseSections(view);
  if (method==='POST') {
    if (!manager) return denied();
    if (Array.isArray(body.order)) {
      if (JSON.stringify(body.previous)!==JSON.stringify(rows.map(l=>l.id))) return stale();
      const reordered = body.order.map(id=>rows.find(l=>l.id===id));
      if (reordered.length!==rows.length || new Set(reordered).size!==rows.length || reordered.some(l=>!l)) return invalid();
      rows.splice(0,rows.length,...reordered as DemoLesson[]);
    } else if ('delete' in body) {
      const index=rows.findIndex(l=>l.id===body.delete);
      if (index<0 || rows[index].revision!==body.revision) return stale();
      if (Object.entries(data.lessonStudies).some(([id,value])=>id.startsWith(rows[index].id+'/') && Object.keys(value).length))
        return error('This lesson has learner activity. Unpublish it instead.');
      rows.splice(index,1);
    } else {
      const prior=rows.find(l=>l.id===body.id);
      if (body.id && (!prior || prior.revision!==body.revision)) return stale();
      const {title,module,section='',video=null,resources=[],body:text='',markers=[],exam=null,published=false}=body;
      if (typeof title!=='string' || !title.trim() || typeof module!=='string' || !module.trim() || typeof text!=='string'
          || typeof section!=='string' || section && !sections.some(s=>s.id===section)
          || exam!==null && !view.assessments.some(e=>e.id===exam)
          || video!==null && !materials.some(m=>m.id===video && 'stream_url' in m)
          || !Array.isArray(resources) || !resources.every(id=>materials.some(m=>m.id===id && !('stream_url' in m)))
          || !Array.isArray(markers) || markers.length>100 || markers.length && !video
          || markers.some(m=>!m || !m.title?.trim() || !Number.isInteger(m.at) || m.at<0 || m.question &&
             (!Array.isArray(m.choices) || m.choices.length<2 || !m.choices[m.answer] || new Set(m.choices).size!==m.choices.length))
          || new Set(markers.map(m=>m.at)).size!==markers.length) return invalid();
      const row:DemoLesson = {id:prior?.id ?? lessonId(data),revision:(prior?.revision||0)+1,edition:prior?.edition||1,
        title,module,section,body:text,video:video as number|null,exam:exam as number|null,published:!!published,
        resources,markers:[...markers].sort((a,b)=>a.at-b.at)};
      if (prior) {
        if ((['body','section','video','exam','markers','resources'] as const).some(k=>JSON.stringify(row[k])!==JSON.stringify(prior[k]))) row.edition++;
        rows[rows.indexOf(prior)]=row;
      } else rows.push(row);
    }
  }
  const lessons = rows.filter(l=>manager || l.published).map(lesson=>{
    const {answers,completed,position_ms,finished_video} = data.lessonStudies[key(lesson)]?.[user] || blank();
    const video_locked=!!lesson.video && !materials.find(m=>m.id===lesson.video)?.available;
    return {...lesson,exam:view.assessments.some(e=>e.id===lesson.exam)?lesson.exam:null,video_locked,
      markers:manager?lesson.markers:video_locked?[]:lesson.markers.map(({answer,...rest})=>rest),
      answers,completed,position_ms,finished_video};
  });
  return (method==='POST'?changed:json)({lessons,sections,materials,can_report:manager});
}
