import type {Course, CourseSession, Exam, User} from '../src/types.ts';
import type {Level, Person, Profile, Records} from '../src/learningTypes.ts';
import type {DemoData} from './data.ts';
import {gradeRow, requiredByCourse} from './courseGrades.ts';

type CohortRow = {id:number; revision:number; name:string; level:number; supervisor:number|null; capacity:number; members:number[]};
type ProfileRow = Pick<Profile,'bio'|'goals'|'expertise'|'office_hours'|'revision'> & {level:number|null; supervisor:number|null};
export function sampleLearning() {
  const levels:Level[] = [{id:1,name:'Core training',position:10,revision:1}];
  const cohorts:CohortRow[] = [{id:1,name:'Operations',level:1,capacity:12,supervisor:1,members:[6,9],revision:1}];
  return {nextId:2,levels,cohorts,profiles:{} as Record<number,ProfileRow>};
}
const person = (row:User):Person=>({id:row.id,name:row.display_name||row.username,department:row.department,
  job_title:row.job_title || '',active:row.is_active!==false});
const bounded = (value:unknown):value is number=>typeof value==='number' && Number.isInteger(value) && value>0 && value<=10000;
type Reply = (value:unknown,status?:number)=>Response;
type Scope = {
  data:DemoData; viewer:User; released:(course:Course)=>boolean; available:(exam:Exam,id:number)=>boolean;
  json:Reply; changed:Reply; error:(text:string,status?:number)=>Response;
};

function personalRecords(scope:Scope, target:User) {
  const {data,viewer,released,available} = scope, own = target.id===viewer.id;
  const result: Records = {person:person(target),courses:[],exams:[],calendar:[]};
  const exams = data.exams.filter(exam=>available(exam,target.id));
  const required = requiredByCourse(data.exams);
  const attempts = data.attempts.filter(a=>a.user_id===target.id);
  const scores:Record<number,number> = {};
  const linked = new Set<number>();
  for (const attempt of attempts) {
    if (attempt.status!=='graded' || attempt.score===null) continue;
    const exam = exams.find(row=>row.id===attempt.exam_id);
    if (!exam) continue;
    scores[exam.id] = Math.max(scores[exam.id] || 0,attempt.score);
    linked.add(exam.id);
    result.exams.push({exam_id:exam.id,title:exam.title,number:attempt.number,score:attempt.score,passed:attempt.passed,
      graded_at:null,submitted_at:attempt.submitted_at});
  }
  function addSession(kind:'session'|'teaching', course:Course, item:CourseSession) {
    if (!item.cancelled) result.calendar.push({kind,title:course.title,detail:item.title,starts_at:item.starts_at,
      ends_at:item.ends_at,time_zone:item.time_zone});
  }
  // Catalogue courses in the demonstration are authored by the first account.
  const owner = data.users[0], profile = data.learning.profiles[owner.id];
  const courses = data.courses.filter(released);
  for (const course of courses) {
    const access = (own ? viewer : target).access.courses;
    const assigned = access === 'own' && data.teams[course.id]?.members.some(m => m.user === target.id && m.active);
    if (course.delivery_mode === 'scheduled' && (assigned || target.id === owner.id && access !== 'none'))
      for (const session of course.sessions) addSession('teaching',course,session);
    const row = data.enrollments.find(item=>item.user_id===target.id && item.course===course.id && item.status==='approved');
    if (!row) continue;
    const session = course.sessions.find(item=>item.id===row.session?.id);
    if (session) addSession('session',course,session);
    const attached = exams.filter(exam=>exam.courses.includes(course.id)).map(exam=>exam.id);
    for (const id of attached) linked.add(id);
    const policy = data.gradePolicies?.[course.id]?.policy;
    const shown = policy?.visible && policy.exams.every(item=>attached.includes(item.id)) ? policy : null;
    const {score,grade,progress,qualification} = gradeRow(row,shown,[],scores,required.get(course.id),attempts);
    result.courses.push({id:course.id,title:course.title,progress,attendance:row.attendance || '',completed_at:row.completed_at,
      ...(qualification ? {qualification} : {}),
      score,grade,...(own && owner.is_active!==false ? {instructor:{name:person(owner).name,bio:profile?.bio || '',
        expertise:profile?.expertise || '',office_hours:profile?.office_hours || ''}} : {})});
  }
  for (const item of data.assignments.filter(row=>row.user_id===target.id && row.available)) {
    const source = item.kind==='exam' ? exams.find(row=>row.id===item.target_id) : courses.find(row=>row.id===item.target_id);
    if (item.kind==='exam') linked.add(item.target_id);
    if (source && item.due_at) result.calendar.push({kind:'due',title:source.title,starts_at:item.due_at,ends_at:null});
  }
  for (const exam of exams) {
    const start = exam.starts_at || exam.ends_at;
    if (start && linked.has(exam.id)) result.calendar.push({kind:'exam',title:exam.title,starts_at:start,
      ends_at:exam.starts_at ? exam.ends_at : null});
  }
  result.calendar.sort((a,b)=>Date.parse(a.starts_at)-Date.parse(b.starts_at));
  return result;
}

