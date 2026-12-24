import { removeTraining } from './lifecycle.ts';
import {learningRequest} from './learning.ts';
import {lessonId,lessonRequest,lessonSections,sampleClip,updateProgress} from './lessons.ts';
import finals from './showcase/finals.json' with {type:'json'};
import { catalogue as showcase } from './showcase/library.ts';
import type Curriculum from '../../shared/curriculum/TW.json';
import {trainingLinkOptions,quizLinkOptions,timingOptions,materialIsVideo} from '../src/materialSettings.ts';
import { afterStudy, courseSections, gradeCsv, reportCsv, gradeRow, normalizePolicy, qualification, requiredByCourse } from './courseGrades.ts';
import { availableQuestions, markPreview, recordAnswers } from './paperAnswers.ts';
import { questionPoints, scoreAttempt, validPoints } from './grading.ts';
import { applyRegrade, prepareRegrade, selectPapers, variants, type DemoRegrade } from './regrading.ts';
export { questionPoints, scoreAttempt } from './grading.ts';
import { planPaper } from './questionPools.ts';
import { importParticipants } from './participantImport.ts';
import { missingRequirement, registrationWindow, saveCourse } from './admission.ts';
import {materialPdf} from './materialPdf.ts';
import type {Material, MaterialTiming, LinkMaterials} from '../src/types.ts';
import type { Attempt, Course, GeneralInvitation, Question, ResultsPage } from '../src/types.ts';
import type { EnrollmentRow } from '../src/simpleTraining.ts';
import type { DemoAttempt, DemoEnrollment } from './data.ts';
import { access, createData, newDemoExam, relative } from './data.ts';
import { optionKeys } from '../src/options.ts';
import type { DemoState } from './state.ts';
import { community } from './community.ts';
export const notSaved = 'This demo does not save this change.';
export const notAvailable = 'Not available in this demo.';
// This is the router's actual dispatch table, also checked against frontend call sites.
const reads = [
  'dashboard/costs/',
  'courses/inbox/', 'courses/:id/discussion/', 'courses/:id/announcements/',
  'learning/structure/', 'learning/team/', 'learning/records/:id/', 'learning/profiles/:id/',
  'learning/levels/:id/', 'learning/cohorts/:id/',
  'exams/:id/marks/regrades/', 'exams/:id/marks/regrades/:record/',
  'courses/:id/lessons/', 'courses/:id/lessons/:lesson/statistics/',
  'courses/:id/scorm-sessions/',
  'courses/teaching/', 'courses/:id/teaching-options/', 'courses/:id/teaching-team/', 'courses/:id/grades/',
  'settings/curriculum/',
  'auth/session/', 'auth/profile/', 'courses/', 'courses/prerequisite-options/', 'courses/mine/', 'courses/:id/', 'courses/:id/training/',
  'courses/:id/enrollments/', 'courses/:id/sessions/', 'courses/:id/sessions/:session/attendance/',
  'courses/:id/assessments/', 'courses/:id/materials/', 'courses/:id/deletion-preview/',
  'exams/:id/practice/', 'exams/', 'exams/:id/', 'exams/link-options/', 'exams/audience-options/', 'exams/:id/insights/',
  'exams/:id/monitor/', 'exams/:id/previews/', 'exams/:id/budget/', 'exams/:id/deletion-preview/',
  'exams/:id/marks/imports/', 'attempts/:id/', 'attempts/:id/inspection/',
  'attempts/:id/extensions/', 'attempts/:id/reopenings/', 'results/', 'results/:id/review/',
  'assignments/', 'users/', 'users/:id/', 'groups/', 'groups/:id/', 'groups/:id/members/',
  'groups/entra-search/', 'question-bank/', 'question-bank/:id/', 'dashboard/', 'administration/', 'settings/',
  'directory/status/', 'email/', 'audit/', 'readiness/', 'invitations/', 'general-invitations/',
  'courses/:id/materials/:material/download/', 'courses/:id/links/', 'guest/training/', 'guest/materials/:id/view/', 'guest/materials/:id/download/', 'courses/:id/materials/:material/view/', 'guest/exam/', 'previews/:id/', 'previews/:id/heartbeat/', 'previews/:id/review/',
  'courses/:id/materials/:material/view-status/', 'guest/materials/:id/view-status/',
  'attempts/:id/reopenings/:record/', 'exams/:id/marks/imports/:record/',
];
const writes = [
  'dashboard/costs/', 'dashboard/costs/:id/',
  'courses/inbox/', 'courses/:id/discussion/', 'courses/:id/announcements/',
  'learning/levels/', 'learning/levels/:id/', 'learning/cohorts/', 'learning/cohorts/:id/', 'learning/profiles/:id/',
  'exams/:id/marks/regrades/', 'exams/:id/marks/regrades/:record/',
  'courses/:id/grades/',
  'courses/:id/lessons/', 'courses/:id/lessons/:lesson/activity/',
  'courses/:id/teaching-team/', 'courses/', 'users/import/',
  'courses/:id/scorm-sessions/',
  'settings/curriculum/',
  'courses/:id/materials/uploads/', 'courses/:id/materials/uploads/part/',
  'courses/:id/links/', 'courses/:id/links/:link/revoke/', 'courses/:id/materials/', 'courses/:id/materials/:material/', 'guest/training/exchange/', 'guest/training/quiz/', 'guest/email/request/', 'guest/email/verify/',
  'question-bank/', 'question-bank/:id/', 'question-bank/:id/check/',
  'exams/:id/budget/', 'exams/:id/practice/', 'courses/:id/duplicate/', 'exams/', 'exams/:id/', 'exams/:id/duplicate/', 'general-invitations/', 'general-invitations/:id/revoke/',
  'auth/profile/', 'auth/learner-view/', 'auth/profile/email/request/', 'auth/profile/email/verify/',
  'auth/login/', 'auth/logout/', 'guest/exam/', 'guest/end/', 'courses/:id/', 'courses/:id/assessments/', 'courses/:id/enroll/', 'courses/:id/cancel-registration/',
  'courses/:id/enrollments/:enrollment/review/', 'courses/:id/roster/', 'courses/:id/complete/',
  'courses/:id/sessions/:session/attendance/', 'scorm/:id/commit/', 'exams/:id/start/', 'attempts/:id/',
  'courses/:id/sessions/:session/', 'settings/:section/',
  'exams/:id/previews/', 'previews/:id/', 'previews/:id/review/',
];
const postReads = ['registration/lookup/', 'trainings/check-people/', 'courses/:id/content/', 'courses/:id/registration-link/', 'attempts/:id/heartbeat/', 'scorm/:id/launch/', 'guest/exchange/', 'assignments/group-preview/'];
const unavailable = [
  'grading/jobs/',
  'exams/:id/seb/', 'exams/:id/seb/download/',
  'question-attachments/', 'question-attachments/:key/', 'exams/:id/submissions/',
  'answer-upload/', 'attempts/:id/questions/:qid/attachments/:key/',
  'attempts/:id/questions/:qid/phone/', 'attempts/:id/questions/:qid/answer/',
  'attempts/:id/reopenings/:record/questions/:qid/answer/', 'results/:id/questions/:qid/answer/',
  'auth/register/',
  'attempts/:id/code/:question/', 'previews/:id/code/:question/',
  'courses/:id/portable/',
  'question-bank/exchange/',
  'results-folder/', 'results-folder/test/', 'results-folder/rules/',
  'results-folder/rules/:id/', 'results-folder/rules/:id/write/',
  'exam-exports/', 'exams/:id/versions/', 'courses/:id/versions/',
  'courses/:id/source/', 'courses/:id/sessions/:session/export/',
  'results/export/', 'assignments/export/', 'trainings/people-template/', 'exams/:id/marks/template/',
  // No fixture has a question figure; its only creation path is an explicit upload.
  'question-figures/:id/', 'auth/entra/', 'auth/google/start/',
];
const unsaved = [
  'courses/restore/',
  'auth/password/', 'auth/email/request/', 'auth/email/verify/', 'trainings/',
  'courses/:id/cancel-training/', 'courses/:id/upload/',
  'courses/:id/materials/:material/',
  'assignments/:id/cancel/', 'users/import-preview/',
  'groups/:id/matching-members/', 'groups/:id/remove-members/', 'groups/entra-create/',
  'groups/:id/entra-sync/', 'groups/:id/entra-link/', 'groups/:id/entra-unlink/',
  'question-figures/', 'documents/convert/',
  'directory/run/', 'email/test/', 'email/:id/retry/', 'email/:id/cancel/',
  'invitations/issue/', 'invitations/bulk/', 'invitations/:id/revoke/',
  'guest/email/request/', 'guest/email/verify/',
];
export const routes = [...new Set([...reads, ...writes, ...postReads, ...unavailable, ...unsaved])].map(pattern => ({
  pattern, read: reads.includes(pattern), write: writes.includes(pattern), postRead: postReads.includes(pattern), unavailable: unavailable.includes(pattern),
}));
export function matchRoute(path: string) {
  const parts = path.split('?')[0].replace(/^\/+/, '').split('/');
  // Literal routes (mine, export, link-options) win over parameter routes.
  return routes.filter(route => {
    const expected = route.pattern.split('/');
    return expected.length === parts.length && expected.every((part, i) => part.startsWith(':') ? !!parts[i] : part === parts[i]);
  }).sort((a, b) => a.pattern.split(':').length - b.pattern.split(':').length)[0];
}
export function paginate<T>(rows: T[], query: URLSearchParams, defaultSize = 10) {
  const size = Math.max(1, Math.min(100, Number(query.get('page_size')) || defaultSize));
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const page = Math.max(1, Math.min(pages, Number(query.get('page')) || 1));
  return { results: rows.slice((page - 1) * size, page * size), count: rows.length, total: rows.length, page, pages, page_size: size };
}
export function summary(attempts: DemoAttempt[]): ResultsPage['summary'] {
  const graded = attempts.filter(a => a.status === 'graded'), passed = graded.filter(a => a.passed).length;
  return {
    total: attempts.length, graded: graded.length, pending: attempts.filter(a => a.status === 'pending_review').length, in_progress: attempts.filter(a => a.status === 'in_progress').length, passed, average_score: graded.length ? Math.round(graded.reduce((sum, a) => sum + (a.score || 0), 0) / graded.length) : null, pass_rate: graded.length ? Math.round(passed / graded.length * 100) : null, participants: new Set(attempts.map(a => a.user_id)).size
  };
}
type Body = Record<string, unknown>;
export function createRouter(state: DemoState, options: {
  curriculum?: Partial<Record<'TW' | 'US',typeof Curriculum>>;
  appPath?: (path: string) => string;
  t?: (key: string) => string;
  now?: () => number;
  origin?: string;
} = {}) {
  const appPath = options.appPath || (path => path), t = options.t || (key => key), now = options.now || Date.now;
  // Translate authored fields only; identifiers, status codes, URLs and answers remain stable.
  const fields = new Set([
    'title', 'module', 'question', 'choices', 'exam_title', 'explanation', 'description', 'text', 'category', 'department', 'user__department', 'departments', 'name', 'location', 'notes', 'options', 'grading_guide', 'course__title', 'detail'
  ]);
  function localize(value: unknown, key = ''): unknown {
    if (key === 'question_pools') return value;
    if (key === 'items' && Array.isArray(value) && value[0]?.lessons) return value;
    if (typeof value === 'string')
      return fields.has(key) ? t(value) : value;
    if (Array.isArray(value))
      return value.map(v => localize(v, key));
    if (value && typeof value === 'object')
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, k === 'name' && 'job_title' in value ? v : localize(v, k)]));
    return value;
  }
  const json = (value: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(localize(value)), { status, headers: { 'Content-Type': 'application/json' } });
  const error = (message: string, status = 400) => json({ detail: message }, status);
  const changed = (value: unknown, status = 200) => { state.save(); return json(value, status); };
  const current = () => {
    const account = state.data.users.find(u => u.id === state.data.userId);
    if (!account) return;
    const can_switch_view = account.access.people;
    const learner_view = can_switch_view && account.id === state.data.learnerViewUser;
    return {...account, can_switch_view, learner_view, can_edit_name:true, can_change_email:false,
      time_zone:account.time_zone || '', ...(learner_view ? {access:access(false), is_staff:false} : {})};
  };
  const manager = () => current()?.access.courses === 'all';
  const ownRows = (id: number) => state.data.enrollments.filter(e => e.course === id);
  const grants = new Map<number, {code: string; expires: number}>();
  const registrationKeys = () => state.data.registrationKeys ??= {7: 'demo-forklift-link'};
  const released = (course: Course) => course.published && (!course.release_at || Date.parse(course.release_at) <= now());
  function visible(course: Course) {
    return manager() || released(course) && (!course.hidden || ownRows(course.id).some(row => row.user_id === state.data.userId) ||
      state.data.assignments.some(a => a.kind === 'course' && a.target_id === course.id && a.user_id === state.data.userId));
  }
  function invited(course: Course) {
    const grant = grants.get(course.id);
    return released(course) && grant && grant.expires > now() && registrationKeys()[course.id] === grant.code;
  }
  let guestSession = true;
  const runs = new Map<string, string>();
  const uploads = new Map<string, {course:number; filename:string; size:number; offset:number; parts:Blob[]}>();
  const videos = new Map<number, Blob>();
  const ownAttempt = (a: DemoAttempt) => manager() || a.user_id === state.data.userId || guestSession && a.user_id === -3;
  function findPerson(raw: string) {
    const needle = raw.trim().toLowerCase();
    if (!needle)
      return undefined;
    return state.data.users.find(u => String(u.id) === raw.trim() || [u.username, u.email, u.employee_id, u.display_name].some(v => (v || '').trim().toLowerCase() === needle));
  }
  function enrollmentView(row: DemoEnrollment): EnrollmentRow & { course: number } {
    const quizzes = state.data.exams.filter(e => e.published && e.courses.includes(row.course));
    let quiz: EnrollmentRow['quiz'] = null;
    if (quizzes.length) {
      const graded = state.data.attempts.filter(a => a.user_id === row.user_id && a.status === 'graded' &&
        quizzes.some(q => q.id === a.exam_id && (!q.requiredCourse || afterStudy(a,row.completed_at))));
      if (!graded.length)
        quiz = 'not_started';
      else if (quizzes.every(q => graded.some(a => a.exam_id === q.id && a.passed)))
        quiz = 'passed';
      else
        quiz = 'not_passed';
    }
    const course = state.data.courses.find(c => c.id === row.course);
    if (course?.venue === 'onsite') {
      const session = course.sessions.find(s => s.id === row.session?.id);
      const completed = row.status === 'approved' && !!session && !session.cancelled && Date.parse(session.ends_at) <= now() && (row.attendance ?? '') !== 'absent';
      return {...row, quiz, progress: completed ? 100 : 0, completed_at: completed ? row.completed_at || session!.ends_at : null};
    }
    return { ...row, quiz };
  }
  const early = (course: number, exam: number) => state.data.earlyQuizzes.includes(`${course}:${exam}`);
  const requirementLocked = (exam: number) => state.data.attempts.some(a => a.exam_id === exam) ||
    state.data.generalInvitations.some(link => link.exam === exam);
  const completion = (course: number, person = state.data.userId) => state.data.enrollments.find(row =>
    row.course === course && row.user_id === person && row.status === 'approved')?.completed_at;
  // Admission and timing must use the same registration. An unfinished
  // self-paced course cannot shorten a different link's session wait.
  function examAccess(exam: typeof state.data.exams[number], person=state.data.userId) {
    const denied = {available:false, opens:null};
    const immediate = {available:true, opens:exam.starts_at};
    const user = state.data.users.find(u => u.id === person);
    if (!exam.published || !user || user.is_active === false) return denied;
    if (exam.requiredCourse !== undefined) {
      const course = state.data.courses.find(c => c.id === exam.requiredCourse);
      return course && course.delivery_mode === 'self_paced' && released(course) && exam.audience === 'course' &&
        exam.courses.length === 1 && exam.courses[0] === course.id && completion(course.id,person) ? immediate : denied;
    }
    if (state.data.assignments.some(a => a.kind === 'exam' && a.user_id === person &&
        a.target_id === exam.id && a.available)) return immediate;
    if (exam.audience === 'all'
        || (exam.audience === 'employees' && user.employment === 'employee')
        || (exam.audience === 'contractors' && user.employment === 'contractor')
        || (exam.audience === 'people' && exam.allowed_users?.includes(user.id))
        || (exam.audience === 'departments' && user.department && exam.allowed_departments?.includes(user.department))
        || (exam.audience === 'groups' && state.data.groups.some(g =>
          exam.allowed_groups?.includes(g.id) && g.members.includes(user.id)))) return immediate;
    if (exam.audience === 'invitation') return denied;
    let first: string | null = null;
    for (const row of state.data.enrollments) {
      if (row.user_id !== person || row.status !== 'approved' || !exam.courses.includes(row.course)) continue;
      const course = state.data.courses.find(c => c.id === row.course);
      if (!course || !released(course)) continue;
      if (exam.completionCourses?.includes(row.course) && !row.completed_at) continue;
      if (course.delivery_mode !== 'scheduled') return immediate;
      const session = course.sessions.find(s => s.id === row.session?.id);
      if (!session || session.cancelled || row.attendance === 'absent') continue;
      if (early(row.course,exam.id)) return immediate;
      if (!first || Date.parse(session.ends_at) < Date.parse(first)) first = session.ends_at;
    }
    if (!first) return denied;
    return {available:true, opens:exam.starts_at && Date.parse(exam.starts_at) > Date.parse(first) ? exam.starts_at : first};
  }
  function examView(exam: typeof state.data.exams[number]) {
    return examViewForAttempts(exam, state.data.attempts.filter(a => a.exam_id === exam.id && a.user_id === state.data.userId));
  }
  function examViewForAttempts(exam: typeof state.data.exams[number], attempts: DemoAttempt[], guest = false) {
    for (const attempt of attempts) if (attempt.style === 'standard' && attempt.status === 'in_progress' &&
      ((attempt.deadline && Date.parse(attempt.deadline) <= now()) || (!attempt.deadline && exam.ends_at && Date.parse(exam.ends_at) <= now()))) {
      scoreAttempt(attempt); attempt.submitted_at = relative(now(), 0); attempt.review_available = true; state.save();
    }
    const submitted = attempts.filter(a => a.status !== 'in_progress' || (a.reopen_count || 0) > 0 || a.style === 'standard');
    // Retain the whole attempt budget when study restarts. Only qualification evidence resets.
    const completed = exam.requiredCourse === undefined ? null : completion(exam.requiredCourse);
    const evidence = exam.requiredCourse === undefined ? submitted : submitted.filter(a => afterStudy(a,completed));
    const last = evidence.filter(a => a.status !== 'in_progress').at(-1);
    const can_manage = !guest && !!current()?.access.exams && current()?.access.exams !== 'none';
    const {available:available_to_me, opens} = examAccess(exam);
    const starts_at = can_manage ? exam.starts_at : opens;
    const unsubmitted = attempts.some(a => a.status === 'in_progress' && !(a.reopen_count || 0) && a.style !== 'standard');
    const latest = [...submitted].sort((a, b) => b.number - a.number)[0];
    const retry = unsubmitted ? null : latest && exam.retry_interval_minutes > 0
      ? new Date(Date.parse(latest.started_at) + exam.retry_interval_minutes * 60000).toISOString()
      : exam.next_attempt_at;
    const ownerId = attempts[0]?.user_id ?? (guest ? -3 : state.data.userId);
    const budget = state.data.budgets[exam.id + '/' + ownerId];
    const limit = budget?.limit ?? exam.max_attempts;
    const grant = budget?.extra;
    const extra = grant && grant.used === submitted.length && submitted.length >= limit && Date.parse(grant.end) > now()
      ? grant : undefined;
    const extraOpens = extra && Date.parse(extra.start) > now() ? extra.start : null;
    const effective = extra && !extraOpens ? submitted.length + 1 : limit;
    const candidates = [opens, retry, extraOpens].filter((time): time is string => !!time && Date.parse(time) > now());
    const next_attempt_at = candidates.sort((a, b) => Date.parse(b) - Date.parse(a))[0] || null;
    const course_links = exam.courses.map(cid => state.data.courses.find(c => c.id === cid))
      .filter((c): c is Course => !!c && visible(c)).map(c => ({ id: c.id, title: c.title,
        ...(exam.requiredCourse === c.id ? {can_remove:false,release:'required' as const} : {}) }));
    const {questions, question_pools, allowed_users, allowed_groups, allowed_departments, ...summary} = exam;
    return {
      ...(can_manage ? exam : summary),
      extra_expires_at: extra?.end ?? null, effective_attempt_limit: effective,
      next_round_at: extraOpens || exam.next_round_at,
      practice_count: state.data.practice[exam.id]?.questions.length || 0,
      practice_items: can_manage ? state.data.practice[exam.id]?.questions.map(({id,description}) => ({id,description})) : undefined,
      courses: course_links.map(c => c.id), course_links, available_to_me, starts_at, next_attempt_at, can_manage, can_view_results: !guest && manager(), active_attempt_id: attempts.find(a => a.status === 'in_progress' && ((a.reopen_count || 0) > 0 || a.style === 'standard') && (!a.deadline || Date.parse(a.deadline||'') > now()))?.id || null, attempts_used: submitted.length, attempts_remaining: Math.max(0, effective - submitted.length), round_attempts_used: submitted.length, has_passed: evidence.some(a => a.status === 'graded' && a.passed === true), last_result: last ? { id: last.id, status: last.status, score: last.status === 'graded' ? last.score : null, passed: last.status === 'graded' ? last.passed : null } : null, server_time: relative(now(), 0)
    };
  }
  function copyExam(source: typeof state.data.exams[number], course?: Course) {
    const { exams } = state.data;
    let questionId = Math.max(0, ...exams.flatMap(e => e.questions?.map(q => q.id || 0) || []));
    const copy = structuredClone(source);
    copy.id = Math.max(...exams.map(e => e.id)) + 1;
    copy.title = ('Copy of ' + source.title).slice(0, 200);
    copy.published = false;
    delete copy.completionCourses;
    if (course && source.requiredCourse !== undefined) copy.requiredCourse = course.id;
    else delete copy.requiredCourse;
    copy.courses = course ? [course.id] : [];
    copy.course_links = course ? [{id: course.id, title: course.title, can_remove: true}] : [];
    copy.next_attempt_at = copy.next_round_at = copy.assignment_due_at = copy.last_result = copy.active_attempt_id = null;
    copy.attempts_used = copy.round_attempts_used = 0;
    copy.attempts_remaining = copy.effective_attempt_limit = copy.max_attempts;
    copy.round_number = 1;
    copy.round_awaiting_grading = copy.has_passed = false;
    for (const q of copy.questions || []) q.id = ++questionId;
    const exercises = state.data.practice[source.id];
    if (exercises) state.data.practice[copy.id] = {questions:structuredClone(exercises.questions), progress:{}};
    exams.push(copy);
    return copy;
  }
  function courseView(course: Course) {
    const lessons_state=manager()?'open':materialState(course,course.content_timing);
    const rows = ownRows(course.id), rawEnrollment = rows.find(e => e.user_id === state.data.userId) || null, enrollment = rawEnrollment ? enrollmentView(rawEnrollment) : null;
    const held = enrollment && ['approved', 'pending'].includes(enrollment.status);
    const prior = state.data.courses.find(c => c.id === course.prerequisite && visible(c));
    const window = manager() ? null : registrationWindow(course, now());
    const enrollment_block = held || manager() ? null : window || missingRequirement(state.data, course, state.data.userId);
    const restricted = course.requires_approval || course.hidden || course.prerequisite || course.enrollment_opens_at || course.enrollment_closes_at;
    const sessions = course.sessions.map(s => {
      const reserved = rows.filter(e => e.session?.id === s.id && ['approved', 'pending'].includes(e.status)).length;
      return {
        ...s, reserved, remaining: Math.max(0, s.capacity - reserved), state: s.cancelled ? 'cancelled' : Date.parse(s.ends_at) < now() ? 'ended' : Date.parse(s.starts_at) <= now() ? 'in_progress'
          : window === 'closed' ? 'closed' : window === 'early' ? 'upcoming' : reserved >= s.capacity ? 'full' : 'open'
      };
    });
    const can_learn = course.venue !== 'onsite' && (manager() || released(course) &&
      (course.delivery_mode === 'self_paced' ? (enrollment ? enrollment.status === 'approved' : !restricted)
        : enrollment?.status === 'approved' && sessions.some(s => s.id === enrollment.session?.id && s.state === 'in_progress')));
    return {
      ...course, enrollment_block, prerequisite: prior?.id ?? null, prerequisite_title: prior?.title,
      can_duplicate: state.data.options.duplicate && manager(), lessons_state, blocks:lessons_state==='open' && can_learn ?course.blocks:[],package:lessons_state==='open' && can_learn ?course.package:null, sessions, enrollment, can_manage: manager(), can_learn, progress: enrollment ? enrollment.progress : null, progress_known: enrollment ? enrollment.progress_known !== false : true, enrolled_count: rows.filter(e => e.status === 'approved').length, server_time: relative(now(), 0), assessments: state.data.exams.filter(e => e.courses.includes(course.id)).map(e => {
        const ev = examView(e);
        const window_state = ev.starts_at && Date.parse(ev.starts_at) > now() ? 'upcoming' : ev.ends_at && Date.parse(ev.ends_at) <= now() ? 'closed' : 'open';
        const afterCompletion = e.completionCourses?.includes(course.id);
        const required = e.requiredCourse === course.id;
        return { ...ev, allow_before_session_end: early(course.id, e.id), gateable: e.audience === 'course' && course.delivery_mode === 'scheduled',
          gated: e.audience === 'course' && (required || afterCompletion || course.delivery_mode === 'scheduled' && !early(course.id, e.id)),
          release: required ? 'required' : afterCompletion ? 'after_completion' : course.delivery_mode === 'scheduled' ? 'after_session' : 'immediate',
          window_state, other_courses: Math.max(0, e.courses.length - 1) };
      }).filter(e => manager() || e.available_to_me ||
        e.published && e.release === 'required' && enrollment?.status === 'approved' && released(course))
    };
  }
  function counts(rows: DemoEnrollment[]) {
    const approved = rows.filter(r => r.status === 'approved');
    return {
      all: rows.length, registered: approved.length, pending: rows.filter(r => r.status === 'pending').length, attended: approved.filter(r => r.effective_attendance === 'present').length, absent: approved.filter(r => r.effective_attendance === 'absent').length, cancelled: rows.filter(r => r.status === 'cancelled').length
    };
  }
  function people(query: URLSearchParams, ids?: number[]) {
    const search = (query.get('search') || '').trim().toLowerCase();
    const selected = query.get('ids')?.split(',').map(Number);
    const status = query.get('status');
    const signedIn = query.get('signed_in');
    const rows = state.data.users.filter(u =>
      (!ids || ids.includes(u.id)) && (!selected || selected.includes(u.id)) &&
      (!search || [u.display_name, u.username, u.email, u.employee_id, u.department, t(u.department)].join(' ').toLowerCase().includes(search)) &&
      (!query.get('department') || u.department === query.get('department') || t(u.department) === query.get('department')) &&
      (!query.get('role') || query.get('role') === 'all' || u.role === query.get('role')) &&
      (status === 'active' ? u.is_active !== false : !['inactive','disabled'].includes(status || '') || u.is_active === false) &&
      (!query.get('group') || !!state.data.groups.find(g => g.id === Number(query.get('group')))?.members.includes(u.id)) &&
      (signedIn === 'yes' ? u.has_signed_in : signedIn !== 'no' || !u.has_signed_in));
    const page = paginate(rows, query, 50);
    return { ...page, people: page.results, departments: state.data.departments };
  }
  function register(course: Course, userId: number, sessionId: number | null, approved = false) {
    let row = ownRows(course.id).find(e => e.user_id === userId);
    const user = state.data.users.find(u => u.id === userId)!;
    if (!row) {
      row = {
        id: Math.max(0, ...state.data.enrollments.map(e => e.id)) + 1, course: course.id, user_id: userId, person: user.display_name, username: user.username, department: user.department, active: true, status: 'approved', revision: 0, session: null, request_note: '', requested_at: relative(now(), 0), review_note: '', reviewed_at: null, progress: 0, progress_known: true, completed_at: null, attendance: '', effective_attendance: '', attended_at: null, attendance_marked_at: null
      };
      state.data.enrollments.push(row);
    }
    const same = row.session?.id === sessionId && ['approved', 'pending'].includes(row.status);
    row.session = course.sessions.find(s => s.id === sessionId) || null;
    if (!same || approved) {
      row.status = approved || !course.requires_approval || manager() ? 'approved' : 'pending';
      row.revision++;
    }
    return row;
  }
  function drawAttempt(exam: typeof state.data.exams[number], owner: {id:number;display_name:string},
      deadline: number, id: string, number: number, active?: DemoAttempt): DemoAttempt | string {
    const plan = planPaper(exam);
    if (typeof plan === 'string') return plan;
    if (!plan.count) return 'This exam has no questions yet.';
    const questions = plan.draw();
    return {
      id, user_id: owner.id, exam_id: exam.id, title: exam.title, person: owner.display_name,
      style: exam.style ?? 'internal', number, status: 'in_progress', reopen_count: 0,
      deadline: Number.isFinite(deadline) ? new Date(deadline).toISOString() : null, started_at: relative(now(), 0), submitted_at: null,
      server_time: relative(now(), 0), extra_time_minutes: active?.extra_time_minutes || 0, answers: {}, questions, score: null, passed: null,
      pass_score: exam.pass_score, manual_grades: {}, allow_skip: exam.allow_skip, review_available: false, question_count: questions.length,
      answer_revision: active ? active.answer_revision + 1 : 0, grading_revision: 0, unlocked: 1,
    };
  }
  function submitAnswers(attempt: DemoAttempt, body: Body, method: string) {
    if (attempt.status === 'in_progress' && (method === 'PATCH' || method === 'POST')) {
      if (!Number.isInteger(body.answer_revision)) return error('Invalid answer revision.');
      if (body.answer_revision !== attempt.answer_revision)
        return json({code: 'answer_conflict', detail: 'This attempt was updated in another window. Reload saved answers before continuing.'}, 409);
      const issue = recordAnswers(attempt, 'answers' in body ? body.answers : attempt.answers, method === 'POST');
      if (issue === 'Answer every question before submitting this exam.') return json({code:'answers_required', detail:issue},400);
      if (issue) return error(issue);
      if (method === 'POST') { scoreAttempt(attempt); attempt.submitted_at = relative(now(), 0); attempt.review_available = true; }
      state.save();
    }
    return json(publicAttempt(attempt));
  }
  function startAttempt(exam: typeof state.data.exams[number], owner: {id: number; display_name: string}, guest = false): Response {
    if ((exam.requiredCourse !== undefined || exam.completionCourses?.length) && (guest || !examAccess(exam,owner.id).available))
      return error('You are not assigned to this exam.',403);
    const attempts = state.data.attempts.filter(a => a.exam_id === exam.id && a.user_id === owner.id);
    let active = attempts.find(a => a.status === 'in_progress');
    if (active && ((active.reopen_count || 0) > 0 || active.style === 'standard')) {
      if (!active.deadline || Date.parse(active.deadline) > now()) return json({...publicAttempt(active), run: ''});
      scoreAttempt(active); active.submitted_at = relative(now(), 0); state.save(); active = undefined;
    }
    const newStandard = exam.style === 'standard';
    const view = examViewForAttempts(exam, newStandard ? attempts.filter(a => a !== active) : attempts, guest);
    if (!exam.published || (!guest && !view.available_to_me)) return error('You are not assigned to this exam.', 403);
    const opens = guest ? exam.starts_at : examAccess(exam).opens;
    const closed = !!exam.ends_at && Date.parse(exam.ends_at) <= now();
    const extended = !newStandard && active?.deadline && Date.parse(active.deadline) > now();
    if ((opens && Date.parse(opens) > now()) || (closed && !extended)) return error('This exam is outside its availability window.', 403);
    if ((!active || newStandard) && !view.attempts_remaining) return error('No attempts remaining.', 403);
    if ((!active || newStandard) && view.next_attempt_at && Date.parse(view.next_attempt_at) > now()) return error('The waiting period has not ended.', 403);
    const deadline = closed && extended ? Date.parse(active!.deadline!) : Math.min(
      exam.duration_minutes === 0 ? Infinity : now() + (exam.duration_minutes + (active?.extra_time_minutes || 0)) * 60000,
      exam.ends_at ? Date.parse(exam.ends_at) : Infinity);
    const attempt = drawAttempt(exam, owner, deadline,
      active?.id || `demo-attempt-${state.data.attempts.length + 1}`,
      active?.number || Math.max(0, ...attempts.map(a => a.number)) + 1, active);
    if (typeof attempt === 'string') return error(attempt);
    if (active) Object.assign(active, attempt); else state.data.attempts.push(attempt);
    const run = attempt.style === 'standard' ? '' : crypto.randomUUID().replaceAll('-', '');
    runs.set(attempt.id, run);
    return changed({...publicAttempt(attempt), run});
  }
  function materialState(course: Course, timing: MaterialTiming = 'always', identity=state.data.userId) {
    if(timing==='always')return 'open';
    const attempts=state.data.attempts.filter(a=>a.user_id===identity&&state.data.exams.some(e=>e.id===a.exam_id&&e.courses.includes(course.id)));
    // A quiz that was started counts until it has a result: leaving an internal sitting does not end it. A left
    // sitting stops counting only when its time is over and the quiz has closed.
    type Sitting=typeof attempts[number];
    const live=(a:Sitting)=>!a.deadline||Date.parse(a.deadline)>now();
    const counted=(a:Sitting)=>a.style==='standard'||(a.reopen_count||0)>0;
    const closed=(a:Sitting)=>{const end=state.data.exams.find(e=>e.id===a.exam_id)?.ends_at;return !!end&&Date.parse(end)<=now();};
    const sitting=attempts.some(a=>a.status==='in_progress'&&(live(a)||!counted(a)&&!closed(a)));
    const taken=attempts.some(a=>a.status!=='in_progress'||counted(a)&&!live(a));
    const phase=sitting?'during':taken?'after':'before';
    if(timing==='before'&&phase==='before'||timing==='after'&&phase==='after'||timing==='outside'&&phase!=='during')return 'open';
    return timing==='after'?'later':timing==='outside'?'during':'closed';
  }
  function materialRows(course: Course, guest=false, override: LinkMaterials='set') {
    if(!guest&&!manager()&&!state.data.enrollments.some(e=>e.course===course.id&&e.user_id===state.data.userId&&e.status==='approved'))return [];
    return state.data.materials.filter(m=>m.course===course.id && (manager() || course.delivery_mode==='scheduled' ||
      state.data.lessons[course.id]?.some(l=>l.published && (l.video===m.id || l.resources.includes(m.id))))).sort((a,b)=>a.position-b.position).map(m=>{
      const status=!guest&&manager()?'open':materialState(course,override==='set'?m.timing:override,guest?-3:state.data.userId);
      const base=guest?`/api/guest/materials/${m.id}/`:`/api/courses/${course.id}/materials/${m.id}/`;
      return {...m,state:status,available:status==='open',training:guest?course.title:undefined,
        url:status==='open'?m.url:'',download_url:status==='open'&&(m.access!=='view'||!guest&&manager())?appPath(base+'download/'):'',
        ...(materialIsVideo(m)?{stream_url:status==='open'?m.stream_url:''}:{}),
        view_status_url:status==='open'&&(materialIsVideo(m)||/\.pdf$/i.test(m.filename))?appPath(base+'view-status/'):'',
        view_url:status==='open'&&!materialIsVideo(m)&&/\.pdf$/i.test(m.filename)&&(m.access==='view'||!guest&&manager())?appPath(base+'view/'):'',
      };
    }).filter(m=>m.state!=='closed');
  }
  function generalExam(row: GeneralInvitation) {
    const exam = state.data.exams.find(e => e.id === row.exam)!;
    const starts = [exam.starts_at, row.own_rules ? row.starts_at : null].filter((v): v is string => !!v);
    const ends = [exam.ends_at, row.own_rules ? row.ends_at : null].filter((v): v is string => !!v);
    return {...exam, ...(row.own_rules ? {max_attempts: row.max_attempts,
      attempt_reset_minutes: row.attempt_reset_minutes, retry_interval_minutes: row.retry_interval_minutes} : {}),
      starts_at: starts.sort((a,b) => Date.parse(b)-Date.parse(a))[0] || null,
      ends_at: ends.sort((a,b) => Date.parse(a)-Date.parse(b))[0] || null};
  }
  function generalClosed(row: GeneralInvitation) {
    const end = generalExam(row).ends_at;
    return row.revoked || !!end && Date.parse(end) <= now();
  }
  function guestInfo(exam: typeof state.data.exams[number]) {
    const general=state.data.generalInvitations.find(row=>row.id===state.data.guestGeneral);
    if(general) exam=generalExam(general);
    const view=examViewForAttempts(exam,state.data.attempts.filter(a=>a.exam_id===exam.id&&a.user_id===-3), true);
    const link=state.data.trainingLinks.find(l=>l.id===state.data.guestTrainingLink);
    return {...view,exam_id:exam.id,recipient:state.data.guestEmail||state.data.users[2].display_name,remaining:view.attempts_remaining,
      invitation_remaining:general?null:view.attempts_remaining,general:!!general,expires_at:general?exam.ends_at:link?.expires_at||relative(now(),30),training:!!link,materials:guestMaterials()};
  }
  function guestMaterials() {
    const d=state.data,link=d.trainingLinks.find(l=>l.id===d.guestTrainingLink);
    if(link&&!link.revoked&&Date.parse(link.expires_at)>now()&&d.guestVerified){const course=d.courses.find(c=>c.id===link.course)!;return materialRows(course,true,link.materials);}
    const general=d.generalInvitations.find(l=>l.id===d.guestGeneral);
    if(!general||generalClosed(general)||general.materials==='none'||!d.guestVerified)return [];
    return d.courses.filter(c=>d.exams.find(e=>e.id===general.exam)?.courses.includes(c.id)).flatMap(c=>materialRows(c,true,general.materials as LinkMaterials));
  }
  function trainingPayload() {
    const d=state.data,link=d.trainingLinks.find(l=>l.id===d.guestTrainingLink);
    if(!link||link.revoked||Date.parse(link.expires_at)<=now())return error('This invitation link is invalid.',403);
    const course=d.courses.find(c=>c.id===link.course)!;
    if(!d.guestVerified)return json({email_required:true,kind:'training',title:course.title});
    const status=materialState(course,link.materials==='set'?course.content_timing:link.materials,-3);
    return json({kind:'training',title:course.title,description:course.description,recipient:d.guestEmail,expires_at:link.expires_at,server_time:relative(now(),0),
      lessons:{state:!course.blocks.length&&!course.package?'none':status,blocks:status==='open'?course.blocks:[],interactive:!!course.package},
      materials:materialRows(course,true,link.materials),quizzes:d.exams.filter(e=>e.published&&!e.requiredCourse&&e.courses.includes(course.id)).map(guestInfo)});
  }
  return function route(method: string, path: string, query = new URLSearchParams(), body: Body = {}, headers = new Headers()): Response {
    method = method.toUpperCase();
    path = path.replace(/^\/+/, '');
    const route = matchRoute(path);
    if (!route) {
      console.warn('[demo] unhandled', method, path);
      return error('Not found.', 404);
    }
    const d = state.data, parts = path.split('/'), id = Number(parts[1]), key = route.pattern;
    const user = current() || (guestSession && parts[0] === 'attempts' ? d.users[2] : undefined);
    if (parts[0] === 'learning') {
      if (!user || user.is_active===false) return error('Sign in to continue.',403);
      return learningRequest({data:d,viewer:user,released,available:(exam,person) => examAccess(exam,person).available,json,changed,error},method,path,query,body);
    }
    if (key === 'auth/session/' && method === 'GET')
      return json({ user: user || null, entra_enabled: false, demo_mode: true, languages: ['en', 'zh-TW', 'es'], sign_in: { entra: false, google: false, password: true }, email_enabled: false, options: d.options });
    if (key === 'auth/login/' && method === 'POST') {
      const selected = findPerson(String(body.identifier || '')) || d.users[d.view === 'admin' ? 0 : d.view === 'teacher' ? 1 : 2];
      d.userId = selected.id;
      d.view = selected.id === 1 ? 'admin' : selected.id === 2 ? 'teacher' : 'learner';
      d.learnerViewUser = null;
      return changed({ user: current() });
    }
    if (key === 'auth/logout/' && method === 'POST') {
      grants.clear();
      d.learnerViewUser = null;
      d.userId = null;
      return changed({ ok: true });
    }
    if (key === 'auth/profile/email/request/' || key === 'auth/profile/email/verify/')
      return error('Email is off.', 403);
    if (key === 'auth/learner-view/' && method === 'POST') {
      if (!user?.can_switch_view) return error('Permission denied.', 403);
      if (Object.keys(body).length !== 1 || typeof body.active !== 'boolean') return error('Check the required fields.');
      d.learnerViewUser = body.active ? user.id : null;
      return changed({user:current()});
    }
    if (key === 'auth/profile/') {
      if (!user) return error('Sign in to continue.', 403);
      if (method === 'GET') return json({user});
      const fields = Object.keys(body);
      if (method !== 'PATCH' || !fields.length || fields.some(field => !['display_name','time_zone'].includes(field) || typeof body[field] !== 'string'))
        return error('Check the required fields.');
      const name = 'display_name' in body ? String(body.display_name).trim() : user.display_name;
      const zone = 'time_zone' in body ? String(body.time_zone).trim() : user.time_zone || '';
      if (!name || name.length > 100) return error('Check the required fields.');
      if (zone) {
        try { new Intl.DateTimeFormat('en', {timeZone:zone}); }
        catch { return error('Choose a valid time zone.'); }
      }
      const account = d.users.find(row => row.id === user.id)!;
      account.display_name = name;
      account.time_zone = zone;
      for (const rows of [d.enrollments, d.assignments, d.attempts])
        for (const row of rows) if (row.user_id === user.id) row.person = name;
      return changed({user:current()});
    }
    if (key === 'registration/lookup/' && method === 'POST') {
      const source = d.courses.find(c => released(c) && typeof body.key === 'string' && registrationKeys()[c.id] === body.key);
      if (!source) return error('Not found.', 404);
      if (source.hidden) grants.set(source.id, {code: String(body.key), expires: now() + 1_800_000});
      const course = courseView(source);
      const {id, title, description, category, cover, duration_minutes, delivery_mode, venue, requires_approval,
        enrollment_opens_at, enrollment_closes_at, enrollment_block} = course;
      return json({
        id, title, description, category, cover, duration_minutes, delivery_mode, venue, requires_approval,
        enrollment_opens_at, enrollment_closes_at, enrollment_block,
        sessions: course.sessions.filter(s => s.state !== 'ended').map(s => ({ ...s, seats_remain: s.remaining > 0, seats_left: s.remaining })), enrollment: course.enrollment ? { status: course.enrollment.status, session: course.enrollment.session?.id || null } : null
      });
    }
    // Demo verification accepts a six-digit code without sending mail.
    if(key==='guest/training/exchange/'&&method==='POST') {
      d.guestTrainingLink=String(body.token);d.guestVerified=false;d.guestGeneral='';d.guestEmail='';d.guestQuiz=0;guestSession=true;state.save();return trainingPayload();
    }
    if(key==='guest/training/')return trainingPayload();
    if(key==='guest/email/request/'&&method==='POST'){d.guestEmail=String(body.email||'');state.save();return json({ok:true});}
    if(key==='guest/email/verify/'&&method==='POST'){
      if(!/^\d{6}$/.test(String(body.code)))return error('Check the required fields.');
      const visitor=d.guestTrainingLink+':'+d.guestEmail.toLowerCase();
      const link=d.trainingLinks.find(l=>l.id===d.guestTrainingLink);
      if(link&&!d.trainingVisitors.includes(visitor)){d.trainingVisitors.push(visitor);link.participants++;}
      d.guestVerified=true;state.save();if(d.guestTrainingLink)return trainingPayload();
      return json(guestInfo(d.exams.find(e=>e.id===d.generalInvitations.find(l=>l.id===d.guestGeneral)?.exam)||d.exams[0]));
    }
    if(key==='guest/training/quiz/'&&method==='POST'){
      const link=d.trainingLinks.find(l=>l.id===d.guestTrainingLink),exam=d.exams.find(e=>e.id===Number(body.exam)&&e.courses.includes(link?.course||0));
      if(!link||link.revoked||!d.guestVerified||!exam||!exam.published||exam.requiredCourse)return error('Permission denied.',403);
      d.guestQuiz=exam.id;state.save();return json(guestInfo(exam));
    }
    if(key==='guest/end/'&&method==='POST'){guestSession=false;d.guestTrainingLink='';d.guestGeneral='';d.guestEmail='';d.guestQuiz=0;d.guestVerified=false;state.save();return json({ok:true});}
    if(key==='guest/exchange/'&&method==='POST'){guestSession=true;d.guestTrainingLink='';d.guestEmail='';d.guestQuiz=0;d.guestGeneral=d.generalInvitations.some(l=>l.id===body.token)?String(body.token):'';d.guestVerified=false;if(d.guestGeneral)state.save();}
    if(key==='guest/exam/'||key==='guest/exchange/'&&method==='POST'){
      if(!guestSession)return error('This invitation link is invalid.',403);
      const link=d.trainingLinks.find(l=>l.id===d.guestTrainingLink);
      if(link&&(link.revoked||Date.parse(link.expires_at)<=now()))return error('This invitation link is invalid.',403);
      const general=d.generalInvitations.find(l=>l.id===d.guestGeneral),exam=d.exams.find(e=>e.id===(link?d.guestQuiz:general?.exam))||d.exams[0];
      if(exam.requiredCourse||general&&generalClosed(general))return error('This invitation link is invalid.',403);
      if(general&&!d.guestVerified)return json({email_required:true,title:exam.title});
      if(method==='POST'&&key==='guest/exam/')return startAttempt(general?generalExam(general):exam,{id:-3,display_name:d.guestEmail||d.users[2].display_name},true);
      return json(guestInfo(exam));
    }
    if(key==='courses/:id/materials/:material/view-status/'||key==='guest/materials/:id/view-status/'||key==='courses/:id/materials/:material/view/'||key==='courses/:id/materials/:material/download/'||key==='guest/materials/:id/view/'||key==='guest/materials/:id/download/') {
      const guest=parts[0]==='guest',mid=Number(parts[guest?2:3]),course=d.courses.find(c=>c.id===(guest?d.materials.find(m=>m.id===mid)?.course:id));
      const row=(guest?guestMaterials():course?materialRows(course):[]).find(m=>m.id===mid);
      if(!row||!row.available)return error('This material is not available now.',403);
      if(path.endsWith('/view-status/'))return headers.get('X-Material-Viewer')==='1'?new Response(null,{status:204,headers:{'Cache-Control':'private, no-store'}}):error('Permission denied.',403);
      if(path.endsWith('/view/')&&(materialIsVideo(row)||!/\.pdf$/i.test(row.filename)))return error('Not found.',404);
      if(path.endsWith('/view/')&&headers.get('X-Material-Viewer')!=='1')return error('Permission denied.',403);
      if(path.endsWith('/download/')&&row.access==='view'&&(guest||!manager()))return error('This material is view only.',403);
      if(materialIsVideo(row))return new Response(videos.get(row.id),{headers:{'Content-Type':'video/mp4','Content-Disposition':'attachment; filename="'+row.filename+'"'}});
      return new Response(materialPdf(),{headers:{'Content-Type':'application/pdf','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Content-Disposition':path.endsWith('/view/')?'inline; filename="material.pdf"':'attachment; filename="material.pdf"'}});
    }
    const editingCourse = ['hidden', 'prerequisite', 'require_exam_pass', 'enrollment_opens_at', 'enrollment_closes_at'].some(field => field in body);
    const supportedWrite = route.write && (key === 'dashboard/costs/:id/' ? method === 'DELETE'
      : key === 'courses/' ? method === 'POST' && editingCourse
      : key === 'courses/:id/'
      ? method === 'DELETE' || method === 'PATCH' && (editingCourse || Object.keys(body).length === 1 && (body.published === true || 'content_timing' in body))
      : key === 'courses/:id/assessments/' ? method === 'POST' || method === 'PATCH'
      : key === 'courses/:id/sessions/:session/' ? method === 'DELETE'
      : key === 'question-bank/:id/' ? method === 'PATCH'
      : key === 'settings/:section/' ? method === 'PUT' && parts[1] === 'options'
      : key === 'exams/:id/' ? method === 'DELETE' || method === 'PATCH' && ['title','style','questions','question_pools','questions_per_attempt','published'].some(field => field in body)
      : key === 'previews/:id/' ? ['PATCH','POST','DELETE'].includes(method)
      : key === 'courses/:id/materials/uploads/' ? ['POST','DELETE'].includes(method)
      : key === 'courses/:id/materials/:material/' ? ['PATCH','DELETE'].includes(method) : key === 'attempts/:id/' ? ['PATCH', 'POST'].includes(method) : method === 'POST');
    if (method !== 'GET' && !supportedWrite && !(route.postRead && method === 'POST'))
      return error(notSaved);
    if (method !== 'GET' && (body.type === 'code' ||
        Array.isArray(body.questions) && body.questions.some(question => question?.type === 'code'))) return error(notSaved);
    if (route.unavailable || query.has('export') && key !== 'dashboard/costs/')
      return error(notAvailable);
    if (!user)
      return error('Sign in to continue.', 403);
    if (['courses/:id/deletion-preview/', 'exams/:id/deletion-preview/'].includes(key)
        || (method === 'DELETE' && ['courses/:id/', 'exams/:id/'].includes(key))) {
      const kind = parts[0] === 'courses' ? 'course' : 'exam';
      if (user.access[kind === 'course' ? 'courses' : 'exams'] !== 'all') return error('Permission denied.', 403);
      const target = (kind === 'course' ? d.courses : d.exams).find(row => row.id === id);
      if (!target) return error('Not found.', 404);
      const sample = createData(now());
      const protected_sample = (kind === 'course' ? sample.courses : sample.exams).some(row => row.id === id);
      const assignments = d.assignments.filter(a => a.kind === kind && a.target_id === id).length;
      const counts = 'sessions' in target
        ? {assignments, sessions:target.sessions.length, enrollments:ownRows(id).length}
        : {assignments, questions:target.question_count, attempts:d.attempts.filter(a=>a.exam_id===id).length,
          courses:target.courses.length, invitations:d.generalInvitations.filter(row=>row.exam===id).length};
      const preview = {id, kind, protected_sample, title:target.title, counts};
      if (method === 'GET') return json(preview);
      if (protected_sample) return error(notSaved);
      if (body.confirm_title !== target.title) return error('Enter the exact title to confirm deletion.');
      if ('confirm_preview' in body && JSON.stringify(body.confirm_preview) !== JSON.stringify(preview))
        return error('The records have changed. Reopen the dialog to review them before deleting.');
      if (counts.attempts) return error('This exam has attempts or results and cannot be deleted. Unpublish it instead.');
      if (d.exams.some(e => kind === 'course' ? e.requiredCourse === id : e.id === id && e.requiredCourse && e.published))
        return error(notSaved);
      if (kind === 'course' && d.courses.some(c => c.prerequisite === id))
        return error('Remove this prerequisite from other courses before deleting it.');
      if (kind === 'course') for (const m of d.materials) if (m.course === id) videos.delete(m.id);
      removeTraining(d, kind, id);
      return changed(null, 204);
    }
    if (key === 'courses/inbox/' || key === 'courses/:id/discussion/' || key === 'courses/:id/announcements/')
      return community(d, user, id, parts[2] || 'inbox', query, method === 'GET' ? null : body, {
        manage:manager(), now:now(), released, json, changed, error,
        lessonsOpen: c => manager() || materialState(c,c.content_timing) === 'open',
      });
    if (!manager() && (
      ['previews', 'question-bank', 'settings', 'users', 'groups', 'administration', 'directory', 'email', 'audit', 'readiness', 'invitations'].includes(parts[0])
      || key === 'results/:id/review/'
      || (parts[0] === 'attempts' && key !== 'attempts/:id/' && key !== 'attempts/:id/heartbeat/')
      || (parts[0] === 'exams' && !['exams/', 'exams/:id/', 'exams/:id/start/', 'exams/:id/practice/', 'exams/:id/budget/'].includes(key))
    )) return error('Permission denied.', 403);
    if (key === 'general-invitations/' || key === 'general-invitations/:id/revoke/') {
      if (!manager()) return error('Permission denied.', 403);
      const view = (row: GeneralInvitation): GeneralInvitation => {
        const status = row.revoked ? 'revoked' : generalClosed(row) ? 'expired' : 'active';
        return { ...row, effective_ends_at: generalExam(row).ends_at, state: status, url: status === 'active' && row.url ? `${options.origin || ''}${appPath(row.url)}` : null };
      };
      if (key === 'general-invitations/' && method === 'GET')
        return json(d.generalInvitations.map(view));
      if (key === 'general-invitations/' && method === 'POST') {
        const exam = d.exams.find(e => e.id === Number(body.exam));
        const own = body.own_rules === true;
        const limit = own ? Number(body.max_attempts) : 1;
        const reset = own ? Number(body.attempt_reset_minutes) : 0;
        const retry = own ? Number(body.retry_interval_minutes) : 0;
        const start = own && body.starts_at ? String(body.starts_at) : null;
        const end = own && body.ends_at ? String(body.ends_at) : null;
        if ('days' in body || !quizLinkOptions.some(([value])=>value===(body.materials??'set')) || !exam || exam.requiredCourse || !Number.isInteger(limit) || limit < 1 || limit > 32767 ||
            !Number.isInteger(reset) || reset < 0 || reset > 525600 || !Number.isInteger(retry) || retry < 0 || retry > 525600 ||
            start && (!Number.isFinite(Date.parse(start)) || exam.starts_at && Date.parse(start)<Date.parse(exam.starts_at)) ||
            end && (!Number.isFinite(Date.parse(end)) || exam.ends_at && Date.parse(end)>Date.parse(exam.ends_at)) ||
            (start||exam?.starts_at) && (end||exam?.ends_at) && Date.parse(start||exam!.starts_at!)>=Date.parse(end||exam!.ends_at!))
          return error('Check the required fields.');
        const linkId = `demo-general-${d.generalInvitations.length + 1}`;
        const row: GeneralInvitation = {
          materials: (body.materials||'set') as GeneralInvitation['materials'], id: linkId, exam: exam.id, exam_title: exam.title, max_attempts: limit, own_rules: own, starts_at: start, ends_at: end, attempt_reset_minutes: reset, retry_interval_minutes: retry, effective_ends_at: null,
          revoked: false, created_at: relative(now(), 0), state: 'active', participants: 0, url: `/invite#${linkId}`,
        };
        d.generalInvitations.unshift(row);
        return changed(view(row), 201);
      }
      if (key === 'general-invitations/:id/revoke/' && method === 'POST') {
        const row = d.generalInvitations.find(r => r.id === parts[1]);
        if (!row) return error('Not found.', 404);
        row.revoked = true; row.state = 'revoked'; row.url = null;
        return changed({ ok: true });
      }
    }
    if (key === 'assignments/group-preview/' && method === 'POST') {
      const groups = Array.isArray(body.groups) ? body.groups.map(Number) : [];
      const members = new Set(d.groups.filter(g => groups.includes(g.id)).flatMap(g => g.members));
      return json({ people: members.size, within_limit: members.size <= 1000 });
    }
    if (key === 'trainings/check-people/' && method === 'POST') {
      if (!manager())
        return error('Permission denied.', 403);
      const list = Array.isArray(body.rosters) ? (body.rosters as Body[]) : [body];
      if (body.file || list.some(r => r && r.file))
        return error(notSaved);
      const seen = new Set<number>();
      const rosters = list.map(roster => {
        const ids = Array.isArray(roster?.people) ? roster.people.map(Number) : [];
        if (Array.isArray(roster?.groups))
          ids.push(...d.groups.filter(g => (roster.groups as unknown[]).map(Number).includes(g.id)).flatMap(g => g.members));
        const inputs = [...new Set(ids)].map(pid => String(pid)).concat(String(roster?.text || '').split(/[\n,;]+/).map(v => v.trim()).filter(Boolean));
        const rows = inputs.map(input => {
          const person = findPerson(input);
          let outcome = 'not_found';
          if (person) {
            outcome = seen.has(person.id) ? 'duplicate' : 'ready';
            seen.add(person.id);
          }
          return { input, outcome, user: person?.id, name: person?.display_name, email: person?.email, department: person?.department };
        });
        return { rows, counts: Object.fromEntries([...new Set(rows.map(r => r.outcome))].map(outcome => [outcome, rows.filter(r => r.outcome === outcome).length])) };
      });
      return json(Array.isArray(body.rosters) ? { rosters } : rosters[0]);
    }
    if (parts[0] === 'previews' || key === 'exams/:id/previews/') {
      if (user.access.exams !== 'all') return error('Permission denied.', 403);
      // Old read-only demo links still point to a completed fixture.
      if (parts[0] === 'previews' && method === 'GET' && ['1','demo-preview'].includes(parts[1]))
        return json({ ...publicAttempt(d.attempts[0], key === 'previews/:id/review/'), id: parts[1],
          preview_mode: 'unrestricted', preview_expires_at: relative(now(), 1) });
      const live = (d.previews || []).filter(row => Date.parse(row.preview_expires_at) > now());
      const owned = live.filter(row => row.user_id === user.id);
      if (key === 'exams/:id/previews/') {
        const exam = d.exams.find(e => e.id === id);
        if (!exam) return error('Not found.', 404);
        const saved = owned.filter(row => row.exam_id === id);
        if (method === 'GET') return json(saved.map(row => ({
          id: row.id, mode: row.preview_mode, status: row.status, started_at: row.started_at, expires_at: row.preview_expires_at,
        })));
        const mode = body.mode;
        if (mode !== 'learner' && mode !== 'unrestricted') return error('Choose learner simulation or untimed test.');
        if (mode === 'learner' && (!exam.published || (exam.starts_at && Date.parse(exam.starts_at) > now()) ||
          (exam.ends_at && Date.parse(exam.ends_at) <= now())))
          return error('Learner simulation requires an open, published exam. Use an untimed test for drafts or closed exams.', 403);
        if (saved.length >= 20) return error('You have 20 saved previews for this exam. Delete a preview before starting another.');
        const deadline = mode === 'unrestricted' ? Infinity : Math.min(
          exam.duration_minutes ? now() + exam.duration_minutes * 60000 : Infinity, exam.ends_at ? Date.parse(exam.ends_at) : Infinity);
        const trial = drawAttempt(exam, user, deadline, crypto.randomUUID(), 1);
        if (typeof trial === 'string') return error(trial);
        const preview: typeof live[number] = {...trial, preview_mode:mode, preview_expires_at:relative(now(),7)};
        d.previews = [preview, ...live];
        return changed(publicAttempt(preview), 201);
      }
      const preview = owned.find(row => row.id === parts[1]);
      if (!preview || !d.exams.some(e => e.id === preview.exam_id)) return error('Not found.', 404);
      if (method === 'DELETE') {
        d.previews = live.filter(row => row !== preview);
        return changed(null, 204);
      }
      if (preview.status === 'in_progress' && preview.deadline && Date.parse(preview.deadline) <= now()) {
        scoreAttempt(preview); preview.submitted_at = relative(now(),0); state.save();
      }
      if (key === 'previews/:id/review/') {
        if (preview.status === 'in_progress') return error('This attempt has not been submitted.');
        if (method === 'POST') {
          if ('grading_revision' in body && body.grading_revision !== preview.grading_revision)
            return error('The grades have changed. Reopen the review before saving.',409);
          const issue = markPreview(preview, body.grades);
          if (issue) return error(issue);
          scoreAttempt(preview);
          state.save();
        }
        return json(publicAttempt(preview,true));
      }
      return submitAnswers(preview,body,method);
    }
    if (key === 'courses/prerequisite-options/' && method === 'GET') {
      if (!manager()) return error('Permission denied.', 403);
      return json(d.courses.map(({id, title}) => ({id, title})));
    }
    if ((key === 'courses/' && method === 'POST') || (key === 'courses/:id/' && method === 'PATCH' && editingCourse)) {
      if (!manager()) return error('Permission denied.', 403);
      const original = method === 'PATCH' ? d.courses.find(c => c.id === id) : undefined;
      if (method === 'PATCH' && !original) return error('Not found.', 404);
      if ('content_timing' in body && !timingOptions.some(([value]) => value === body.content_timing)) return error('Check the required fields.');
      if (original && 'delivery_mode' in body && body.delivery_mode !== 'self_paced' &&
          d.exams.some(e => e.requiredCourse === original.id)) return error(notSaved);
      const course = saveCourse(d.courses, original, body, now());
      if (typeof course === 'string') return error(course);
      if ('content_timing' in body) course.content_timing = body.content_timing as MaterialTiming;
      return changed(courseView(course));
    }
    if (key === 'courses/teaching/') {
      if (user.access.courses === 'none') return error('Permission denied.', 403);
      return json(d.courses.flatMap(course => {
        const team = d.teams[course.id];
        const member = team?.members.find(m => m.user === user.id && m.active);
        if (!member || !user.is_active || user.access.courses !== 'own') return [];
        return [{id: course.id, title: course.title, role: member.role, revision: team.revision,
          subjects: team.subjects.filter(s => member.subjects.includes(s.id)),
          sessions: course.delivery_mode === 'scheduled' ? course.sessions.filter(s => !s.cancelled) : []}];
      }));
    }
    if (key === 'courses/:id/teaching-team/' || key === 'courses/:id/teaching-options/') {
      if (!d.courses.some(c => c.id === id)) return error('Not found.', 404);
      const team = d.teams[id] || {revision: 0, subjects: [], members: []};
      const {action, subject, role} = body;
      if (!manager() && !(method === 'POST' && action === 'plan' && user.is_active && user.access.courses === 'own'
          && team.members.some(m => m.user === user.id && m.active && m.role === 'instructor' && m.subjects.includes(Number(subject)))))
        return error('Permission denied.', 403);
      const eligible = d.users.filter(u => u.is_active && u.access.courses === 'own');
      if (key === 'courses/:id/teaching-options/') {
        const term = (query.get('search') || '').trim().toLowerCase();
        return json(paginate(eligible.filter(u => [u.display_name, u.username, t(u.department)].some(v => v.toLowerCase().includes(term)))
          .map(({id, display_name, username, department}) => ({id, display_name, username, department})), query));
      }
      if (method === 'GET') return json(team);
      if (body.revision !== team.revision) return error('The teaching team changed. Reload to see the latest assignments.', 409);
      if (action === 'assign') {
        const person = eligible.find(u => u.id === body.user);
        const subjects: unknown = body.subjects ?? [];
        if (!person || !(role === 'instructor' || role === 'assistant') || !Array.isArray(subjects) || subjects.length > 100
            || !subjects.every(id => team.subjects.some(s => s.id === id)))
          return error('Choose an eligible instructor and subjects from this course.');
        const index = team.members.findIndex(m => m.user === person.id);
        team.members[index < 0 ? team.members.length : index] = {user: person.id, name: person.display_name || person.username,
          active: true, role, subjects: [...new Set<number>(subjects)]};
      } else if (action === 'remove') {
        const index = team.members.findIndex(m => m.user === body.user);
        if (index < 0) return error('Not found.', 404);
        team.members.splice(index, 1);
      } else if (action === 'subject' || action === 'delete_subject' || action === 'plan') {
        const row = team.subjects.find(s => s.id === subject);
        if (!row && (action !== 'subject' || subject !== undefined)) return error('Not found.', 404);
        if (action === 'delete_subject') {
          if (team.members.some(m => m.subjects.includes(Number(subject))))
            return error('Remove teaching assignments from this subject before deleting it.');
          team.subjects = team.subjects.filter(s => s.id !== subject);
        } else {
          const title = action === 'plan' ? row?.title : typeof body.title === 'string' ? body.title.trim().replace(/\s+/g, ' ') : '';
          const plan = typeof body.plan === 'string' ? body.plan.trim() : action === 'subject' ? row?.plan || '' : undefined;
          if (!title || title.length > 100 || plan === undefined || plan.length > 5000) return error('Check the required fields.');
          if (team.subjects.some(s => s !== row && s.title.toLowerCase() === title.toLowerCase()))
            return error('This subject already exists in the course.');
          if (row) Object.assign(row, {title, plan});
          else team.subjects.push({id: 1 + Math.max(0, ...Object.values(d.teams).flatMap(t => t.subjects.map(s => s.id))), title, plan});
        }
      } else return error('Check the required fields.');
      team.revision++;
      d.teams[id] = team;
      return changed(manager() ? team : {revision: team.revision});
    }
    if (parts[0] === 'courses' && id > 0) {
      const course = d.courses.find(c => c.id === id);
      if (key === 'courses/:id/sessions/:session/attendance/' && ['GET', 'POST'].includes(method)) {
        const delegated = !manager();
        if (delegated && (!user.is_active || user.access.courses !== 'own' || course?.delivery_mode !== 'scheduled'
            || !d.teams[id]?.members.some(m => m.user === user.id && m.active) || body.all_present))
          return error('Permission denied.', 403);
        if (!course) return error('Not found.', 404);
        const rows = ownRows(id);
        const session = course.sessions.find(s => s.id === Number(parts[3]));
        if (!session)
          return error('Not found.', 404);
        if (delegated && session.cancelled) return error('Permission denied.', 403);
        const can_mark = !session.cancelled && Date.parse(session.starts_at) <= now();
        const attendees = rows.filter(r => (!delegated || r.user_id !== user.id) && r.session?.id === session.id && r.status === 'approved');
        if (method === 'POST') {
          if (!can_mark || !['', 'present', 'absent'].includes(String(body.attendance)))
            return error(notSaved);
          if (body.all_present && (body.enrollment || body.attendance !== 'present')) return error(notSaved);
          const targets = body.all_present ? attendees : attendees.filter(r => r.id === Number(body.enrollment));
          if (!body.all_present && !targets.length) return error('Not found.', 404);
          for (const row of targets) {
            row.attendance = body.attendance as NonNullable<DemoEnrollment['attendance']>;
            row.effective_attendance = row.attendance || (row.attended_at ? 'present' : '');
            row.attendance_marked_at = relative(now(), 0);
            if (course.venue === 'onsite') {
              const completed = enrollmentView(row);
              row.progress = completed.progress; row.completed_at = completed.completed_at;
            }
            row.revision++;
          }
          state.save();
        }
        const {registered, attended, absent} = counts(attendees);
        return json({
          results: delegated ? attendees.map(({id, person, attendance, effective_attendance}) =>
            ({id, person, attendance, effective_attendance})) : attendees.map(enrollmentView),
          counts: {present: attended, absent, no_record: registered - attended - absent}, can_mark
        });
      }
      if (!manager() && !key.startsWith('courses/:id/lessons/') && !['courses/:id/grades/', 'courses/:id/', 'courses/:id/content/', 'courses/:id/enroll/', 'courses/:id/complete/',
          'courses/:id/cancel-registration/', 'courses/:id/materials/', 'courses/:id/sessions/', 'courses/:id/scorm-sessions/'].includes(key))
        return error('Permission denied.', 403);
      if (!course || (!visible(course) && !invited(course)))
        return error('Not found.', 404);
      if (key === 'courses/:id/' && method !== 'GET' && !manager()) return error('Permission denied.', 403);
      if (key === 'courses/:id/duplicate/') {
        if (!d.options.duplicate) return error('Permission denied.', 403);
        const materials = d.materials.filter(m => m.course === id);
        if (materials.some(m => materialIsVideo(m) && m.stream_url!==sampleClip && !videos.has(m.id))) return error('The content files could not be copied.');
        const copy = structuredClone(course);
        copy.id = Math.max(...d.courses.map(c => c.id)) + 1;
        copy.title = ('Copy of ' + course.title).slice(0, 200);
        copy.published = false;
        copy.sessions = [];
        copy.assessments = [];
        copy.enrolled_count = 0;
        copy.progress = copy.enrollment = null;
        delete copy.record_id;
        delete copy.current_version;
        copy.created_at = relative(now(), 0);
        if (copy.package) {
          copy.caseSourceId ??= copy.package.id;
          copy.package.id = crypto.randomUUID();
        }
        const materialIds=new Map<number,number>();
        let nextMaterial = Math.max(0, ...d.materials.map(m => m.id));
        for (const item of materials) {
          const newItem = {...structuredClone(item), course: copy.id, id: ++nextMaterial};
          const video = videos.get(item.id);
          if (video) {
            newItem.stream_url = URL.createObjectURL(video);
            videos.set(newItem.id, video);
          }
          materialIds.set(item.id,newItem.id);
          d.materials.push(newItem);
        }
        d.courses.push(copy);
        const ids = new Map<number,number>();
        const copied_exams = d.exams.filter(e => e.courses.includes(id)).map(source => {
          const exam = copyExam(source, copy);
          if (source.completionCourses?.includes(id)) exam.completionCourses = [copy.id];
          ids.set(source.id, exam.id);
          if (early(id, source.id)) d.earlyQuizzes.push(copy.id + ':' + exam.id);
          return {id: exam.id, title: exam.title};
        });
        let nextLesson = lessonId(d);
        d.lessons[copy.id] = (d.lessons[id]||[]).map(row=>({...structuredClone(row),
          id:nextLesson++, revision:1, edition:1, video:materialIds.get(row.video||0)??null,
          resources:row.resources.flatMap(mid=>materialIds.get(mid)??[]), exam:ids.get(row.exam||0)??null}));
        const policy = d.gradePolicies?.[id]?.policy;
        if (policy && policy.exams.every(item => ids.has(item.id))) {
          const exams = policy.exams.map(item => ({...item, id:ids.get(item.id)!}));
          d.gradePolicies[copy.id] = {revision:0, policy:{...structuredClone(policy), exams, visible:false}};
        }
        return changed({...courseView(copy), copied_exams}, 201);
      }
      const rows = ownRows(id), view = courseView(course);
      if (key.startsWith('courses/:id/lessons/')) return lessonRequest({
        data:d,view,method,materials:materialRows(course),body,query,lessonId:Number(parts[3]),
        report:key.endsWith('/statistics/'),now:relative(now(),0),json,changed,error,paginate,
      });
      if (key === 'courses/:id/scorm-sessions/' && (method === 'GET' || method === 'POST')) {
        const mine = method === 'GET' && query.get('mine') === '1';
        if (mine ? !view.can_learn : !manager() || user.access.results !== 'all')
          return error('Permission denied.', 403);
        const history = d.scormActivity || [];
        if (method === 'POST') {
          const rows = history.filter(r => r.course === id);
          const session = rows.find(r => r.id === Number(body.session) && r.saved_at);
          if (!session) return error('Not found.', 404);
          if (typeof body.feedback !== 'string' || body.feedback.length > 4000) return error(notSaved, 400);
          const feedback = body.feedback.trim();
          for (const row of rows) if (row.user === session.user) row.feedback = feedback;
          return changed({ feedback });
        }
        const cursor = query.get('before');
        const before = cursor === null ? Infinity : Number(cursor);
        const search = (query.get('search') || '').trim().toLowerCase();
        if ((cursor !== null && (!Number.isSafeInteger(before) || before < 1)) || search.length > 100)
          return error('Invalid request.', 400);
        const people = new Map(d.users.filter(p => (!mine || p.id === user.id) &&
          (!search || [p.display_name, p.username].some(s => s.toLowerCase().includes(search)))).map(p => [p.id,p]));
        const items = [];
        // Launch prepends sessions in descending id order, as in the server report.
        for (const row of history) {
          if (row.course !== id || row.id >= before) continue;
          const person = people.get(row.user);
          if (!person) continue;
          if (items.length === 20) return json({ items, next: items[19].id });
          items.push({
            id: row.id, learner: person.display_name || person.username, package: course.package?.title || course.title,
            version: course.package?.version || '', started_at: row.started_at, saved_at: row.saved_at,
            centiseconds: row.saved_at ? Math.max(0, Math.round((Date.parse(row.saved_at) - Date.parse(row.started_at)) / 10)) : 0,
            feedback: row.feedback, status: row.status, success: row.success ?? null, score: row.score ?? null, scaled: false, interactions: row.interactions ?? [], comments: [],
          });
        }
        return json({ items, next: null });
      }
      if (key === 'courses/:id/' && method === 'GET')
        return json(view);
      if (key === 'courses/:id/grades/') {
        const mine = query.get('mine') === '1', download = query.get('csv') === '1';
        if (mine ? method !== 'GET' || download || !released(course) || view.enrollment?.status !== 'approved'
          : !manager() || user.access.results !== 'all') return error('Permission denied.', 403);
        const linked = d.exams.filter(exam => exam.courses.includes(id));
        const changes = d.gradePolicies ??= {};
        const revision = changes[id]?.revision || 0;
        if (method === 'POST') {
          if (body.revision !== revision) return error('The grading policy changed. Reload before saving.', 409);
          const next = normalizePolicy(body.policy, linked.map(e => e.id));
          if (typeof next === 'string') return error(next);
          if (JSON.stringify(next) !== JSON.stringify(changes[id]?.policy ?? null))
            changes[id] = {revision: revision+1, policy: next};
        }
        let policy = changes[id]?.policy ?? null;
        const stale = !!policy?.exams.some(e => !linked.some(exam => exam.id === e.id));
        if (mine && (!policy?.visible || stale || policy.exams.some(e =>
            !linked.some(exam => exam.id === e.id && exam.published && examView(exam).available_to_me)))) policy = null;
        const exams = linked.filter(e => !mine || policy?.exams.some(item => item.id === e.id))
          .map(({id, title, published}) => ({id, title, published}));
        const approved = rows.filter(e => e.status === 'approved' && (!mine || e.user_id === user.id));
        const page = Math.min(Math.max(Number(query.get('page')) || 1, 1), Math.ceil(approved.length/25) || 1);
        const required = requiredByCourse(linked).get(id) ?? new Set<number>();
        const byUser = new Map<number, DemoAttempt[]>();
        if (required.size || (policy && !stale)) for (const attempt of d.attempts) {
          const attempts = byUser.get(attempt.user_id);
          if (attempts) attempts.push(attempt);
          else byUser.set(attempt.user_id,[attempt]);
        }
        const results = (download ? approved : approved.slice((page-1)*25, page*25)).map(row => {
          const scores: Record<number, number> = {};
          const attempts = byUser.get(row.user_id) || [];
          if (policy && !stale) for (const item of policy.exams) {
            const completed = attempts.filter(a => a.exam_id === item.id && a.status === 'graded' && a.score != null);
            if (completed.length) scores[item.id] = Math.max(...completed.map(a => a.score!));
          }
          const modules = !mine || view.lessons_state === 'open' ? [...courseSections(course, d.sectionDates?.[row.id]), ...lessonSections(d,course,row.user_id)] : [];
          return gradeRow(enrollmentView(row), stale ? null : policy, modules, scores, required, attempts);
        });
        if (download) return gradeCsv(id, results, stale ? null : policy, required.size > 0);
        const report = {policy, revision:mine ? 0 : changes[id]?.revision || 0, stale:!mine && stale, page, count:approved.length, exams, rows:results};
        return method === 'POST' ? changed(report) : json(report);
      }
      if (key === 'courses/:id/content/' && method === 'POST') {
        if (!view.can_learn) return error('Course enrollment approval is required.', 403);
        const dates = view.enrollment && d.sectionDates?.[view.enrollment.id];
        return json({...view, has_lessons:!!d.lessons[id]?.some(l=>l.published), modules:courseSections(view, dates || {})});
      }
      if (key === 'courses/:id/complete/' && method === 'POST') {
        if (!view.can_learn)
          return error('Course enrollment approval is required.', 403);
        if (course.package || !course.blocks.length)
          return error('SCORM completion must be reported by the player. Empty content cannot be completed.');
        if (view.lessons_state !== 'open') return error('Lessons are not available now.', 403);
        const modules = courseSections(course);
        if ('module' in body && !modules.some(m => m.id === body.module)) return error('This section changed. Open the course again.');
        const row = register(course, user.id, view.enrollment?.session?.id || null, true);
        d.sectionDates ??= {};
        const dates = d.sectionDates[row.id] ??= {};
        for (const m of modules) if (!('module' in body) || m.id === body.module) dates[m.id] ??= relative(now(), 0);
        const evidence = courseSections(course, dates);
        updateProgress(d,course,row,relative(now(),0));
        return changed({progress: row.progress, ...('module' in body && {modules:evidence})});
      }
      if (key === 'courses/:id/enroll/' && method === 'POST') {
        if (!manager() && (view.enrollment_block || registrationWindow(course, now()) || view.enrollment?.status === 'removed'))
          return error('Permission denied.', 403);
        const session = course.sessions.find(s => s.id === Number(body.session));
        if (course.delivery_mode === 'scheduled' && (!session || !['open'].includes(view.sessions.find(s => s.id === session.id)!.state)))
          return error('Choose an available session.');
        return changed(enrollmentView(register(course, user.id, session?.id || null)));
      }
      if (key === 'courses/:id/cancel-registration/' && method === 'POST') {
        const row = rows.find(e => e.user_id === user.id);
        if (!row)
          return error('Not found.', 404);
        row.status = 'cancelled';
        row.revision++;
        return changed(enrollmentView(row));
      }
      if(key==='courses/:id/materials/uploads/'||key==='courses/:id/materials/uploads/part/'){
        if(!manager())return error('Permission denied.',403);
        const token=String(body.upload||''),upload=uploads.get(token);
        if(method==='DELETE'){uploads.delete(token);return json(null,204);}
        if(key.endsWith('/part/')){
          if(!upload||upload.course!==id)return error('This upload is invalid or has expired. Start the upload again.');
          if(Number(body.offset)!==upload.offset)return json({offset:upload.offset},409);
          const part=body.part as Blob;
          if(!(part instanceof Blob)||!part.size||part.size>16384||upload.offset+part.size>upload.size)return error('The file part is empty or too large.');
          upload.parts.push(part);upload.offset+=part.size;return json({offset:upload.offset});
        }
        const size=Number(body.size),filename=String(body.filename||'');
        if(!/\.mp4$/i.test(filename)||!Number.isInteger(size)||size<=0||size>2097152000)return error('Upload an MP4 file up to 2 GB.');
        const uploadId='demo-upload-'+crypto.randomUUID();uploads.set(uploadId,{course:id,filename,size,offset:0,parts:[]});
        return json({upload:uploadId,offset:0,part_size:16384},201);
      }
      if (key === 'courses/:id/materials/' && method === 'GET')return json(materialRows(course));
      if (key === 'courses/:id/materials/' || key === 'courses/:id/materials/:material/') {
        if(!manager())return error('Permission denied.',403);
        if(method==='POST'&&Array.isArray(body.order)){body.order.forEach((mid,index)=>{const row=d.materials.find(m=>m.id===mid&&m.course===id);if(row)row.position=index;});return changed(materialRows(course));}
        const row=d.materials.find(m=>m.id===Number(parts[3])&&m.course===id);
        if(method==='DELETE'&&row&&d.lessons[id]?.some(l=>l.video===row.id || l.resources.includes(row.id)))
          return error('Remove this material from its lessons before deleting it.');
        if(method==='DELETE'&&row){if(row.stream_url)URL.revokeObjectURL(row.stream_url);videos.delete(row.id);d.materials=d.materials.filter(m=>m!==row);return changed(null,204);}
        if(method==='PATCH'&&row){if(body.access==='view'&&!materialIsVideo(row)&&!/\.pdf$/i.test(row.filename))return json({access:['View only needs a PDF or MP4 file.']},400);Object.assign(row,body);return changed(row);}
        if(method==='POST'){
          let file=body.file as File|undefined;
          if(body.upload){
            const upload=uploads.get(String(body.upload));
            if(!upload||upload.course!==id)return error('This upload is invalid or has expired. Start the upload again.');
            if(upload.offset!==upload.size)return json({offset:upload.offset},409);
            file=new File(upload.parts,upload.filename,{type:'video/mp4'});uploads.delete(String(body.upload));
          }
          if(body.access==='view'&&(!file||!/\.(pdf|mp4)$/i.test(file.name)))return json({access:['View only needs a PDF or MP4 file.']},400);
          const material: Material & {course:number}={id:Math.max(0,...d.materials.map(m=>m.id))+1,course:id,title:String(body.title),position:d.materials.length,filename:file?.name||'',size:file?.size||0,kind:file?'file':'link',access:(body.access||'download') as Material['access'],timing:(body.timing||'always') as MaterialTiming,url:String(body.url||''),download_url:''};
          if(body.upload&&file){material.stream_url=URL.createObjectURL(file);videos.set(material.id,file);}
          d.materials.push(material);return changed(material,201);
        }
      }
      if(key==='courses/:id/links/'||key==='courses/:id/links/:link/revoke/'){
        if(!manager())return error('Permission denied.',403);
        const linkView=(row:typeof d.trainingLinks[number])=>({...row,state:row.revoked?'revoked':Date.parse(row.expires_at)<=now()?'expired':'active',url:!row.revoked&&Date.parse(row.expires_at)>now()?`${options.origin||''}${appPath('/join#'+row.id)}`:null});
        if(method==='GET')return json(d.trainingLinks.filter(l=>l.course===id).slice(0,50).map(linkView));
        if(key.endsWith('revoke/')){const row=d.trainingLinks.find(l=>l.id===parts[3]&&l.course===id);if(!row)return error('Not found.',404);row.revoked=true;return changed({ok:true});}
        const materials=body.materials??'set',limit=Number(body.max_attempts??1),days=Number(body.days??90);
        if(!trainingLinkOptions.some(([value])=>value===materials)||!Number.isInteger(limit)||limit<1||limit>100||!Number.isInteger(days)||days<1||days>365)return error('Check the required fields.');
        const row:typeof d.trainingLinks[number]={id:'demo-training-'+(d.trainingLinks.length+1),course:id,materials:(body.materials||'set') as LinkMaterials,max_attempts:Number(body.max_attempts||1),expires_at:relative(now(),Number(body.days||90)),revoked:false,created_at:relative(now(),0),state:'active',participants:0,url:null};
        d.trainingLinks.unshift(row);return changed(linkView(row),201);
      }
      if (key === 'courses/:id/sessions/' && method === 'GET')
        return json(view.sessions);
      if (!manager())
        return error('Permission denied.', 403);
      if(key==='courses/:id/'&&method==='PATCH'&&Object.keys(body).length===1&&'content_timing' in body){
        if(!timingOptions.some(([value])=>value===body.content_timing))return error('Check the required fields.');
        course.content_timing=body.content_timing as MaterialTiming;return changed(courseView(course));
      }
      if (key === 'courses/:id/sessions/:session/' && method === 'DELETE') {
        const session = course.sessions.find(s => s.id === Number(parts[3]));
        if (!session) return error('Not found.', 404);
        if (!session.cancelled) return error('Cancel the session before deleting it.');
        const registrations = rows.filter(row => row.session?.id === session.id);
        if (registrations.some(row => row.attendance || row.attended_at || row.completed_at))
          return error('This session has attendance records and cannot be deleted.');
        for (const row of registrations) {
          if (['approved', 'pending'].includes(row.status)) row.status = 'cancelled';
          row.session = null; row.revision++;
        }
        course.sessions = course.sessions.filter(s => s.id !== session.id);
        return changed(null, 204);
      }
      if (key === 'courses/:id/' && method === 'PATCH' && Object.keys(body).length === 1 && body.published === true) {
        course.published = true;
        return changed(courseView(course));
      }
      if (key === 'courses/:id/registration-link/' && method === 'POST') {
        if (!manager()) return error('Permission denied.', 403);
        const keys = registrationKeys();
        if (!keys[id] || body.rotate) keys[id] = 'demo-' + crypto.randomUUID();
        return changed({ url: (options.origin || '') + appPath('/register#' + keys[id]) });
      }
      if (key === 'courses/:id/training/' && method === 'GET') {
        // As the real overview: people and quiz participation count approved participants only.
        const participants = new Set(rows.filter(r => r.status === 'approved').map(r => r.user_id));
        return json({
          ...view, people: participants.size, registration_url: registrationKeys()[id] ? appPath('/register#' + registrationKeys()[id]) : null,
          quizzes: view.assessments.map(e => {
            const attempts = d.attempts.filter(a => a.exam_id === e.id && participants.has(a.user_id) &&
              (e.release !== 'required' || afterStudy(a,completion(id,a.user_id))));
            return {...e, participation: { started: new Set(attempts.map(a => a.user_id)).size,
              passed: new Set(attempts.filter(a => a.status === 'graded' && a.passed).map(a => a.user_id)).size }};
          }), sessions: view.sessions.map(s => { const c = counts(rows.filter(r => r.session?.id === s.id)); return {
            ...s, counts: { ...c, present: c.attended, seats: s.remaining }, emails: [
              {
                kind: 'session_tomorrow', exam: null, scheduled_at: relative(Date.parse(s.starts_at), -1), produced_at: s.state === 'ended' ? relative(Date.parse(s.starts_at), -1) : null, state: s.state === 'ended' ? 'produced' : 'scheduled', delivery: {}
              }
            ]
          }; })
        });
      }
      if (key === 'courses/:id/enrollments/' && method === 'GET') {
        const search = (query.get('search') || '').trim().toLowerCase();
        const filtered = rows.filter(r => {
          const u = d.users.find(person => person.id === r.user_id);
          return (!query.get('status') || query.get('status') === 'all' || r.status === query.get('status')) && (!query.get('session') || r.session?.id === Number(query.get('session'))) && (!query.get('attendance') || r.effective_attendance === query.get('attendance')) && `${r.person} ${r.username} ${r.department} ${u?.email || ''} ${u?.employee_id || ''}`.toLowerCase().includes(search);
        }).map(enrollmentView);
        return json({ ...paginate(filtered, query, 20), counts: counts(rows) });
      }
      if (key === 'courses/:id/enrollments/:enrollment/review/' && method === 'POST') {
        const row = rows.find(r => r.id === Number(parts[3]));
        if (!row)
          return error('Not found.', 404);
        if (!['approved', 'rejected', 'removed'].includes(String(body.decision)))
          return error(notSaved);
        if (body.decision === 'approved' && missingRequirement(d, course, row.user_id)) return error('Prerequisite not met');
        row.status = body.decision as DemoEnrollment['status'];
        row.review_note = String(body.note || '');
        row.reviewed_at = relative(now(), 0);
        row.revision++;
        return changed(enrollmentView(row));
      }
      if (key === 'courses/:id/roster/' && method === 'POST') {
        if (body.file)
          return error(notSaved);
        const session = view.sessions.find(s => s.id === Number(body.session));
        if (!session || !['open', 'full'].includes(session.state))
          return error('Choose an available session.');
        const ids = Array.isArray(body.people) ? body.people.map(Number) : [];
        if (Array.isArray(body.groups))
          ids.push(...d.groups.filter(g => (body.groups as unknown[]).includes(g.id)).flatMap(g => g.members));
        const inputs = [...new Set(ids)].map(id => String(id)).concat(String(body.text || '').split(/[\n,;]+/).map(v => v.trim()).filter(Boolean));
        const seen = new Set<number>();
        let seats = session.remaining;
        const report = inputs.map(input => {
          const person = findPerson(input);
          let outcome = 'not_found';
          if (person) {
            const before = rows.find(e => e.user_id === person.id);
            outcome = seen.has(person.id) ? 'duplicate' : before?.session?.id === session.id && before.status === 'approved' ? 'already' : missingRequirement(d, course, person.id) ? 'prerequisite' : seats <= 0 ? 'full' : before && before.session?.id !== session.id ? 'moved' : before?.status === 'pending' ? 'approved' : 'added';
            seen.add(person.id);
            if (['added', 'approved', 'moved'].includes(outcome)) {
              seats--;
              if (!body.dry_run)
                register(course, person.id, session.id, true);
            }
          }
          return { input, outcome, user: person?.id, name: person?.display_name, email: person?.email, department: person?.department };
        });
        return changed({
          session: session.id, rows: report, counts: Object.fromEntries([...new Set(report.map(r => r.outcome))].map(outcome => [outcome, report.filter(r => r.outcome === outcome).length])), notified: 0
        });
      }
      if (key === 'courses/:id/assessments/') {
        if (method !== 'GET') {
          const exam = d.exams.find(e => e.id === body.exam);
          if (!exam) return error(notSaved);
          const attached = exam.courses.includes(id);
          const {attach = true, release, allow_before_session_end: allow, publish = false} = body;
          const scheduled = course.delivery_mode === 'scheduled';
          if (typeof attach !== 'boolean' || typeof publish !== 'boolean' ||
              (allow !== undefined && typeof allow !== 'boolean') ||
              (release !== undefined && release !== 'immediate' && release !== 'required' && release !== (scheduled ? 'after_session' : 'after_completion')) ||
              (method === 'PATCH' && (!attached || !attach || publish || (release === undefined && allow === undefined))) ||
              (publish && (!attach || exam.audience === 'invitation' || !exam.question_count))) return error(notSaved);
          const required = exam.requiredCourse === id;
          if (method === 'POST' && (exam.requiredCourse !== undefined || release === 'required')) return error(notSaved);
          if (release !== undefined && (release === 'required') !== required) {
            if (scheduled || exam.courses.length !== 1 || exam.audience !== 'course' ||
                exam.published || requirementLocked(exam.id)) return error(notSaved);
            if (release === 'required') exam.requiredCourse = id;
            else delete exam.requiredCourse;
          }
          if (publish && !exam.published) {
            if (exam.audience === 'all') exam.audience = 'course';
            exam.published = true;
          }
          if (attach !== attached) {
            if (attach) exam.courses.push(id);
            else exam.courses = exam.courses.filter(cid => cid !== id);
          }
          if (!attach || release !== undefined) {
            const gated = new Set(exam.completionCourses);
            if (attach && release === 'after_completion') gated.add(id);
            else gated.delete(id);
            exam.completionCourses = [...gated];
          }
          const pair = id + ':' + exam.id;
          if (!attach || allow !== undefined || release === 'immediate' || !attached) {
            d.earlyQuizzes = d.earlyQuizzes.filter(key => key !== pair);
            if (attach && scheduled && (allow ?? (release === 'immediate' || !attached))) d.earlyQuizzes.push(pair);
          }
          state.save();
        }
        return json({
          linked: (method === 'GET' ? view : courseView(course)).assessments.map(e => ({...e,requirement_locked:requirementLocked(e.id)})),
          available: d.exams.filter(e => !e.requiredCourse && !e.courses.includes(id)).map(e => ({...examView(e), other_courses:e.courses.length})),
        });
      }
    }
    const paged = query.has('page') || query.has('page_size');
    if (['users/', 'courses/', 'question-bank/'].includes(key) && method === 'GET' && paged &&
        ['page', 'page_size'].some(name => query.has(name) && !/^[+-]?\d+$/.test(query.get(name)!.trim()))) {
      return error('Invalid page number.');
    }
    if (key === 'courses/' && method === 'GET') {
      const term = (query.get('search') || '').trim().slice(0, 200).toLowerCase();
      const rows = d.courses.filter(visible).map(courseView).filter(c => !term ||
        [c.title, c.category, c.description, c.record_id].some(v => v?.toLowerCase().includes(term)));
      return json(paged ? paginate(rows, query, 25) : rows);
    }
    if (key === 'courses/mine/' && method === 'GET')
      return json(d.courses.filter(c => released(c) && (d.enrollments.some(e => e.course === c.id && e.user_id === user.id) ||
        d.assignments.some(a => a.kind === 'course' && a.target_id === c.id && a.user_id === user.id))).map(courseView));
    const duplicatingExam = key === 'exams/:id/duplicate/' && method === 'POST';
    if ((key === 'exams/' && method === 'POST') || (key === 'exams/:id/' && method === 'PATCH') || duplicatingExam) {
      if (!manager()) return error('Permission denied.', 403);
      const source = duplicatingExam ? d.exams.find(e => e.id === id) : undefined;
      if (duplicatingExam && !d.options.duplicate) return error('Permission denied.', 403);
      if (duplicatingExam) return source ? changed(examView(copyExam(source)), 201) : error('Not found.', 404);
      if ('published' in body && typeof body.published !== 'boolean') return error(notSaved);
      if ('courses' in body && (!Array.isArray(body.courses) || new Set(body.courses).size !== body.courses.length ||
          body.courses.some(cid => !d.courses.some(course => course.id === cid)))) return error(notSaved);
      if ('style' in body && !['internal', 'standard'].includes(String(body.style))) return json({style: ['Invalid exam style.']}, 400);
      const existing = key === 'exams/:id/' ? d.exams.find(e => e.id === id) : undefined;
      if (key === 'exams/:id/' && !existing) return error('Not found.', 404);
      const exam = existing ? structuredClone(existing) : newDemoExam(Math.max(0, ...d.exams.map(e => e.id)) + 1, now());
      const fields = ['title', 'style', 'description', 'courses', 'duration_minutes', 'max_attempts',
        'retry_interval_minutes', 'attempt_reset_minutes', 'allow_skip', 'allow_response_review', 'pass_score',
        'published', 'audience', 'allowed_departments', 'allowed_users', 'allowed_groups', 'shuffle_questions',
        'shuffle_options', 'questions_per_attempt', 'question_pools', 'starts_at', 'ends_at', 'questions'] as const;
      for (const field of fields) if (field in body) Object.assign(exam, {[field]: structuredClone(body[field])});
      if (exam.requiredCourse !== undefined && (exam.audience !== 'course' || (body.course && body.course !== exam.requiredCourse) ||
          exam.courses.length !== 1 || exam.courses[0] !== exam.requiredCourse)) return error(notSaved);
      if ('release_after_completion' in body || 'required_training' in body) {
        if (existing || ('release_after_completion' in body && typeof body.release_after_completion !== 'boolean') ||
            ('required_training' in body && typeof body.required_training !== 'boolean') ||
            (body.release_after_completion && body.required_training)) return error(notSaved);
        if (body.release_after_completion || body.required_training) {
          const course = d.courses.find(c => c.id === exam.courses[0]);
          if (body.course || exam.published || exam.audience !== 'course' || !exam.questions?.length ||
              exam.courses.length !== 1 || course?.delivery_mode !== 'self_paced') return error(notSaved);
          if (body.required_training) exam.requiredCourse = course.id;
          else exam.completionCourses = [course.id];
        }
      }
      if (exam.completionCourses) exam.completionCourses = exam.completionCourses.filter(cid => exam.courses.includes(cid));
      const plan = planPaper(exam);
      if (typeof plan === 'string') return error(plan);
      if (exam.published && !plan.count) return error('Add questions before publishing.');
      if ('practice_ids' in body) {
        const ids = body.practice_ids;
        if (!Array.isArray(ids) || new Set(ids).size !== ids.length || ids.length > 50)
          return error('Select distinct practice questions.');
        const prior = d.practice[exam.id]?.questions || [];
        const rows = ids.map(id => prior.find(q => q.id === id) || d.questionBank.find(q => !q.archived && q.id === id));
        if (!rows.every((q): q is typeof d.questionBank[number] => !!q))
          return error('Choose active questions from your bank.');
        if (prior.length !== ids.length || prior.some((q,i) => ids[i] !== q.id))
          d.practice[exam.id] = {questions:structuredClone(rows), progress:{}};
      }
      const questionId = Math.max(0, ...d.exams.flatMap(e => e.questions || []).map(q => q.id || 0));
      exam.questions = exam.questions?.map((q, index) => ({...q, id: q.id || questionId + index + 1}));
      exam.effective_attempt_limit = exam.max_attempts;
      exam.question_count = plan.count;
      if (existing) Object.assign(existing, exam); else d.exams.push(exam);
      return changed(examView(exam));
    }
    if (key === 'exams/' && method === 'GET')
      return json(d.exams.filter(exam => manager() || exam.published).map(examView));
    if (key === 'exams/link-options/' && method === 'GET')
      return json(query.get('quizzes') === '1'
        ? d.exams.filter(e => !e.requiredCourse).map(e => ({ ...examView(e), gated: e.audience === 'course' || (!e.published && e.audience === 'all') }))
        : d.courses.map(c => ({ id: c.id, title: c.title, published: c.published })));
    if (key === 'exams/audience-options/' && method === 'GET')
      return json(people(query));
    if (parts[0] === 'exams' && id > 0) {
      const exam = d.exams.find(e => e.id === id);
      if (!exam || (!manager() && !exam.published))
        return error('Not found.', 404);
      const view = examView(exam);
      if (key === 'exams/:id/practice/') {
        const paper = d.practice[exam.id];
        const opens = examAccess(exam).opens;
        if (!paper?.questions.length || !view.available_to_me || (opens && Date.parse(opens) > now()) ||
            (exam.ends_at && Date.parse(exam.ends_at) <= now())) return error('Permission denied.', 403);
        const saved = paper.progress[user.id] ??= {revision:crypto.randomUUID(), results:{}};
        if (method === 'POST') {
          if (body.revision !== saved.revision) return error('Practice changed. Reopen the exercise to continue.',409);
          const q = paper.questions.find(item => item.id === body.question);
          const seconds = Number(body.seconds ?? 0);
          const answer = body.answer;
          if (!q || !Number.isInteger(seconds) || seconds < 0 || seconds > 86400 || answer == null)
            return error('Invalid answer format.');
          const old = saved.results[q.id];
          saved.results[q.id] = {tries:(old?.tries || 0)+1, seconds:(old?.seconds || 0)+seconds, answer};
          saved.revision = crypto.randomUUID();
        }
        const questions = paper.questions.map(({id,description,options,type,points,figure,figure_alt,figure_caption}) =>
          ({id,description,options,type,points,figure,figure_alt,figure_caption}));
        const results = Object.fromEntries(paper.questions.filter(q => saved.results[q.id]).map(q => {
          const row = saved.results[q.id];
          return [q.id, {...row, points:questionPoints(q,row.answer), solution:q.solution,
            answer_matching:q.answer_matching, answer_tolerances:q.answer_tolerances, explanation:q.explanation}];
        }));
        return changed({revision:saved.revision,questions,results});
      }
      if (key === 'exams/:id/' && method === 'GET')
        return json(view);
      if (key === 'exams/:id/start/' && method === 'POST') {
        return startAttempt(exam, user!);
      }
      if (key === 'exams/:id/budget/' && method === 'POST') {
        if (!view.can_manage) return error('Permission denied.', 403);
        const person = findPerson(String(body.key || ''));
        if (!person) return error('Provide a valid email or account.');
        const index = id + '/' + person.id;
        const budget = {...d.budgets[index]};
        const attempts = d.attempts.filter(a => a.exam_id === id && a.user_id === person.id);
        const used = attempts.filter(a => a.status !== 'in_progress' || a.reopen_count || a.style === 'standard').length;
        const active = budget.extra && budget.extra.used === used && Date.parse(budget.extra.end) > now();
        if (body.operation === 'revoke') {
          if (!active) return error('Choose an unused extra attempt to revoke.');
          delete budget.extra;
        } else if (active) return error('Revoke the current grant before changing the allowance.');
        else if (body.operation === 'grant') {
          if (used < (budget.limit ?? exam.max_attempts) || attempts.some(a => a.status !== 'graded' || a.passed !== false))
            return error('Grant one extra attempt only after all attempts have been used and graded without a pass.');
          const start = String(body.starts_at), end = String(body.ends_at);
          const retry = Math.max(0,...attempts.map(a => Date.parse(a.started_at))) + exam.retry_interval_minutes * 60000;
          if (!(Date.parse(end) > Math.max(Date.parse(start), now(), retry, exam.starts_at ? Date.parse(exam.starts_at) : 0))
              || (exam.ends_at && Date.parse(end) > Date.parse(exam.ends_at)))
            return error('Choose a valid extra attempt window before the exam closes.');
          budget.extra = {used,start,end};
        } else {
          const limit = Number(body.limit);
          if ((body.operation !== undefined && body.operation !== 'limit') || !Number.isInteger(limit) || limit < 1 || limit > 100)
            return error('Enter a valid attempt limit.');
          if (limit < used) return error('The limit cannot be lower than the attempts already used.');
          budget.limit = limit;
        }
        d.budgets[index] = budget;
        return changed({used,limit:budget.limit ?? exam.max_attempts,operation:body.operation});
      }
      if (key === 'exams/:id/budget/' && method === 'GET')
        return json({ ...view, starts_at: examAccess(exam).opens });
      if (key === 'exams/:id/marks/regrades/' || key === 'exams/:id/marks/regrades/:record/') {
        if (user.access.results !== 'all') return error('Permission denied.',403);
        const submitted = d.attempts.filter(a => a.exam_id === id && ['graded','pending_review'].includes(a.status));
        const history = (d.regrades || []).filter(r => r.exam === id);
        const present = ({plan, actor_id, exam, ...entry}:DemoRegrade) => {
          const status = entry.status === 'preview' && Date.parse(entry.expires_at) <= now() ? 'expired' : entry.status;
          return {...entry,status,can_apply:status === 'preview' && actor_id === user.id};
        };
        if (key.endsWith(':record/')) {
          const entry = history.find(r => r.id === parts[4]);
          if (!entry) return error('Not found.',404);
          if (method === 'GET') return json(present(entry));
          if (entry.actor_id !== user.id) return error('Only the manager who created this preview can apply it.',403);
          if (Object.keys(body).length) return error('Apply the saved preview without changing its contents.');
          if (present(entry).can_apply) applyRegrade(entry,submitted,relative(now(),0));
          if (entry.status !== 'applied') return changed({code:'stale_marks_preview',
            detail:'This marks preview is stale or expired. Create a new preview.'},409);
          return changed(present(entry));
        }
        if (method === 'GET' && query.get('choices') !== '1') return json(paginate(
          history.map(present).map(({regrade,changes,outcomes,...summary}) => summary),query));
        const rows = selectPapers(submitted,method === 'GET' ? Object.fromEntries(query) : body);
        if (!rows) return error('Choose a submitted attempt for this scope.');
        if (method === 'GET') return json({questions:variants(rows).questions});
        if (history.filter(entry => present(entry).can_apply).length >= 20)
          return error('You have 20 pending previews for this exam. Apply one or wait for previews to expire.');
        const preview = prepareRegrade(rows,body);
        if (typeof preview === 'string') return error(preview);
        const entry:DemoRegrade = {...preview,id:crypto.randomUUID(),actor:user.display_name,actor_id:user.id,
          exam:id,status:'preview',created_at:relative(now(),0),expires_at:relative(now(),1/48),applied_at:null};
        (d.regrades ??= []).unshift(entry);
        return changed({...present(entry),valid:true},201);
      }
      // MarksImport restores an optional saved receipt before loading the history list.
      if (key === 'exams/:id/marks/imports/:record/' && method === 'GET')
        return json({ id: parts[4], actor: d.users[0].display_name, reason: '', status: 'expired',
          created_at: relative(now(), -2), expires_at: relative(now(), -1), applied_at: null,
          row_count: 0, attempt_count: 0, skipped: 0, can_apply: false, changes: [], outcomes: [] });
      if (key === 'exams/:id/marks/imports/' && method === 'GET')
        return json(paginate([], query));
      const attempts = filteredAttempts(query).filter(a => a.exam_id === id);
      if (key === 'exams/:id/monitor/' && method === 'GET')
        return json({
          ...paginate(attempts.map(a => ({
            ...a, key: `demo-person-${a.user_id}`, department: d.users.find(u => u.id === a.user_id)?.department, recent: a.status === 'in_progress', answered: Object.keys(a.answers).length, reopen_count: a.reopen_count || 0, last_seen_at: a.started_at, last_saved_at: a.started_at
          })), query), exam: { id, title: exam.title }, server_time: relative(now(), 0), summary: {
            total: attempts.length, in_progress: attempts.filter(a => a.status === 'in_progress').length, pending_review: attempts.filter(a => a.status === 'pending_review').length, graded: attempts.filter(a => a.status === 'graded').length, recent: 0
          }
        });
      if (key === 'exams/:id/insights/' && method === 'GET') {
        const stats = new Map<number, {responses:number; answered:number; total:number; graded:number; full:number; fractional?:boolean}>();
        for (const attempt of attempts) {
          for (const frozen of attempt.questions) {
            if (frozen.id === undefined) continue;
            const key = String(frozen.id);
            const row = stats.get(frozen.id) || {responses:0, answered:0, total:0, graded:0, full:0};
            stats.set(frozen.id, row);
            row.responses++;
            if (attempt.answers[key] !== undefined) row.answered++;
            const points = attempt.manual_grades[key]?.points ?? questionPoints(frozen, attempt.answers[key]);
            if (points === null) continue;
            row.graded++;
            row.total += points;
            if (frozen.partial_grading || !Number.isInteger(frozen.points)) row.fractional = true;
            if (points === frozen.points) row.full++;
          }
        }
        return json({
          exam: { id, title: exam.title }, summary: summary(attempts), distribution: bands(attempts), departments: d.departments.map(department => { const values = attempts.filter(a => d.users.find(u => u.id === a.user_id)?.department === department); const s = summary(values); return { department, attempts: values.length, graded: s.graded, passed: s.passed, average: s.average_score }; }), questions: (exam.questions || []).map(q => {
            const {responses,answered,total,graded,full,fractional} = stats.get(q.id!) ||
              {responses:0, answered:0, total:0, graded:0, full:0};
            return {
              ...q, question_id: q.id, variant: 'demo-question-' + q.id, responses, answered, full_credit: full,
              average_points: !graded ? 0 : fractional ? Math.round(total / graded * 100) / 100 : Math.round(total / graded),
              full_credit_rate: graded ? Math.round(full / graded * 100) : 0,
              answer_rate: responses ? Math.round(answered / responses * 100) : 0,
          }; })
        });
      }
    }
    if (parts[0] === 'attempts' || key === 'results/:id/review/') {
      const attempt = d.attempts.find(a => a.id === parts[1]);
      if (!attempt)
        return error('Not found.', 404);
      if (!ownAttempt(attempt))
        return error('Permission denied.', 403);
      if (key === 'attempts/:id/reopenings/:record/' && method === 'GET')
        return json({ ...publicAttempt(attempt, true), last_saved_at: attempt.submitted_at || attempt.started_at,
          observed_at: relative(now(), 0) });
      const neverSubmitted = attempt.status === 'in_progress' && !(attempt.reopen_count || 0) && attempt.style !== 'standard';
      const playerCall = key === 'attempts/:id/' || key === 'attempts/:id/heartbeat/';
      if (playerCall && attempt.status === 'in_progress') {
        const exam = d.exams.find(e => e.id === attempt.exam_id);
        if (exam?.requiredCourse && !examAccess(exam,attempt.user_id).available)
          return error('You are not assigned to this exam.',403);
      }
      const left = () => json({id: attempt.id, exam_id: attempt.exam_id, title: attempt.title, status: 'in_progress', left: true});
      if (neverSubmitted && playerCall && (!runs.get(attempt.id) || headers.get('X-Attempt-Run') !== runs.get(attempt.id))) {
        return method === 'GET' ? left() : json({code: 'run_ended', detail: 'This quiz was left or started again. Start it again to continue.'}, 409);
      }
      if (attempt.status === 'in_progress' && attempt.deadline && Date.parse(attempt.deadline) <= now()) {
        if (neverSubmitted && playerCall && now() - Date.parse(attempt.deadline) > 120000)
          return method === 'GET' ? left() : json({code: 'run_expired', detail: 'Time ended while you were away. Nothing was submitted.'}, 409);
        if (!neverSubmitted || playerCall) { scoreAttempt(attempt); attempt.submitted_at = relative(now(), 0); attempt.review_available = true; state.save(); }
      }
      if(playerCall&&method!=='GET'&&attempt.status==='in_progress')attempt.last_seen_at=relative(now(),0);
      if (key === 'attempts/:id/' && ['PATCH', 'POST'].includes(method)) return submitAnswers(attempt,body,method);
      if ((['attempts/:id/', 'attempts/:id/inspection/', 'results/:id/review/'].includes(key) && method === 'GET') || key === 'attempts/:id/heartbeat/' && method === 'POST') return json(publicAttempt(attempt, key === 'results/:id/review/' || key === 'attempts/:id/inspection/'));
      if (['attempts/:id/extensions/', 'attempts/:id/reopenings/'].includes(key) && method === 'GET')
        return json(paginate([], query));
    }
    if (key === 'results/' && method === 'GET') {
      const rows = filteredAttempts(query);
      return json({
        ...paginate(rows.map(a => ({
          id: a.id, exam: a.title, exam_id: a.exam_id, person: a.person, department: d.users.find(u => u.id === a.user_id)?.department, number: a.number, status: a.status, score: a.score, passed: a.passed, submitted_at: a.submitted_at, can_view_results: true
        })), query, 25), summary: summary(rows)
      });
    }
    if (key === 'assignments/' && method === 'GET') {
      const required = requiredByCourse(d.exams);
      return json(d.assignments.filter(a => manager() && query.get('report') || a.user_id === user.id).map(a => {
        if (a.kind === 'course' && required.has(a.target_id)) {
          const row = d.enrollments.find(e => e.user_id === a.user_id && e.course === a.target_id);
          const result = qualification(row,required.get(a.target_id),d.attempts);
          const status = result.earnedAt ? 'completed' : result.state === 'review' ? 'pending_review' : !row ? 'not_started' :
            {approved:'in_progress',pending:'awaiting_approval',rejected:'enrollment_rejected',
              removed:'enrollment_removed',cancelled:'registration_cancelled'}[row.status];
          return {...a, status, ...(result.state ? {qualification:result.state} : {}), completed_at:result.earnedAt,
            progress:row?.progress ?? 0, progress_known:row?.progress_known !== false,
            overdue:!!a.due_at && Date.parse(a.due_at) < now() && !result.earnedAt};
        }
        const attempt = a.kind === 'exam' ? d.attempts.filter(v => v.exam_id === a.target_id && v.user_id === a.user_id).at(-1) : null;
        return {...a, score: attempt?.score ?? a.score, status: attempt ? attempt.passed ? 'completed' : attempt.status === 'pending_review' ? 'pending_review' : 'in_progress' : a.status, completed_at: attempt?.passed ? attempt.submitted_at : null};
      }));
    }
    if (key === 'users/import/' && method === 'POST') {
      if (!user.access.system_admin) return error('Permission denied.', 403);
      const result = importParticipants(d, body, now(), register);
      if (typeof result === 'string') return error(result);
      return result.applied ? changed(result) : json(result);
    }
    if (key === 'users/' && method === 'GET')
      return json(people(query));
    if (key === 'users/:id/' && method === 'GET')
      return d.users.some(u => u.id === id) ? json(d.users.find(u => u.id === id)) : error('Not found.', 404);
    if (key === 'groups/' && method === 'GET')
      return json(paginate(d.groups.filter(g => t(g.name).toLowerCase().includes((query.get('search') || '').toLowerCase())), query, 50));
    if (key === 'groups/:id/' && method === 'GET')
      return d.groups.some(g => g.id === id) ? json(d.groups.find(g => g.id === id)) : error('Not found.', 404);
    if (key === 'groups/:id/members/' && method === 'GET')
      return json(people(query, d.groups.find(g => g.id === id)?.members || []));
    if (key === 'groups/entra-search/' && method === 'GET')
      return json({ results: [] });
    if (parts[0] === 'question-bank') {
      const view = (q: typeof d.questionBank[number]) => ({...q, owner_name: user.display_name, can_manage: true});
      if (key === 'question-bank/' && method === 'GET') {
        const term = (query.get('search') || '').trim().slice(0, 200).toLowerCase();
        const archived = query.get('archived');
        const rows = d.questionBank.filter(q =>
          (archived !== 'true' && archived !== 'false' || q.archived === (archived === 'true')) &&
          (!term || [q.description, q.category, q.language, q.topic, ...(q.tags || [])].some(v => v?.toLowerCase().includes(term))));
        if (!paged) return json(rows.map(view));
        const page = paginate(rows, query, 25);
        return json({...page, results: page.results.map(view)});
      }
      const existing = d.questionBank.find(q => q.id === id);
      if (!existing && key !== 'question-bank/') return error('Question not found.', 404);
      if (key === 'question-bank/:id/check/' && existing)
        return json({ points: questionPoints(existing, body.answer), maximum: existing.points });
      if (method === 'GET' && existing) return json(view(existing));
      const tags = body.tags ?? existing?.tags ?? [];
      if (!Array.isArray(tags) || tags.length > 20 || tags.some(t => typeof t !== 'string' ||
          !t.trim() || t.trim().length > 64 || /[,，\r\n]/.test(t))) return error('Invalid tags.');
      const unique = new Map<string, string>();
      for (const raw of tags) {
        const tag = raw.trim();
        if (!unique.has(tag.toLowerCase())) unique.set(tag.toLowerCase(), tag);
      }
      const row = {
        category: 'General training', archived: false, topic: '', language: '',
        ...existing, ...body, tags: [...unique.values()], updated_at: relative(now(), 0),
        id: existing?.id ?? Math.max(0, ...d.questionBank.map(q => q.id)) + 1,
      } as typeof d.questionBank[number];
      if (!row.description?.trim() || !Array.isArray(row.options) || !Array.isArray(row.solution) ||
          !['', 'en', 'zh-TW', 'es'].includes(row.language) || row.topic.length > 100 ||
          !validPoints(row.points, 10000) || (row.partial_grading && row.type !== 'multiple'))
        return error('Invalid question.');
      if (existing) Object.assign(existing, row);
      else d.questionBank.unshift(row);
      state.save();
      return json(view(row));
    }
    if (key === 'settings/curriculum/') {
      if (!user.access.system_admin) return error('Permission denied.', 403);
      const country = method === 'GET' ? query.get('country') : body.country;
      if (country !== 'TW' && country !== 'US') return error('Invalid country.');
      const items = options.curriculum?.[country];
      if (!items) return error(notAvailable, 503);
      const installed = d.starters[country];
      const catalogue = (created: number) => {
        const records = Object.fromEntries(Object.entries(installed).flatMap(([key, id]) => {
          const course = d.courses.find(row => row.id === id);
          if (!course) return [];
          const exams = d.exams.filter(row => row.courses.includes(id))
            .map(({id, title, published}) => ({id, title, published}));
          return [[key, {id, title: course.title, published: course.published, exams}]];
        }));
        return {items, installed: Object.keys(records), records, created};
      };
      if (method === 'GET') return json(catalogue(0));
      if ('required_training' in body && typeof body.required_training !== 'boolean') return error(notSaved);
      const ids = body.ids;
      if (!Array.isArray(ids) || !ids.length || method !== 'POST') return error('Invalid selection.');
      const selected = items.filter(item => ids.includes(item.id));
      if (selected.length !== ids.length) return error('Invalid selection.');
      let created = 0;
      const defaults = createData(now());
      for (const item of selected) {
        if (installed[item.id]) continue;
        const course = Math.max(...d.courses.map(row => row.id)) + 1;
        const exam = Math.max(...d.exams.map(row => row.id)) + 1;
        const question = Math.max(0, ...d.exams.flatMap(row => row.questions?.map(q => q.id || 0) || []));
        const blocks = item.lessons.flatMap(lesson => [
          { type: 'heading' as const, text: lesson.heading }, { type: 'text' as const, text: lesson.body },
        ]);
        d.courses.push({
          ...defaults.courses[0], id: course, title: item.title, description: item.summary,
          category: country === 'TW' ? '台灣職場' : 'US workplace', created_at: relative(now(), 0),
          blocks, duration_minutes: 15, cover: 'learning-skills', assessments: [], published: false,
        });
        const questions = item.questions.map((q, index): Question => ({
          id: question + index + 1, type: 'single', description: q.prompt, options: q.choices,
          solution: [q.answer], explanation: q.explanation, points: 20, position: index,
        }));
        d.exams.push({
          ...defaults.exams[0], id: exam, style:'standard', ...(body.required_training ? {requiredCourse:course} : {completionCourses:[course]}),
          shuffle_questions:true, title: item.title + (country === 'TW' ? '測驗' : ' quiz'),
          courses: [course], course_links: [{ id: course, title: item.title, can_remove: true }],
          description: '', audience: 'course', questions, question_count: questions.length, published: false,
          starts_at: null, ends_at: null, max_attempts: 2, pass_score: 80, duration_minutes: 10,
          attempts_remaining: 2, effective_attempt_limit: 2, available_to_me: false, shuffle_options: true,
        });
        installed[item.id] = course;
        created++;
      }
      return changed(catalogue(created));
    }
    if (key === 'settings/:section/') {
      for (const name of optionKeys) if (typeof body[name] === 'boolean') d.options[name] = body[name];
      return changed(siteSettings());
    }
    if (key === 'settings/' && method === 'GET')
      return json(siteSettings());
    function siteSettings() {
      return {
        options: d.options,
        organization: { name: 'Training System', organization_name: '', title: 'Training System', logo_url: null, languages: ['en', 'zh-TW', 'es'], languages_server: false }, sign_in: { provider: 'none', server: true, configured: false, domains: [], client_id: '', tenant_id: '' }, email: { provider: 'off', server: true, configured: false, from_email: '', host: '', port: 587, username: '', security: 'starttls' }
      };
    }
    if (key === 'directory/status/' && method === 'GET')
      return json({ configured: false, interval_hours: 0, last_run: null });
    if (key === 'email/' && method === 'GET')
      return json({
        ...paginate([], query), off: true, sender: '', configured: false, enabled: false, queued: 0, failed: 0, paused_until: null, pause_reason: '', sent_last_24_hours: 0, daily_limit: 100, daily_limit_reached: false
      });
    if (key === 'audit/' && method === 'GET')
      return json([]);
    if (key === 'readiness/' && method === 'GET')
      return json({ checks: [{ key: 'sign-in', label: 'Microsoft Entra configuration', status: 'off', detail: 'Not configured' }, { key: 'email', label: 'Company email configuration', status: 'off', detail: 'Email is off.' }] });
    if (key === 'invitations/' && method === 'GET')
      return json(paginate([], query));
    if (key === 'administration/' && method === 'GET')
      return json({
        courses: { total: d.courses.length, published: d.courses.filter(c => c.published).length }, exams: { total: d.exams.length, published: d.exams.filter(e => e.published).length }, people: { total: d.users.length, active: d.users.length }, pending_enrollments: d.enrollments.filter(e => e.status === 'pending').length, pending_reviews: d.attempts.filter(a => a.status === 'pending_review').length, enrollment_requests: d.courses.map(c => ({ course_id: c.id, course__title: c.title, count: ownRows(c.id).filter(e => e.status === 'pending').length })).filter(c => c.count), drafts: d.courses.filter(c => !c.published).map(c => ({ kind: 'course', id: c.id, title: c.title })), activity: []
      });
    if (key === 'dashboard/costs/' || key === 'dashboard/costs/:id/') {
      if (!user.access.system_admin) return error('Permission denied.', 403);
      const costs = d.costs ??= [];
      if (method === 'DELETE') {
        const item = costs.find(row => row.id === Number(parts[2]) && !row.voided);
        if (!item) return error('Not found.', 404);
        item.voided = true;
        return changed(null, 204);
      }
      if (method === 'POST') {
        const course = d.courses.find(row => row.id === Number(body.course));
        const {date, currency, description, key: nonce, kind} = body;
        const text = String(body.amount);
        if (!course || typeof description !== 'string' || !description.trim() || description.trim().length > 180
          || typeof nonce !== 'string' || !/^[0-9a-f-]{36}$/i.test(nonce)
          || (currency !== 'USD' && currency !== 'TWD') || (kind !== 'income' && kind !== 'expense')
          || !/^(0|[1-9]\d{0,8})(\.\d{1,2})?$/.test(text) || Number(text) <= 0
          || typeof date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(date)
          || !Number.isFinite(Date.parse(date)) || new Date(date).toISOString().slice(0,10) !== date
          || date < '1900-01-01' || date > '9998-12-31') return error('Invalid request.');
        const cents = Math.round(Number(text) * 100);
        const previous = costs.find(row => row.key === nonce);
        if (previous) return previous.voided || previous.course !== course.id || previous.cents !== cents
          || previous.date !== date || previous.currency !== currency || previous.kind !== kind
          || previous.description !== description.trim()
          ? error('This entry has already changed. Refresh and try again.', 409) : json({id: previous.id});
        const id = costs.length + 1;
        costs.push({id, date, cents, kind, currency, key: nonce, course: course.id, title: course.title,
          description: description.trim(), voided: false});
        return changed({id}, 201);
      }
      const year = query.get('year'), currency = query.get('currency'), page = Number(query.get('page') ?? 1);
      if (!year || !/^\d{4}$/.test(year) || +year < 1900 || +year > 9998 || !Number.isInteger(page)
        || page < 1 || page > 1000000 || !['USD','TWD'].includes(currency || '')) return error('Invalid date range.');
      const items = costs.filter(row => !row.voided && row.date.startsWith(year) && row.currency === currency)
        .sort((a,b) => b.date.localeCompare(a.date) || b.id - a.id);
      if (query.get('export') === 'csv') return reportCsv('training-costs.csv', [
        ['Date', 'Course', 'Description', 'Type', 'Currency', 'Amount'],
        ...items.map(row => [row.date, row.title, row.description, row.kind, row.currency, (row.cents / 100).toFixed(2)]),
      ]);
      const months = Array.from({length:12}, (_,i) => ({month:i + 1, income:0, expense:0}));
      for (const row of items) months[Number(row.date.slice(5,7)) - 1][row.kind] += row.cents;
      return json({total: items.length, items: items.slice((page - 1) * 25, page * 25),
        months: months.filter(row => row.income || row.expense)});
    }
    if (key === 'dashboard/' && method === 'GET') {
      const attempts = filteredAttempts(query), s = summary(attempts), department = query.get('department');
      const rows = d.enrollments.filter(e => !department || e.department === department || t(e.department) === department), users = d.users.filter(u => !department || u.department === department || t(u.department) === department), completed = rows.filter(e => e.progress === 100).length;
      const dates = [...new Set(attempts.filter(a => a.submitted_at).map(a => a.submitted_at!.slice(0, 10)))].sort();
      return json({
        people: users.length, courses: d.courses.length, enrollments: rows.length, completed, completion: rows.length ? Math.round(completed / rows.length * 100) : 0, pass_rate: s.pass_rate || 0, average_score: s.average_score || 0, graded_count: s.graded, pending: s.pending, employee_count: users.filter(u => u.employment === 'employee').length, contractor_count: users.filter(u => u.employment === 'contractor').length, days: Number(query.get('days')) || 30, trend: dates.map(day => { const selected = attempts.filter(a => a.submitted_at?.startsWith(day)); return { day, count: selected.length, average: summary(selected).average_score || 0 }; }), departments: d.departments.map(name => ({
          user__department: name, total: rows.filter(e => e.department === name).length, completed: rows.filter(e => e.department === name && e.progress === 100).length
        })), distribution: bands(attempts).map(b => b.count)
      });
    }
    if (key === 'scorm/:id/launch/' && method === 'POST') {
      const course = d.courses.find(c => c.package?.id === parts[1]);
      if (!course) return error('Not found.', 404);
      if (!visible(course) || !courseView(course).can_learn) return error('Permission denied.', 403);
      const history = d.scormActivity ??= [];
      const previous = history.find(r => r.course === course.id && r.user === user.id && r.saved_at);
      const suspend = previous?.status === 'incomplete' ? previous.suspend || '' : '';
      const nonce = crypto.randomUUID();
      const params = new URLSearchParams({nonce, package: parts[1]});
      if (state.review?.course === course.id && completion(course.id)) params.set('lesson', state.review.lesson);
      state.review = undefined;
      history.unshift({ id: (history[0]?.id || 0) + 1, course: course.id, user: user.id, started_at: relative(now(), 0),
        saved_at: null, status: 'not attempted', feedback: previous?.feedback || '', nonce, sequence: 0, suspend });
      return changed({ url: appPath('/scorm.html') + '#' + params, nonce, origin: options.origin || '' });
    }
    if (key === 'scorm/:id/commit/' && method === 'POST') {
      const course = d.courses.find(c => c.package?.id === parts[1]);
      if (!course)
        return error('Not found.', 404);
      if (!visible(course) || !courseView(course).can_learn) return error('Permission denied.', 403);
      const activity = d.scormActivity?.find(r => r.course === course.id && r.user === user.id);
      if (!activity?.nonce || activity.nonce !== body.nonce || typeof body.sequence !== 'number' ||
          !Number.isSafeInteger(body.sequence) || body.sequence <= activity.sequence) return error('Invalid player session.', 409);
      if (!body.cmi || typeof body.cmi !== 'object' || Array.isArray(body.cmi)) return error(notSaved, 400);
      const cmi = body.cmi as Record<string, unknown>;
      const field = (key: string) => typeof cmi[key] === 'string' ? cmi[key] as string : '';
      const row = register(course, user.id, null, true);
      const completed = ['passed', 'completed'].includes(field('cmi.core.lesson_status')) || field('cmi.completion_status') === 'completed';
      activity.sequence = body.sequence;
      activity.saved_at = relative(now(), 0);
      activity.status = completed ? 'completed' : 'incomplete';
      activity.suspend = completed ? '' : field('cmi.suspend_data').slice(0, 4096);
      const score = field('cmi.score.raw');
      activity.score = score && Number.isFinite(Number(score)) ? score : undefined;
      const success = field('cmi.success_status');
      activity.success = ['passed', 'failed'].includes(success) ? success : undefined;
      activity.interactions = [];
      for (let i = 0; i < 64; i++) {
        const prefix = 'cmi.interactions.' + i + '.';
        const id = field(prefix + 'id');
        if (!id) break;
        activity.interactions.push({id, description: field(prefix + 'description'),
          response: field(prefix + 'learner_response').replaceAll('[,]', ', '),
          result: field(prefix + 'result'), latency: field(prefix + 'latency')});
      }
      const measured = Number(field('cmi.progress_measure'));
      const progress = completed ? 100 : Number.isFinite(measured) ? Math.max(0, Math.min(99, Math.round(measured * 100))) : 0;
      activity.progress = progress;
      // Enrollment retains the highest attainment. The modal describes only the active run.
      row.progress = Math.max(row.progress_known !== false ? row.progress : 0, progress);
      row.progress_known = true;
      if (completed) row.completed_at ||= relative(now(), 0);
      return changed({ completed, progress, progress_known: true });
    }
    return error(method === 'GET' ? notAvailable : notSaved);
  };
  function publicAttempt(attempt: DemoAttempt, forReview = false) {
    const d = state.data;
    const active = attempt.status === 'in_progress';
    const reviewAvailable = !active && (forReview || !!state.data.exams.find(exam => exam.id === attempt.exam_id)?.allow_response_review);
    const results: NonNullable<Attempt['question_results']> = {};
    if (reviewAvailable) for (const q of attempt.questions) {
      const points = attempt.manual_grades[String(q.id)]?.points ?? questionPoints(q, attempt.answers[String(q.id)]);
      const result = points === null ? 'pending' : points === q.points ? 'correct' : points === 0 ? 'incorrect' : 'partial';
      if (forReview || d.options.review_all_questions || result === 'incorrect' || result === 'partial') results[String(q.id)] = result;
    }
    const visible = (key: string) => active || forReview || key in results;
    const questions = availableQuestions(attempt).flatMap((q, index) => {
      if (!visible(String(q.id))) return [];
      if (forReview) return [q];
      const {solution, answer_tolerances, answer_matching, grading_guide, explanation, ...question} = q;
      if (active) return [question];
      return [{...question, position: index + 1, explanation: attempt.status === 'graded' ? explanation : undefined}];
    });
    const study = reviewAvailable && !forReview && attempt.status === 'graded' && attempt.user_id === d.userId
      ? reviewLessons(attempt, results) : [];
    return {
      ...(study.length ? {study_links:study} : {}),
      ...attempt, run: undefined, review_available: reviewAvailable, question_results: results,
      manual_grades: Object.fromEntries(Object.entries(attempt.manual_grades).filter(([key]) => visible(key))),
      answers: Object.fromEntries(Object.entries(attempt.answers).filter(([key]) => visible(key)).map(([key, value]) => [
        key, typeof value === 'string' && attempt.id.startsWith('demo-result-') && attempt.questions.find(q => String(q.id) === key)?.type === 'essay' ? t(value) : value
      ])), server_time: relative(now(), 0), questions
    };
  }
  function reviewLessons(attempt: DemoAttempt, results: NonNullable<Attempt['question_results']>) {
    const exam = state.data.exams.find(e => e.id === attempt.exam_id);
    if (!exam?.published) return [];
    const missed = new Set(attempt.questions.filter(q => results[String(q.id)] === 'incorrect')
      .map(q => q.description));
    if (!missed.size) return [];
    for (const item of showcase) {
      const key = 'demo-' + item.slug;
      const course = state.data.courses.find(c => c.package?.id === key && exam.courses.includes(c.id));
      if (!course || !completion(course.id) || !visible(course) || !courseView(course).can_learn) continue;
      // The snapshot keeps canonical prompts through shuffling and translation.
      // Unrelated or rewritten questions have no inferred lesson.
      const paper = finals[key as keyof typeof finals];
      const chapters = new Set(paper.questions.filter(q => missed.has(q.prompt)).map(q => q.lesson));
      if (chapters.size) return item.chapters.flatMap((heading, i) => chapters.has(i + 1)
        ? [{title:heading.en, path:'/?course=' + item.slug + '&lesson=' + (i + 1)}] : []);
    }
    return [];
  }
  function filteredAttempts(query: URLSearchParams) {
    const days = Number(query.get('days')), department = query.get('department'), search = (query.get('search') || '').trim().toLowerCase();
    return state.data.attempts.filter(a => {
      const u = state.data.users.find(user => user.id === a.user_id);
      return ownAttempt(a) && (!query.get('number') || a.number === Number(query.get('number'))) && (!query.get('group') || !!state.data.groups.find(g => g.id === Number(query.get('group')))?.members.includes(a.user_id)) && (!query.get('outcome') || (query.get('outcome') === 'passed' ? a.passed === true : a.passed === false)) && (!query.get('exam') || a.exam_id === Number(query.get('exam'))) && (!query.get('status') || query.get('status') === 'all' || a.status === query.get('status')) && (!days || Date.parse(a.started_at) >= now() - days * 86400000) && (!department || [u?.department, t(u?.department || '')].includes(department)) && `${a.person} ${a.title} ${u?.username || ''} ${u?.email || ''} ${u?.employee_id || ''}`.toLowerCase().includes(search);
    });
  }
}
function bands(attempts: DemoAttempt[]) {
  return [[0, 60], [60, 70], [70, 80], [80, 90], [90, 101]].map(([lo, hi]) => ({ band: `${lo}–${hi === 101 ? 100 : hi - 1}`, count: attempts.filter(a => a.status === 'graded' && (a.score || 0) >= lo && (a.score || 0) < hi).length }));
}