export function learningRequest(scope:Scope, method:string, path:string, query:URLSearchParams, body:Record<string,unknown>) {
  const {viewer,data,json,changed,error} = scope, admin = viewer.access.system_admin;
  const store = data.learning ??= sampleLearning();
  const [,kind,raw] = path.split('/'), id = Number(raw);
  const fail = ()=>error('Check the required fields.');
  const stale = ()=>error('This record changed. Close it and reopen it before saving.',409);
  const denied = ()=>error('Permission denied.',403);
  const missing = ()=>error('Not found.',404);
  const selected = (id:number|null)=>data.users.find(row=>row.id===id);
  const active = (id:unknown)=>data.users.some(row=>row.id===id && row.is_active!==false);
  const supervisor = (id:number|null)=>{const row=selected(id);return row ? person(row) : null;};
  const levels = store.levels.slice().sort((a,b)=>a.position-b.position);
  const tier = (id:unknown)=>levels.find(row=>row.id===id);
  const summary = (row:CohortRow)=>({id:row.id,name:row.name,level:tier(row.level)!,supervisor:supervisor(row.supervisor)});
  const group = (row:CohortRow,detail=false)=>({...summary(row),revision:row.revision,capacity:row.capacity,size:row.members.length,
    ...(detail ? {members:row.members.map(id=>selected(id)).filter((user):user is User=>!!user).map(person)} : {})});
  const reports = (user:User)=>user.id!==viewer.id && user.is_active!==false && !viewer.learner_view &&
    (store.profiles[user.id]?.supervisor===viewer.id || store.cohorts.some(row=>row.supervisor===viewer.id && row.members.includes(user.id)));
  if (kind==='team' && method==='GET') {
    const queryText = (query.get('search') || '').trim().toLowerCase();
    const rows = data.users.filter(reports).map(person).filter(row=>
      [row.name,row.department].some(value=>value.toLowerCase().includes(queryText))).sort((a,b)=>a.name.localeCompare(b.name));
    const size = Math.max(1,Math.min(100,Number(query.get('page_size')) || 25));
    const page = Math.max(1,Math.min(Math.ceil(rows.length/size),Number(query.get('page')) || 1));
    return json({results:rows.slice((page-1)*size,page*size),total:rows.length,page,page_size:size});
  }
  if (kind==='profiles' || kind==='records') {
    const target = selected(id), own = viewer.id===id;
    if (method==='PATCH' && !admin && (!own || 'supervisor' in body || 'level' in body)) return denied();
    if (!target || !admin && !own && !reports(target)) return missing();
    if (kind==='records') return method==='GET' ? json(personalRecords(scope,target)) : fail();
    const record:ProfileRow = store.profiles[id] || {revision:0,bio:'',goals:'',expertise:'',office_hours:'',level:null,supervisor:null};
    const profile = (row:ProfileRow)=>({...row,person:person(target),level:tier(row.level) || null,
      supervisor:admin || own || row.supervisor===viewer.id ? supervisor(row.supervisor) : null,
      cohorts:store.cohorts.filter(c=>c.members.includes(id) && (admin || own || c.supervisor===viewer.id)).map(summary)});
    if (method==='GET') return json(profile(record));
    if (method!=='PATCH' || Object.keys(body).length<2) return fail();
    if (body.revision!==record.revision) return stale();
    const next = {...record,revision:record.revision+1};
    for (const [key,value] of Object.entries(body)) {
      if (key==='level' || key==='supervisor') {
        if (value!==null && (typeof value!=='number' || (key==='level' ? !tier(value) : value===id || !active(value)))) return fail();
        next[key] = value;
      } else if (key==='bio' || key==='goals' || key==='expertise' || key==='office_hours') {
        if (typeof value!=='string' || value.trim().length>(key==='office_hours' ? 300 : key==='expertise' ? 500 : 1000)) return fail();
        next[key] = value.trim();
      } else if (key!=='revision') return fail();
    }
    store.profiles[id] = next;
    return changed(profile(next));
  }
  if (!admin) return denied();
  if (kind==='structure' && method==='GET') return json({levels,cohorts:store.cohorts.map(row=>group(row))
    .sort((a,b)=>a.level.position-b.level.position || a.name.localeCompare(b.name))});
  const isLevel = kind==='levels';
  if (!isLevel && kind!=='cohorts') return missing();
  const current = isLevel ? tier(id) : store.cohorts.find(row=>row.id===id);
  if (raw && !current) return missing();
  if (current && method==='GET') return json('position' in current ? current : group(current,true));
  if (current && current.revision!==body.revision) return stale();
  if (current && method==='DELETE') {
    if (Object.keys(body).length!==1) return fail();
    if (isLevel) {
      if (store.cohorts.some(row=>row.level===id) || Object.values(store.profiles).some(row=>row.level===id))
        return error('Reassign everyone and all cohorts before deleting this level.',409);
      store.levels = levels.filter(row=>row.id!==id);
    } else store.cohorts = store.cohorts.filter(row=>row.id!==id);
    return changed({ok:true});
  }
  if (method!==(raw ? 'PUT' : 'POST')) return fail();
  const allowed = isLevel ? ['name','position'] : ['name','capacity','members','supervisor','level'];
  if (raw) allowed.push('revision');
  if (Object.keys(body).some(key=>!allowed.includes(key)) || typeof body.name!=='string') return fail();
  const name = body.name.trim();
  if (!name || name.length>100) return fail();
  const existing = isLevel ? levels : store.cohorts;
  if (existing.some(row=>row.id!==id && row.name.toLowerCase()===name.toLowerCase()) ||
      isLevel && levels.some(row=>row.id!==id && row.position===body.position)) return error('Use a unique name and level number.');
  const base = {id:current?.id ?? store.nextId,name,revision:(current?.revision || 0)+1};
  if (isLevel) {
    if (!bounded(body.position)) return fail();
    const row = {...base,position:body.position};
    store.levels = [...levels.filter(item=>item.id!==id),row];
    if (!current) store.nextId++;
    return changed(row,current ? 200 : 201);
  }
  const {capacity,level,members,supervisor:lead} = body;
  if (!bounded(capacity) || typeof level!=='number' || !tier(level) || !Array.isArray(members)
    || lead!==null && (typeof lead!=='number' || !active(lead))) return fail();
  if (members.length>capacity) return error('Increase capacity or remove people before saving.');
  if (new Set(members).size!==members.length || members.includes(lead) || !members.every(active))
    return error('Choose distinct active members and a separate supervisor.');
  const row = {...base,capacity,level,members:[...members],supervisor:lead};
  store.cohorts = [...store.cohorts.filter(item=>item.id!==id),row];
  if (!current) store.nextId++;
  return changed(group(row,true),current ? 200 : 201);
}
