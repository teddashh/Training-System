import taiwan from '../../shared/curriculum/TW.json' with { type: 'json' };
import usa from '../../shared/curriculum/US.json' with { type: 'json' };
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import { createData, day } from './data.ts';
import { createState, storageKey } from './state.ts';
import { createRouter, questionPoints, scoreAttempt, routes, notSaved, notAvailable } from './router.ts';
import { restoredRoute } from './deepLink.ts';
import { reloadTarget, reloadApp } from './reload.ts';
import { demoFetch, blockedLink } from './api.ts';
import { examLearnerState } from '../src/examLearnerState.ts';
import { orderMyExams } from '../src/myExamsOrder.ts';
import { optionDefaults, optionKeys, type OptionValues } from '../src/options.ts';
import type { Attempt, Course, CourseSession, Dashboard, Exam, GeneralInvitation, Question, ResultsPage, User } from '../src/types.ts';
import type { EnrollmentPage, TrainingOverview } from '../src/simpleTraining.ts';

function setup(now = Date.now()) {
  const entries = new Map<string, string>();
  const storage = { getItem: (key: string) => entries.get(key) || null, setItem: (key: string, value: string) => { entries.set(key, value); }, removeItem: (key: string) => { entries.delete(key); } };
  const state = createState(storage, now);
  const route = createRouter(state, { curriculum:{TW:taiwan,US:usa}, now: () => now, appPath: path => '/Training-System/demo' + path });
  const runHeaders = new Map<string, Headers>();
  const revisions = new Map<string, number>();
  async function call<T = Record<string, unknown>>(path: string, method = 'GET', body = {}) {
    const [pathname, search] = path.split('?');
    const id = /^attempts\/([^/]+)\//.exec(pathname)?.[1];
    if (id && ['PATCH', 'POST'].includes(method)) body = {answer_revision: revisions.get(id), ...body};
    const response = route(method, pathname, new URLSearchParams(search), body, id ? runHeaders.get(id) : undefined);
    assert.equal(response.status, 200, `${method} ${path}: ${await response.clone().text()}`);
    const result = await response.json();
    if (typeof result.run === 'string') runHeaders.set(result.id, new Headers({'X-Attempt-Run': result.run}));
    if (typeof result.answer_revision === 'number') revisions.set(result.id, result.answer_revision);
    return result as T;
  }
  return { now, state, route, call, storage, entries };
}
test('fixtures keep local session and deadline times at every load hour, including DST boundaries', () => {
  const clock = (value: string) => {
    const date = new Date(value);
    return [date.getHours(), date.getMinutes(), date.getSeconds(), date.getMilliseconds()];
  };
  for (const month of [0, 2, 9, 10]) for (const offset of [0, 365, 3650]) for (let hour = 0; hour < 24; hour++) {
    const load = new Date(2026, month, 1, hour, 59, 59, 999);
    load.setDate(load.getDate() + offset);
    const now = load.getTime(), data = createData(now);
    assert.equal(data.users.length, 12); assert.equal(data.courses.length, 11); assert.equal(data.exams.length, 7);
    const expected = [[71, 7, 9, 0, 11, 0], [72, 14, 13, 30, 15, 30], [73, -7, 9, 0, 11, 0], [31, 3, 10, 0, 11, 0], [32, 10, 14, 0, 15, 0]];
    for (const [id, days, startHour, startMinute, endHour, endMinute] of expected) {
      const session = data.courses.flatMap(c => c.sessions).find(s => s.id === id)!;
      assert.deepEqual(clock(session.starts_at), [startHour, startMinute, 0, 0]);
      assert.deepEqual(clock(session.ends_at), [endHour, endMinute, 0, 0]);
      const date = new Date(now); date.setDate(date.getDate() + days);
      assert.equal(new Date(session.starts_at).toDateString(), date.toDateString());
      assert.equal(Date.parse(session.starts_at) > now, days > 0);
      assert.equal(Date.parse(session.ends_at) > now, days > 0);
      assert.deepEqual(clock(session.registration_opens_at!), [9, 0, 0, 0]);
      assert.deepEqual(clock(session.registration_closes_at!), [17, 0, 0, 0]);
    }
    assert.ok(data.assignments.every(a => Date.parse(a.due_at) > now));
    for (const assignment of data.assignments) assert.deepEqual(clock(assignment.due_at), [17, 0, 0, 0]);
    assert.ok(data.users.every(u => u.email.endsWith('@example.com')));
  }
});
test('only linked course finals default to standard mode, create and edit keep the style after restoring demo state', async () => {
  const {state, call, storage, now} = setup();
  assert.ok(state.data.exams.every(exam => exam.style === (exam.completionCourses?.length ? 'standard' : 'internal')));
  assert.ok(state.data.attempts.every(attempt => attempt.style === 'internal'));
  assert.equal((await call<Exam>('exams/1/')).style, 'internal');
  await call('guest/exchange/', 'POST', {token: 'demo-exam-link'});
  assert.equal((await call<Exam>('guest/exam/')).style, 'internal');
  const created = await call<Exam>('exams/', 'POST', {title: 'Style fixture', style: 'standard'});
  assert.equal(created.style, 'standard');
  assert.equal((await call<Exam>(`exams/${created.id}/`)).style, 'standard');
  await call(`exams/${created.id}/`, 'PATCH', {title: 'Edited fixture'});
  assert.equal((await call<Exam>(`exams/${created.id}/`)).style, 'standard');
  assert.equal(createState(storage, now).data.exams.find(exam => exam.id === created.id)?.style, 'standard');
  await call(`exams/${created.id}/`, 'PATCH', {style: 'internal'});
  const defaulted = await call<Exam>('exams/', 'POST', {title: 'Default fixture'});
  assert.equal(defaulted.style, 'internal');
  const restored = createState(storage, now);
  assert.equal(restored.data.exams.find(exam => exam.id === created.id)?.style, 'internal');
  assert.equal(restored.data.exams.find(exam => exam.id === defaulted.id)?.style, 'internal');
  const started = await call<Attempt>('exams/1/start/', 'POST');
  assert.equal(started.style, 'internal');
});
test('exam detail reads current editor fields independently of an earlier list response', async () => {
  const {call, route} = setup();
  const stale = (await call<Exam[]>('exams/'))[0];
  const settings = {
    title: 'Current editor fixture', style: 'standard', description: 'Synthetic instructions',
    courses: [1, 3], duration_minutes: 0, max_attempts: 2,
    retry_interval_minutes: 60, attempt_reset_minutes: 1440,
    allow_skip: false, allow_response_review: false, pass_score: 85, published: false,
    starts_at: '2026-12-09T13:00:00Z', ends_at: '2026-12-19T04:59:00Z',
    audience: 'people', allowed_users: [3], allowed_groups: [1], allowed_departments: ['Synthetic department'],
    shuffle_questions: true, shuffle_options: true, questions_per_attempt: 1,
    questions: [{ description: 'Updated synthetic question', type: 'single',
      options: ['Report', 'Ignore'], solution: [0], points: 100, position: 0 }],
  };
  await call(`exams/${stale.id}/`, 'PATCH', settings);
  const current = await call<Exam>(`exams/${stale.id}/`);
  assert.notEqual(stale.title, current.title);
  assert.equal(current.can_manage, true);
  for (const [field, value] of Object.entries(settings)) {
    if (field !== 'questions') assert.deepEqual(current[field as keyof Exam], value, field);
  }
  assert.deepEqual(current.questions?.map(({id, ...question}) => question), settings.questions);
  assert.deepEqual(current.course_links.map(course => course.id), settings.courses);
  assert.equal(route('GET', 'exams/999999/').status, 404);
});

test('standard demo sittings charge once, resume without a run and keep their style after the exam changes', async () => {
  const {call, route} = setup();
  await call('exams/1/', 'PATCH', {style: 'standard'});
  const started = await call<Attempt>('exams/1/start/', 'POST');
  assert.equal(started.style, 'standard');
  assert.equal(started.run, '');
  assert.equal((await call<Exam>('exams/1/')).attempts_used, 1);
  const answers = {[String(started.questions[0].id)]: 1};
  await call(`attempts/${started.id}/`, 'PATCH', {answers});
  const reloaded = await route('GET', `attempts/${started.id}/`).json();
  assert.equal(reloaded.left, undefined);
  assert.deepEqual(reloaded.answers, answers);
  await call('exams/1/', 'PATCH', {style: 'internal'});
  const resumed = await call<Attempt>('exams/1/start/', 'POST');
  assert.equal(resumed.style, 'standard');
  assert.equal(resumed.id, started.id);
  assert.equal(resumed.deadline, started.deadline);
  assert.deepEqual(resumed.answers, answers);
  await call(`attempts/${started.id}/`, 'POST', {answers});
  assert.equal((await call<Exam>('exams/1/')).attempts_used, 1);
});
test('same-day reload preserves timestamps and edits; a new local day discards saved state', async () => {
  const now = new Date(2026, 10, 13, 23, 50).getTime();
  const { state, storage, call } = setup(now);
  const attempt = await call<Attempt>('exams/1/start/', 'POST');
  state.switchView('learner');
  const restored = createState(storage, now + 5 * 60000);
  assert.deepEqual(restored.data, state.data);
  assert.equal(restored.data.attempts.at(-1)!.deadline, attempt.deadline);
  for (const later of [now + 15 * 60000, now + 180 * day]) {
    state.save();
    assert.deepEqual(createState(storage, later).data, createData(later));
    assert.equal(storage.getItem(storageKey), null);
  }
});
test('guest invitation starts with its own empty attempt history regardless of signed-in results', async () => {
  const {state, call} = setup();
  state.switchView('learner');
  const result = state.data.attempts.find(a => a.exam_id === 1 && a.user_id === state.data.userId)!;
  for (const passed of [false, true]) {
    Object.assign(result, {status: 'graded', passed, score: passed ? 100 : 0});
    const own = await call<Exam>('exams/1/');
    assert.equal(own.last_result?.passed, passed);
    for (const [path, method] of [['guest/exam/', 'GET'], ['guest/exchange/', 'POST']]) {
      const guest = await call<Exam & {remaining: number; invitation_remaining: number}>(path, method);
      assert.equal(guest.has_passed, false);
      assert.equal(guest.last_result, null);
      assert.equal(guest.active_attempt_id, null);
      assert.equal(guest.attempts_used, 0);
      assert.equal(guest.remaining, guest.invitation_remaining);
      assert.equal(guest.remaining, guest.attempts_remaining);
      assert.equal(examLearnerState(guest).state, 'ready');
    }
  }
});
test('general links list, create, reload, expire and revoke with persistent demo state', async () => {
  const { state, route, call, storage, now } = setup();
  const initial = await call<GeneralInvitation[]>('general-invitations/');
  assert.equal(initial.length, 1);
  assert.equal(initial[0].state, 'active');
  assert.equal(initial[0].participants, 0);
  assert.equal(initial[0].url, '/Training-System/demo/invite#demo-general-link');

  const response = route('POST', 'general-invitations/', undefined, { exam: 2, own_rules: true, max_attempts: 3, ends_at: new Date(now + 2 * day).toISOString(), attempt_reset_minutes: 0, retry_interval_minutes: 0 });
  assert.equal(response.status, 201);
  const created = await response.json() as GeneralInvitation;
  assert.equal(created.exam, 2);
  assert.equal(created.exam_title, state.data.exams[1].title);
  assert.equal(created.max_attempts, 3);
  assert.equal(created.ends_at, new Date(now + 2 * day).toISOString());
  assert.equal(created.created_at, new Date(now).toISOString());
  assert.equal(created.participants, 0);
  assert.equal(created.state, 'active');
  assert.equal(created.url, `/Training-System/demo/invite#${created.id}`);
  assert.deepEqual((await call<GeneralInvitation[]>('general-invitations/')).map(r => r.id), [created.id, initial[0].id]);
  const restored = createState(storage, now);
  assert.deepEqual(restored.data.generalInvitations, state.data.generalInvitations);

  const expiredRoute = createRouter(restored, { now: () => now + 3 * day });
  const expired = await expiredRoute('GET', 'general-invitations/').json() as GeneralInvitation[];
  assert.equal(expired[0].state, 'expired');
  assert.equal(expired[0].url, null);
  assert.equal(expired[1].state, 'active');
  assert.deepEqual(await call(`general-invitations/${created.id}/revoke/`, 'POST'), { ok: true });
  const disabled = (await call<GeneralInvitation[]>('general-invitations/'))[0];
  assert.equal(disabled.revoked, true);
  assert.equal(disabled.state, 'revoked');
  assert.equal(disabled.url, null);
  assert.equal(createState(storage, now).data.generalInvitations[0].revoked, true);
  assert.equal(route('POST', 'general-invitations/missing/revoke/').status, 404);
  assert.equal(route('POST', 'general-invitations/', undefined, { exam: 2, max_attempts: 0, days: 2 }).status, 400);
});
test('general link routes require manager access', async () => {
  const { state, route } = setup();
  for (const id of [null, 3]) {
    state.data.userId = id;
    for (const [method, path] of [['GET', 'general-invitations/'], ['POST', 'general-invitations/'], ['POST', 'general-invitations/demo-general-link/revoke/']]) {
      assert.equal(route(method, path).status, 403);
    }
  }
});
test('each course uses a distinct existing product cover', () => {
  const covers = JSON.parse(readFileSync(new URL('../../shared/brand/covers.json', import.meta.url), 'utf8')) as { id: string }[];
  const selected = createData().courses.map(course => course.cover);
  assert.equal(new Set(selected).size, selected.length);
  assert.ok(selected.every(id => covers.some(cover => cover.id === id)));
});
test('sign in accepts any credentials, signs out and preserves the selected view', async () => {
  const { state, call, storage, entries } = setup();
  await call('auth/logout/', 'POST');
  assert.equal((await call('auth/session/')).user, null);
  const first = await call<{ user: { id: number } }>('auth/login/', 'POST', { identifier: 'a visitor', password: 'anything' });
  assert.equal(first.user.id, 1);
  state.switchView('learner');
  await call('auth/logout/', 'POST');
  const second = await call<{ user: { id: number } }>('auth/login/', 'POST', { identifier: 'another visitor', password: 'anything' });
  assert.equal(second.user.id, 3);
  assert.equal(createState(storage).data.userId, 3);
  assert.ok(!entries.get(storageKey)!.includes('anything'));
  assert.equal((await call('auth/session/')).demo_mode, true);
  state.reset(); assert.equal(state.data.userId, 1);
});
test('training people list filters before pagination and reports unfiltered status totals', async () => {
  const { call } = setup();
  const first = await call<EnrollmentPage>('courses/7/enrollments/?page_size=3&page=1');
  const second = await call<EnrollmentPage>('courses/7/enrollments/?page_size=3&page=2');
  assert.equal(first.count, 11); assert.equal(first.results.length, 3);
  assert.equal(new Set([...first.results, ...second.results].map(r => r.id)).size, 6);
  const pending = await call<EnrollmentPage>('courses/7/enrollments/?status=pending&page_size=1&page=2');
  assert.equal(pending.count, 2); assert.equal(pending.results[0].status, 'pending');
  assert.equal(pending.counts.all, 11);
  const search = await call<EnrollmentPage>('courses/7/enrollments/?search=taylor');
  assert.equal(search.count, 1); assert.equal(search.results[0].person, 'Taylor Lin');
  const attendance = await call<EnrollmentPage>('courses/7/enrollments/?attendance=present');
  assert.equal(attendance.count, 3);
  const last = await call<EnrollmentPage>('courses/7/enrollments/?page=999&page_size=3');
  assert.equal(last.page, 4); assert.equal(last.results.length, 2);
});
test('learner cancellation and session switching update seats and survive reload', async () => {
  const { state, call, storage } = setup(); state.switchView('learner');
  const before = await call<Course>('courses/7/');
  assert.equal(before.enrollment?.status, 'pending');
  await call('courses/7/cancel-registration/', 'POST');
  assert.equal((await call<Course>('courses/7/')).sessions[0].remaining, before.sessions[0].remaining + 1);
  await call('courses/7/enroll/', 'POST', { session: 72 });
  let course = await call<Course>('courses/7/');
  assert.equal(course.enrollment?.session?.id, 72); assert.equal(course.enrollment?.status, 'pending');
  await call('courses/7/enroll/', 'POST', { session: 71 });
  course = await call<Course>('courses/7/');
  assert.equal(course.enrollment?.session?.id, 71);
  assert.equal(createState(storage).data.enrollments.find(e => e.course === 7 && e.user_id === 3)?.session?.id, 71);
});
test('admin roster dry run, add, approve, remove and attendance keep overview counts consistent', async () => {
  const { call, state, route } = setup();
  const body = { session: 71, people: [2], text: 'nobody@example.com', dry_run: true };
  const initial = state.data.enrollments.length;
  const dry = await call<{ rows: { outcome: string }[] }>('courses/7/roster/', 'POST', body);
  assert.deepEqual(dry.rows.map(r => r.outcome), ['added', 'not_found']); assert.equal(state.data.enrollments.length, initial);
  await call('courses/7/roster/', 'POST', { ...body, dry_run: false });
  assert.equal(state.data.enrollments.length, initial + 1);
  await call('courses/7/enrollments/3/review/', 'POST', { decision: 'approved' });
  const overview = await call<TrainingOverview>('courses/7/training/');
  assert.equal(overview.sessions[0].counts.pending, 1);
  await call('courses/7/enrollments/3/review/', 'POST', { decision: 'removed' });
  assert.equal((await call<TrainingOverview>('courses/7/training/')).sessions[0].counts.registered, overview.sessions[0].counts.registered - 1);
  const attendance = await call<{ counts: { absent: number; present: number } }>('courses/7/sessions/73/attendance/', 'POST', { enrollment: 10, attendance: 'absent' });
  assert.equal(attendance.counts.absent, 1); assert.equal(attendance.counts.present, 2);
  assert.equal(route('POST', 'courses/7/sessions/71/attendance/', undefined, { all_present: true, attendance: 'present' }).status, 400);
  await call('courses/8/', 'PATCH', { published: true }); assert.equal(state.data.courses[7].published, true);
});
test('demo participant review filters every response field and preserves staff inspection', async () => {
  const {state, call} = setup();
  state.data.options.review_all_questions = false;
  state.switchView('learner');
  const started = await call<Attempt>('exams/3/start/', 'POST');
  const attempt = state.data.attempts.find(row => row.id === started.id)!;
  attempt.questions[0].description = 'ZQ-CORRECT-ONLY-7731';
  attempt.questions[0].options[1] = 'ZQ-CORRECT-OPTION-7731';
  const answers = {'1': 1, '2': [0], '3': 'wrong', '4': '4', '5': '0.5', '6': ['Identify the equipment by its asset tag', 'Verify the inspection record for that unit', 'Record the release decision on the dispatch board'].map(step => attempt.questions[5].options.indexOf(step)), '7': 'Pending written response'};
  attempt.manual_grades = {'1': {points: 20, feedback: 'ZQ-HIDDEN-FEEDBACK-7731'}, '2': {points: 10, feedback: 'Choose all applicable actions.'}};
  const result = await call<Attempt>(`attempts/${attempt.id}/`, 'POST', {answers});
  assert.equal(result.review_available, true);
  assert.equal(result.question_count, 7);
  assert.deepEqual(result.questions.map(q => [q.id, q.position]), [[2, 2], [3, 3]]);
  assert.deepEqual(result.question_results, {'2': 'partial', '3': 'incorrect'});
  assert.deepEqual(result.answers, {'2': [0], '3': 'wrong'});
  assert.deepEqual(result.manual_grades, {'2': attempt.manual_grades['2']});
  for (const hidden of ['ZQ-CORRECT-ONLY-7731', 'ZQ-CORRECT-OPTION-7731', 'ZQ-HIDDEN-FEEDBACK-7731',
    'Pending written response', '"solution"', '"grading_guide"', '"answer_matching"', '"answer_tolerances"']) {
    assert.ok(!JSON.stringify(result).includes(hidden), hidden);
  }
  state.data.options.review_all_questions = true;
  const complete = await call<Attempt>(`attempts/${attempt.id}/`);
  assert.equal(complete.review_available, true);
  assert.equal(complete.question_count, 7);
  assert.deepEqual(complete.questions.map(q => [q.id, q.position]), [[1, 1], [2, 2], [3, 3], [4, 4], [5, 5], [6, 6], [7, 7]]);
  assert.deepEqual(complete.answers, answers);
  assert.deepEqual(complete.manual_grades, attempt.manual_grades);
  assert.deepEqual(complete.question_results, {'1': 'correct', '2': 'partial', '3': 'incorrect', '4': 'correct', '5': 'correct', '6': 'correct', '7': 'pending'});
  for (const field of ['solution', 'grading_guide', 'answer_matching', 'answer_tolerances']) {
    assert.ok(complete.questions.every(question => !(field in question)), field);
  }
  state.data.options.review_all_questions = false;
  for (const points of [10, 20]) {
    attempt.manual_grades['7'] = {points, feedback: 'Written feedback'};
    scoreAttempt(attempt);
    const graded = await call<Attempt>(`attempts/${attempt.id}/`);
    assert.deepEqual(graded.questions.map(q => q.position), points === 10 ? [2, 3, 7] : [2, 3]);
    assert.equal(graded.manual_grades['7']?.feedback, points === 10 ? 'Written feedback' : undefined);
  }
  state.data.exams[2].allow_response_review = false;
  for (const reviewAll of [false, true]) {
    state.data.options.review_all_questions = reviewAll;
    state.switchView('learner');
    const hidden = await call<Attempt>(`attempts/${attempt.id}/`);
    assert.equal(hidden.review_available, false);
    assert.deepEqual([hidden.questions, hidden.answers, hidden.manual_grades, hidden.question_results], [[], {}, {}, {}]);
    state.switchView('admin');
    const inspected = await call<Attempt>(`results/${attempt.id}/review/`);
    assert.deepEqual(inspected.questions, attempt.questions);
    assert.deepEqual(inspected.answers, answers);
    assert.deepEqual(inspected.manual_grades, attempt.manual_grades);
    assert.deepEqual(inspected.question_results, {'1': 'correct', '2': 'partial', '3': 'incorrect', '4': 'correct', '5': 'correct', '6': 'correct', '7': 'correct'});
  }
  const preview = await call<Attempt>('previews/demo-preview/review/');
  assert.deepEqual(preview.questions, state.data.attempts[0].questions);
});

test('demo perfect objective submission returns an available empty review', async () => {
  const {state, call} = setup();
  state.switchView('learner');
  const attempt = await call<Attempt>('exams/1/start/', 'POST');
  const result = await call<Attempt>(`attempts/${attempt.id}/`, 'POST', {answers: {'1': 1, '2': [0, 1, 3], '3': 'IT-64'}});
  assert.equal(result.score, 100);
  assert.equal(result.review_available, true);
  assert.deepEqual([result.questions, result.answers, result.question_results, result.manual_grades], [[], {}, {}, {}]);
});

test('exam objective types score from solutions; essay submissions await review', async () => {
  const { state, call, now } = setup(); state.switchView('learner');
  const all = state.data.exams[2].questions!;
  const correct: Record<string, unknown> = { '1': 1, '2': [3, 0, 1], '3': ' it-64 ', '4': '4', '5': '0.505', '6': [0, 1, 2] };
  for (const q of all.filter(q => q.type !== 'essay')) {
    assert.equal(questionPoints(q, correct[String(q.id)]), q.points, q.type);
    assert.equal(questionPoints(q, undefined), 0, `missing ${q.type}`);
  }
  assert.equal(questionPoints(all[3], '4.0'), 0);
  assert.equal(questionPoints(all[4], '0.52'), 0);
  assert.equal(questionPoints(all[4], '1/2'), 0);
  assert.equal(questionPoints(all[5], [2, 1, 0]), 0);
  assert.equal(questionPoints(all[1], [0, 1]), 0);
  for (const original of state.data.attempts) { const copy = structuredClone(original); scoreAttempt(copy); assert.equal(copy.score, original.score); }
  const attempt = await call<Attempt>('exams/1/start/', 'POST');
  assert.ok(attempt.questions.every(q => q.solution === undefined));
  const restarted = await call<Attempt>('exams/1/start/', 'POST'); assert.equal(restarted.id, attempt.id);
  assert.notEqual(restarted.run, attempt.run); assert.deepEqual(restarted.answers, {});
  await call(`attempts/${attempt.id}/`, 'PATCH', { answers: { '1': 1 } });
  assert.equal((await call<Attempt>(`attempts/${attempt.id}/`)).answer_revision, 2);
  const result = await call<Attempt>(`attempts/${attempt.id}/`, 'POST', { answers: { '1':correct['1'], '2':correct['2'], '3':correct['3'] } });
  assert.equal(result.score, 100); assert.equal(result.passed, true); assert.equal(result.status, 'graded');
  assert.equal((await call<Exam>('exams/1/')).last_result?.id, result.id);
  const essay = await call<Attempt>('exams/3/start/', 'POST');
  correct['6'] = ['Identify the equipment by its asset tag', 'Verify the inspection record for that unit', 'Record the release decision on the dispatch board'].map(step => essay.questions[5].options.indexOf(step));
  const pending = await call<Attempt>(`attempts/${essay.id}/`, 'POST', { answers: { ...correct, '7': 'A team meeting.' } });
  assert.equal(pending.status, 'pending_review'); assert.equal(pending.score, 80); assert.equal(pending.passed, null);
  const pendingView = await call<Exam>('exams/3/');
  assert.deepEqual(pendingView.last_result, {id: essay.id, status: 'pending_review', score: null, passed: null});
  assert.equal(pendingView.has_passed, false);
  assert.equal(examLearnerState(pendingView).state, 'retake');
  const personalExams = (await call<Exam[]>('exams/')).filter(e => e.available_to_me);
  assert.deepEqual(orderMyExams(personalExams, now).filter(e => e.id === 1 || e.id === 3).map(e => e.id), [3, 1]);
  const pendingAttempt = state.data.attempts.find(a => a.id === essay.id)!;
  state.data.attempts.splice(state.data.attempts.indexOf(pendingAttempt), 0,
    {...structuredClone(pendingAttempt), id: 'older-pass', status: 'graded', passed: true, score: 100});
  const afterPass = await call<Exam>('exams/3/');
  assert.equal(afterPass.has_passed, true);
  assert.equal(afterPass.last_result?.id, essay.id);
  assert.equal(examLearnerState(afterPass).state, 'completed');
});
test('zero-minute exams start without a deadline unless they have a closing time', async () => {
  for (const closing of [false, true]) {
    const { state, now } = setup();
    let clock = now;
    const exam = state.data.exams[0];
    exam.duration_minutes = 0;
    exam.ends_at = closing ? new Date(now + 60000).toISOString() : null;
    const route = createRouter(state, { now: () => clock });
    const started = route('POST', `exams/${exam.id}/start/`);
    assert.equal(started.status, 200);
    const attempt = await started.json() as Attempt;
    assert.equal(attempt.deadline, exam.ends_at);
    clock += closing ? 61000 : 2 * day;
    const headers = new Headers({'X-Attempt-Run': attempt.run!});
    const heartbeat = route('POST', `attempts/${attempt.id}/heartbeat/`, undefined, {}, headers);
    assert.equal(heartbeat.status, 200);
    const updated = await heartbeat.json() as Attempt;
    assert.equal(updated.deadline, exam.ends_at);
    assert.equal(updated.status, closing ? 'graded' : 'in_progress');
  }
});
test('cancelled sessions can be deleted, preserving detached registrations across reload', async () => {
  const { state, route, call, storage, now } = setup();
  const course = state.data.courses.find(c => c.id === 7)!;
  const session = course.sessions.find(s => s.id === 71)!;
  const rows = state.data.enrollments.filter(row => row.course === 7 && row.session?.id === 71);
  assert.equal(rows.length, 5);
  const statuses = ['approved', 'pending', 'cancelled', 'rejected', 'removed'] as const;
  rows.forEach((row, i) => { row.status = statuses[i]; });
  const revisions = rows.map(row => row.revision);
  const total = state.data.enrollments.length;
  const path = 'courses/7/sessions/71/';
  let response = route('DELETE', path);
  assert.equal(response.status, 400);
  assert.equal((await response.json()).detail, 'Cancel the session before deleting it.');
  session.cancelled = true;
  course.published = false;
  session.starts_at = new Date(now - 2 * day).toISOString();
  session.ends_at = new Date(now - day).toISOString();
  state.switchView('learner');
  assert.equal(route('DELETE', path).status, 403);
  state.switchView('admin');
  for (const evidence of [{ attendance: 'present' as const }, { attendance: 'absent' as const },
    { attended_at: new Date(now).toISOString() }, { completed_at: new Date(now).toISOString() }]) {
    Object.assign(rows[2], { attendance: '', attended_at: null, completed_at: null }, evidence);
    response = route('DELETE', path);
    assert.equal(response.status, 400);
    assert.equal((await response.json()).detail, 'This session has attendance records and cannot be deleted.');
    assert.ok(rows.every(row => row.session?.id === session.id));
  }
  Object.assign(rows[2], { attendance: '', attended_at: null, completed_at: null });
  response = route('DELETE', path);
  assert.equal(response.status, 204);
  assert.equal(await response.text(), '');
  assert.equal(state.data.enrollments.length, total);
  rows.forEach((row, i) => {
    assert.equal(row.session, null);
    assert.equal(row.status, i < 2 ? 'cancelled' : statuses[i]);
    assert.equal(row.revision, revisions[i] + 1);
  });
  assert.ok(!(await call<CourseSession[]>('courses/7/sessions/')).some(s => s.id === 71));
  assert.ok(!(await call<TrainingOverview>('courses/7/training/')).sessions.some(s => s.id === 71));
  assert.equal(route('DELETE', path).status, 404);
  const restored = createState(storage, now);
  assert.ok(!restored.data.courses.find(c => c.id === 7)!.sessions.some(s => s.id === 71));
  assert.ok(restored.data.enrollments.filter(row => rows.some(r => r.id === row.id)).every(row => row.session === null));
});
test('unsupported writes and downloads fail normally; only unknown paths warn', async () => {
  const { route } = setup();
  for (const [method, path] of [['POST', 'courses/'], ['PATCH', 'exams/1/'], ['PUT', 'settings/organization/'], ['POST', 'invitations/bulk/']]) {
    const response = route(method, path); assert.equal(response.status, 400); assert.equal((await response.json()).detail, notSaved);
  }
  assert.equal((await route('GET', 'courses/7/sessions/71/export/').json()).detail, notAvailable);
  const warnings: unknown[][] = [], original = console.warn;
  console.warn = (...args) => warnings.push(args);
  try { assert.equal(route('GET', 'missing/').status, 404); } finally { console.warn = original; }
  assert.deepEqual(warnings, [['[demo] unhandled', 'GET', 'missing/']]);
});
test('all advertised read routes respond; API authored text is translated at response time', async () => {
  const { state } = setup();
  const catalogue = { ...JSON.parse(readFileSync(new URL('../../shared/locales/messages.json', import.meta.url), 'utf8')), ...JSON.parse(readFileSync(new URL('./messages.json', import.meta.url), 'utf8')) };
  for (const language of ['en', 'zh-TW', 'es']) {
    const route = createRouter(state, { curriculum:{US:usa}, t: key => { if (key) assert.ok(catalogue[key]?.[language], `${language}: ${key}`); return catalogue[key]?.[language] || key; } });
    const preview = await createRouter(state)('POST','exams/1/marks/regrades/',undefined,
      {scope:'exam',action:'rescore',reason:'Review'}).json();
    for (const entry of routes.filter(r => r.read)) {
      const path = entry.pattern.replace('courses/:id/lessons/', 'courses/6/lessons/').replace(':lesson', '1').replace('regrades/:record/', 'regrades/' + preview.id + '/').replace(':material','7').replace(':enrollment', '3').replace(':session', '73').replace(':id', entry.pattern.startsWith('attempts') || entry.pattern.startsWith('results/') ? 'demo-result-1' : entry.pattern.startsWith('courses') ? '7' : '1');
      const protectedGuest=path==='guest/training/'||path.startsWith('guest/materials/');
      const query = path === 'settings/curriculum/' ? new URLSearchParams('country=US')
        : path === 'dashboard/costs/' ? new URLSearchParams('year=2026&currency=USD') : undefined;
      const response = route('GET', path, query, undefined, new Headers({'X-Material-Viewer':'1'}));
      assert.equal(response.status, protectedGuest?403:path.endsWith('/view-status/')?204:200, path);
      if(response.status===204){assert.equal(await response.text(),'');continue;}
      if(response.headers.get('Content-Type')==='application/pdf'){assert.match(await response.text(),/^%PDF/);continue;}
      const body = await response.json();
      assert.notEqual(body?.detail, notAvailable, `missing implementation ${path}`);
    }
    // Exercise every fixture's detail, including localized lesson blocks and seeded essay answers.
    for (const course of state.data.courses) assert.equal(route('GET', `courses/${course.id}/`).status, 200);
    for (const exam of state.data.exams) assert.equal(route('GET', `exams/${exam.id}/`).status, 200);
    for (const attempt of state.data.attempts) assert.equal(route('GET', `results/${attempt.id}/review/`).status, 200);

  }
});
test('Pages redirect and restoration retain queries and fragments and reject outside paths', () => {
  const base = '/Training-System/demo/', origin = 'https://teddashh.github.io';
  let destination = '', hidden = false;
  function redirect(pathname: string, search = '', hash = '') {
    destination = '';
    const documentElement = { hidden: false };
    runInNewContext(readFileSync(new URL('./redirect.js', import.meta.url), 'utf8'), { URL, encodeURIComponent, document: { currentScript: { src: origin + base + 'redirect.js' }, documentElement }, window: { location: { pathname, search, hash, replace: (url: string) => { destination = url; } } } });
    hidden = documentElement.hidden;
    return destination;
  }
  assert.equal(redirect('/Training-System/about/'), ''); assert.equal(hidden, false);
  assert.equal(redirect(base), ''); assert.equal(hidden, false);
  const next = redirect(base + 'register', '?source=demo', '#demo-forklift-link');
  assert.equal(hidden, true);
  assert.equal(restoredRoute(new URL(next, origin).search, base, origin), base + 'register?source=demo#demo-forklift-link');
  const target=base+'authoring?course=12&action=edit';
  assert.equal(restoredRoute('?lang=es&route='+encodeURIComponent(target+'#quiz'),base,origin),
    target+'&lang=es#quiz');
  assert.equal(restoredRoute('?route='+encodeURIComponent(target+'&lang=zh-TW'),base,origin),target+'&lang=zh-TW');
  for (const route of ['//example.com/', '/outside/', base + '../outside/', '/Training-System/demonstration/']) assert.equal(restoredRoute('?route=' + encodeURIComponent(route), base, origin), null);
});

test('fetch shim preserves non-API requests and routes Request bodies, filters and aborts locally', async () => {
  const { route } = setup();
  const passthrough: string[] = [];
  const original: typeof fetch = async input => {
    const request = input as Request;
    passthrough.push(await request.text());
    return new Response('asset');
  };
  const origin = 'https://teddashh.github.io', base = '/Training-System/demo/';
  const fetch = demoFetch(original, route, origin + base, base + 'api/');
  const external = new Request('https://example.com/api/other/', { method: 'POST', body: 'untouched' });
  assert.equal(await (await fetch(external)).text(), 'asset'); assert.deepEqual(passthrough, ['untouched']);
  const request = new Request(origin + base + 'api/auth/login/', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ identifier: 'learner2@example.com', password: 'anything' }) });
  assert.equal((await (await fetch(request)).json()).user.id, 3);
  const response = await fetch(base + 'api/courses/7/');
  assert.equal((await response.json()).enrollment.person, 'Taylor Lin');
  const signal = AbortSignal.abort();
  await assert.rejects(fetch(base + 'api/auth/session/', { signal }), { name: 'AbortError' });
  assert.equal(passthrough.length, 1);
  const link = (href: string, download = false) => ({ href, hasAttribute: () => download });
  for (const href of [base + 'api/results/export/', base + 'studio/#/app']) assert.equal(blockedLink(link(href), origin + base, base + 'api/', base + 'studio/'), true);
  assert.equal(blockedLink(link('blob:demo-calendar', true), origin + base, base + 'api/', base + 'studio/'), true);
  assert.equal(blockedLink(link(base + 'register#demo-forklift-link'), origin + base, base + 'api/', base + 'studio/'), false);
});

// Audited against the unavailable/unsaved lists: downloads, SSO links and mutation handlers
// run only after an explicit action. QuestionFigure mounts only when a figure exists;
// none of the fixtures has one, and figure upload remains an explicit refused action.
// These conditional reads must also succeed when restoring optional state or deep links.
const mountReads: [string, string, string, Record<string, unknown>?][] = [
  ['Invitations: general links', 'GET', 'general-invitations/'],
  ['Course settings /authoring/3?settings=1: materials', 'GET', 'courses/3/materials/'],
  ['Course settings /authoring/3?settings=1: assessments', 'GET', 'courses/3/assessments/'],
  ['Course settings /authoring/7?settings=1: materials', 'GET', 'courses/7/materials/'],
  ['Course settings /authoring/7?settings=1: assessments', 'GET', 'courses/7/assessments/'],
  ['Course settings: assessment choices', 'GET', 'exams/'],
  ['GuestExam: invitation page', 'GET', 'guest/exam/'],
  ['GuestExam: fragment exchange', 'POST', 'guest/exchange/', { token: 'demo-exam-link' }],
  ['useAttemptSession: saved preview', 'GET', 'previews/demo-preview/'],
  ['useAttemptSession: preview timing', 'GET', 'previews/demo-preview/heartbeat/'],
  ['ReviewModal: preview review', 'GET', 'previews/demo-preview/review/'],
  ['AttemptEvidence: preserved submission', 'GET', 'attempts/demo-result-1/reopenings/demo-reopening/'],
  ['MarksImport: restored receipt', 'GET', 'exams/1/marks/imports/demo-marks/'],
  ['MarksImport: history', 'GET', 'exams/1/marks/imports/'],
  ['Assignments: selected-group count effect', 'POST', 'assignments/group-preview/', { groups: [1, 2] }],
];
test('named screen/dialog mount-time reads return 200 without saving changes', async () => {
  const { state, route } = setup();
  const before = JSON.stringify(state.data);
  for (const [name, method, path, body] of mountReads) {
    const response = route(method, path, undefined, body);
    assert.equal(response.status, 200, name);
    const data = await response.json();
    assert.equal(data.detail, undefined, name);
    if (path.endsWith('/materials/')) { assert.equal(data.length,1); assert.equal(data[0].access,'download'); assert.equal(data[0].timing,'always'); }
    if (path.endsWith('/assessments/')) assert.ok(Array.isArray(data.linked) && Array.isArray(data.available));
    if (path === 'assignments/group-preview/') assert.deepEqual(data, { people: 8, within_limit: true });
    if (path === 'exams/1/marks/imports/demo-marks/') assert.ok(Array.isArray(data.changes) && Array.isArray(data.outcomes) && !data.can_apply);
  }
  assert.equal(JSON.stringify(state.data), before);
  state.data.userId = null;
  assert.equal(route('GET', 'guest/exam/').status, 200);
  assert.equal(route('POST', 'guest/exchange/', undefined, { token: 'demo-exam-link' }).status, 200);
  assert.ok(state.data.exams.every(e => e.questions?.every(q => !q.figure)));
  assert.ok(state.data.attempts.every(a => a.questions.every(q => !q.figure)));
});

test('reloadTarget and reloadApp reload at the base URL and replace with ?route= on nested routes', () => {
  const base = '/Training-System/demo/';
  assert.equal(reloadTarget(base, '?x=1', '#h', base), null);
  assert.equal(reloadTarget(base + 'authoring/7', '?tab=people', '#top', base), base + '?route=' + encodeURIComponent(base + 'authoring/7?tab=people#top'));
  let reloaded = 0, replaced = '';
  reloadApp({ pathname: base, search: '', hash: '', reload: () => { reloaded++; }, replace: url => { replaced = String(url); } }, base);
  assert.equal(reloaded, 1); assert.equal(replaced, '');
  reloadApp({ pathname: base + 'authoring/7', search: '', hash: '', reload: () => { reloaded++; }, replace: url => { replaced = String(url); } }, base);
  assert.equal(reloaded, 1); assert.equal(replaced, base + '?route=' + encodeURIComponent(base + 'authoring/7'));
});

test('question-bank returns 7 active questions with archived: false and full bank fields', async () => {
  const { call } = setup();
  const questions = await call<(Question & { category: string; archived: boolean; owner_name: string; can_manage: boolean; updated_at: string })[]>('question-bank/');
  assert.equal(questions.length, 7);
  assert.equal(questions.filter(q => q.archived === false).length, 7);
  assert.equal(questions.filter(q => q.archived === true).length, 0);
  for (const q of questions) {
    assert.equal(q.category, 'Core training');
    assert.equal(typeof q.owner_name, 'string');
    assert.equal(q.can_manage, true);
    assert.equal(typeof q.updated_at, 'string');
    assert.ok(Array.isArray(q.answer_tolerances));
    assert.ok(Array.isArray(q.answer_matching));
  }
});

test('exams/link-options returns courses by default, quizzes when ?quizzes=1, and exam course_links carry linked course id and title', async () => {
  const { call } = setup();
  const courses = await call<{ id: number; title: string; published: boolean }[]>('exams/link-options/');
  assert.equal(courses.length, 11);
  assert.deepEqual(courses[0], { id: 1, title: 'Information security & data privacy', published: true });
  const quizzes = await call<(Exam & { gated: boolean })[]>('exams/link-options/?quizzes=1');
  assert.equal(quizzes.length, 7);
  assert.equal(quizzes[1].title, 'Forklift safety quiz');
  assert.equal(quizzes[1].gated, true);
  const exam1 = await call<Exam>('exams/1/');
  assert.deepEqual(exam1.course_links, [{ id: 1, title: 'Information security & data privacy' }]);
});

test('people have employee_id E0001..E0012 and people lookups match email, username or employee ID trimmed and case-insensitively', async () => {
  const { state, call } = setup();
  assert.deepEqual(state.data.users.map(u => u.employee_id), Array.from({ length: 12 }, (_, i) => `E${String(i + 1).padStart(4, '0')}`));
  const checked = await call<{ rosters: { rows: { input: string; outcome: string; user?: number; name?: string }[] }[] }>('trainings/check-people/', 'POST', {
    rosters: [{ people: [], groups: [], text: '  e0002 \n LEARNER2@EXAMPLE.COM , demo.learner3 ' }],
  });
  assert.deepEqual(checked.rosters[0].rows.map(r => [r.user, r.name, r.outcome]), [
    [2, 'Jamie Chen', 'ready'],
    [3, 'Taylor Lin', 'ready'],
    [4, 'Sofia Huang', 'ready'],
  ]);
  const roster = await call<{ rows: { user?: number; name?: string; outcome: string }[] }>('courses/7/roster/', 'POST', {
    session: 71, people: [], text: '  e0002 ', dry_run: true,
  });
  assert.deepEqual(roster.rows.map(r => [r.user, r.name, r.outcome]), [[2, 'Jamie Chen', 'added']]);
  const users = await call<{ results: { id: number; display_name: string }[] }>('users/?search=%20e0002%20');
  assert.deepEqual(users.results.map(u => u.display_name), ['Jamie Chen']);
  const enrollments = await call<EnrollmentPage>('courses/7/enrollments/?search=%20e0003%20');
  assert.deepEqual(enrollments.results.map(r => r.person), ['Taylor Lin']);
});

test('POST courses/:id/complete marks text courses completed and rejects SCORM or empty courses', async () => {
  const { state, call, route } = setup();
  state.switchView('learner');
  assert.equal((await call<Course>('courses/5/')).progress, null);
  assert.deepEqual(await call<{ progress: number }>('courses/5/complete/', 'POST'), { progress: 100 });
  const completed = await call<Course>('courses/5/');
  assert.equal(completed.progress, 100);
  assert.equal(completed.progress_known, true);
  assert.ok(completed.enrollment?.completed_at);
  const scorm = route('POST', 'courses/4/complete/');
  assert.equal(scorm.status, 400);
  assert.equal((await scorm.json()).detail, 'SCORM completion must be reported by the player. Empty content cannot be completed.');
});

test('POST scorm/:id/commit records partial and completed SCORM progress on the enrollment', async () => {
  const { state, call } = setup();
  state.switchView('learner');
  const {nonce} = await call<{nonce:string}>('scorm/demo-digital-tools/launch/', 'POST');
  const slide2 = await call<{ completed: boolean; progress: number; progress_known: boolean }>('scorm/demo-digital-tools/commit/', 'POST', {
    nonce, sequence: 1,
    cmi: { 'cmi.core.lesson_status': 'incomplete', 'cmi.progress_measure': String(2 / 3) },
  });
  assert.deepEqual(slide2, { completed: false, progress: 67, progress_known: true });
  assert.equal((await call<Course>('courses/4/')).progress, 67);
  const slide3 = await call<{ completed: boolean; progress: number; progress_known: boolean }>('scorm/demo-digital-tools/commit/', 'POST', {
    nonce, sequence: 2,
    cmi: { 'cmi.core.lesson_status': 'completed', 'cmi.progress_measure': '1' },
  });
  assert.deepEqual(slide3, { completed: true, progress: 100, progress_known: true });
  const course = await call<Course>('courses/4/');
  assert.equal(course.progress, 100);
  assert.ok(course.enrollment?.completed_at);
});

test('courses without an enrollment serialize progress as null while enrolled courses use the enrollment progress', async () => {
  const { state, call } = setup();
  state.switchView('learner');
  const courses = await call<Course[]>('courses/');
  const byId = new Map(courses.map(c => [c.id, c]));
  assert.equal(byId.get(1)?.progress, 40);
  assert.equal(byId.get(2)?.progress, 100);
  assert.equal(byId.get(7)?.progress, 0);
  for (const id of [3, 4, 5, 6]) {
    assert.equal(byId.get(id)?.progress, null, `course ${id}`);
    assert.equal(byId.get(id)?.progress_known, true, `course ${id}`);
  }
});

test('Forklift quiz attempts, roster quiz statuses, overview counts, and session-end gating are consistent', async () => {
  const { now, state, call, route } = setup();
  const exam2Attempts = state.data.attempts.filter(a => a.exam_id === 2);
  assert.deepEqual(exam2Attempts.map(a => [a.user_id, a.score, a.passed, a.status]), [
    [10, 100, true, 'graded'],
    [11, 90, true, 'graded'],
    [12, 80, true, 'graded'],
  ]);
  const otherAttempts = state.data.attempts.filter(a => a.exam_id !== 2);
  assert.ok(otherAttempts.every(a => [1, 3].includes(a.exam_id) && a.user_id >= 3 && a.user_id <= 9));
  assert.ok(otherAttempts.filter(a => a.status === 'graded' && a.passed === false).length >= 2);

  const overview = await call<TrainingOverview>('courses/7/training/');
  assert.equal(overview.quizzes[0].participation.passed, 3);
  // As the real overview: only approved participants count, and a quiz open to everyone is not gated.
  assert.equal(overview.people, 9);
  assert.equal(overview.quizzes[0].gated, true);
  // The option on the Training page: on opens the quiz before the session ends, off restores the wait.
  assert.deepEqual([overview.quizzes[0].gateable, overview.quizzes[0].allow_before_session_end], [true, false]);
  for (const allow of [true, false]) {
    await call('courses/7/assessments/', 'PATCH', { exam: overview.quizzes[0].id, allow_before_session_end: allow });
    const quiz = (await call<TrainingOverview>('courses/7/training/')).quizzes[0];
    assert.deepEqual([quiz.gateable, quiz.allow_before_session_end, quiz.gated], [true, allow, !allow]);
    const linked = (await call<Course>('courses/7/')).assessments.find(row => row.id === quiz.id)!;
    assert.deepEqual([linked.allow_before_session_end, linked.gated], [allow, !allow]);
  }
  assert.equal(route('PATCH', 'courses/7/assessments/', new URLSearchParams(), { exam: overview.quizzes[0].id }).status, 400);
  assert.equal(route('PATCH', 'courses/7/assessments/', new URLSearchParams(), { exam: 999999, allow_before_session_end: true }).status, 400);
  const online = await call<TrainingOverview>('courses/3/training/');
  assert.equal(online.people, 0);
  assert.deepEqual(online.quizzes.map(q => [q.title, q.gated, q.participation]), [['Workplace skills assessment', false, { started: 0, passed: 0 }]]);
  const enrollments = await call<EnrollmentPage>('courses/7/enrollments/');
  const passedPeople = enrollments.results.filter(r => r.quiz === 'passed').map(r => r.person);
  const results = await call<ResultsPage>('results/?exam=2');
  assert.deepEqual(passedPeople, ['Mia Tsai', 'Ethan Yang', 'Ava Hsu']);
  assert.deepEqual(results.results.map(r => r.person), passedPeople);
  assert.ok(enrollments.results.filter(r => r.quiz !== 'passed').every(r => r.quiz === 'not_started'));

  // Alex Morgan (userId 1, approved for future session 71) and Taylor Lin (userId 3, pending for future session 72)
  for (const userId of [1, 3]) {
    state.data.userId = userId;
    const exams = await call<Exam[]>('exams/');
    const exam2 = exams.find(e => e.id === 2)!;
    if (userId === 3) assert.equal(exam2.available_to_me, false);
    else assert.notEqual(examLearnerState(exam2, now).state, 'ready');
    assert.equal(route('POST', 'exams/2/start/').status, 403);
  }
  // Mia Tsai (userId 10, approved for ended session 73)
  state.data.userId = 10;
  const exam2For10 = await call<Exam>('exams/2/');
  assert.equal(exam2For10.available_to_me, true);
  assert.equal(exam2For10.next_attempt_at, null);
});

test('all router percentages and averages are rounded to whole numbers with Math.round', async () => {
  const { call } = setup();
  const dash = await call<Dashboard>('dashboard/');
  for (const value of [dash.completion, dash.pass_rate, dash.average_score, ...dash.trend.map(t => t.average)]) {
    assert.equal(Number.isInteger(value), true, `dashboard value ${value}`);
  }
  const results = await call<ResultsPage>('results/');
  assert.equal(Number.isInteger(results.summary.average_score), true);
  assert.equal(Number.isInteger(results.summary.pass_rate), true);
  for (const id of [1, 2, 3]) {
    const insights = await call<{ summary: ResultsPage['summary']; questions: { average_points: number; full_credit_rate: number; answer_rate: number }[] }>(`exams/${id}/insights/`);
    if (insights.summary.average_score !== null) assert.equal(Number.isInteger(insights.summary.average_score), true);
    if (insights.summary.pass_rate !== null) assert.equal(Number.isInteger(insights.summary.pass_rate), true);
    for (const q of insights.questions) {
      assert.equal(Number.isInteger(q.average_points), true);
      assert.equal(Number.isInteger(q.full_credit_rate), true);
      assert.equal(Number.isInteger(q.answer_rate), true);
    }
  }
});


test('on-site completion follows the session end with optional attendance', async () => {
  const {now,state,call} = setup();
  state.data.userId = 10;
  const row = state.data.enrollments.find(e => e.user_id === 10 && e.course === 7)!;
  const course = state.data.courses.find(c => c.id === 7)!;
  const session = course.sessions.find(s => s.id === row.session?.id)!;
  row.attendance = ''; row.completed_at = null; row.progress = 0;
  session.ends_at = new Date(now - 1000).toISOString();
  let answer = await call<Course>('courses/7/');
  assert.equal(answer.progress, 100);
  assert.equal(answer.enrollment?.completed_at, session.ends_at);
  row.attendance = 'absent';
  answer = await call<Course>('courses/7/');
  assert.equal(answer.progress, 0);
  assert.equal(answer.enrollment?.completed_at, null);
  row.attendance = 'present'; session.ends_at = new Date(now + 1000).toISOString();
  answer = await call<Course>('courses/7/');
  assert.equal(answer.progress, 0);
});
test('starts never charge, restart uses the same row and number, and only submit counts', async () => {
  const {route, state} = setup();
  state.switchView('learner');
  const exam = state.data.exams[0];
  const call = async (method: string, path: string, body = {}, run = '') => {
    const response = route(method, path, undefined, body, new Headers({'X-Attempt-Run':run}));
    return {status: response.status, data: await response.json()};
  };
  const before = (await call('GET', `exams/${exam.id}/`)).data;
  const first = (await call('POST', `exams/${exam.id}/start/`)).data;
  assert.match(first.run, /^[a-f0-9]{32}$/);
  assert.equal((await call('GET', `exams/${exam.id}/`)).data.attempts_used, before.attempts_used);
  await call('PATCH', `attempts/${first.id}/`, {answers:{'1':0}, answer_revision:first.answer_revision}, first.run);
  const restarted = (await call('POST', `exams/${exam.id}/start/`)).data;
  assert.equal(restarted.id, first.id); assert.equal(restarted.number, first.number);
  assert.notEqual(restarted.run, first.run); assert.deepEqual(restarted.answers, {});
  assert.equal(restarted.answer_revision, first.answer_revision + 2);
  assert.equal((await call('GET', `exams/${exam.id}/`)).data.active_attempt_id, null);
  const left = (await call('GET', `attempts/${first.id}/`)).data;
  assert.deepEqual(Object.keys(left).sort(), ['exam_id','id','left','status','title']);
  assert.equal(left.left, true);
  assert.equal((await call('PATCH', `attempts/${first.id}/`, {}, first.run)).data.code, 'run_ended');
  assert.equal('run' in (await call('GET', `attempts/${first.id}/`, {}, restarted.run)).data, false);
  await call('POST', `attempts/${first.id}/`, {answers:{'1':1}, answer_revision:restarted.answer_revision}, restarted.run);
  const after = (await call('GET', `exams/${exam.id}/`)).data;
  assert.equal(after.attempts_used, before.attempts_used + 1);
  assert.equal(after.attempts_remaining, before.attempts_remaining - 1);
  await call('POST', `attempts/${first.id}/`, {}, restarted.run);
  assert.equal((await call('GET', `exams/${exam.id}/`)).data.attempts_used, after.attempts_used);
});
test('only a current run within grace expires into a submission; staff reads never finalize it', async () => {
  for (const delay of [60001, 180001]) {
    const {state, now} = setup();
    state.data.exams[0].duration_minutes = 1;
    let clock = now;
    const route = createRouter(state, {now:()=>clock});
    const started = await route('POST', 'exams/1/start/').json();
    const headers = new Headers({'X-Attempt-Run':started.run});
    await route('PATCH', `attempts/${started.id}/`, undefined, {answer_revision:0, answers:{'1':1}}, headers);
    clock += delay;
    assert.equal((await route('GET', `attempts/${started.id}/inspection/`).json()).status, 'in_progress');
    assert.equal((await route('GET', `attempts/${started.id}/`).json()).left, true);
    const response = route('POST', `attempts/${started.id}/heartbeat/`, undefined, {}, headers);
    assert.equal(response.status, delay === 60001 ? 200 : 409);
    const result = await response.json();
    assert.equal(delay === 60001 ? result.status : result.code, delay === 60001 ? 'graded' : 'run_expired');
  }
});
test('guest restarts without charging, submits once and ends the session idempotently', async () => {
  const {route, entries} = setup();
  const first = await route('POST','guest/exam/').json();
  const second = await route('POST','guest/exam/').json();
  assert.equal(first.id, second.id); assert.notEqual(first.run,second.run);
  const before = await route('GET','guest/exam/').json();
  await route('POST',`attempts/${second.id}/`,undefined,{answer_revision:second.answer_revision,answers:{}},new Headers({'X-Attempt-Run':second.run}));
  assert.equal((await route('GET','guest/exam/').json()).remaining,before.remaining-1);
  assert.ok(![...entries.values()].some(value=>value.includes(first.run)||value.includes(second.run)), 'run ids never enter demo storage');
  for (let i=0;i<2;i++) assert.deepEqual(await route('POST','guest/end/').json(),{ok:true});
  assert.equal(route('GET','guest/exam/').status,403);
  assert.equal(route('POST','guest/exchange/').status,200);
});
test('reopened submissions resume without a run and resubmission uses no extra attempt', async () => {
  const {state,call,route,now} = setup();
  const first = await call<Attempt>('exams/1/start/','POST');
  await call(`attempts/${first.id}/`,'POST',{answers:{'1':1}});
  const before = await call<Exam>('exams/1/');
  const row = state.data.attempts.find(a=>a.id===first.id)!;
  row.reopen_count = 1; row.status = 'in_progress'; row.deadline = new Date(now+60000).toISOString();
  const resumed = await call<Attempt>('exams/1/start/','POST');
  assert.equal(resumed.run,''); assert.deepEqual(resumed.answers,{'1':1});
  assert.equal((await call<Exam>('exams/1/')).active_attempt_id,first.id);
  const saved = await route('PATCH',`attempts/${first.id}/`,undefined,{answer_revision:row.answer_revision,answers:{'1':0}}).json();
  assert.equal(saved.answers['1'],0);
  assert.equal(route('PATCH',`attempts/${first.id}/`,undefined,{answer_revision:0,answers:{}}).status,409);
  await route('POST',`attempts/${first.id}/`,undefined,{answer_revision:saved.answer_revision,answers:saved.answers});
  assert.equal((await call<Exam>('exams/1/')).attempts_used,before.attempts_used);
});

test('only submitted attempts start a waiting period; an open sitting can restart without waiting', async () => {
  const {state, route} = setup();
  state.switchView('learner');
  state.data.exams[0].retry_interval_minutes = 60;
  const start = async () => route('POST', 'exams/1/start/').json();
  const first = await start();
  assert.ok(first.run);
  assert.equal((await route('GET', 'exams/1/').json()).next_attempt_at, null);
  const restarted = await start();
  assert.equal(restarted.id, first.id);
  assert.notEqual(restarted.run, first.run);
  await route('POST', `attempts/${restarted.id}/`, undefined, {answer_revision:restarted.answer_revision, answers:{}}, new Headers({'X-Attempt-Run':restarted.run}));
  assert.ok((await route('GET', 'exams/1/').json()).next_attempt_at);
  assert.equal(route('POST', 'exams/1/start/').status, 403);
});

test('lesson timing patches require a manager and leave unsupported course edits unsaved',async()=>{
  const {state,route,storage,now}=setup();
  const course=state.data.courses.find(c=>c.id===3)!;
  const title=course.title;
  for(const content_timing of ['always','before','after','outside'] as const){
    assert.equal(route('PATCH','courses/3/',undefined,{content_timing}).status,200);
    assert.equal(createState(storage,now).data.courses.find(c=>c.id===3)!.content_timing,content_timing);
  }
  for(const body of [{content_timing:'before',title:'Edited title'},{content_timing:'after',published:true}]){
    const response=route('PATCH','courses/3/',undefined,body);
    assert.equal(response.status,400);assert.equal((await response.json()).detail,notSaved);
    assert.equal(course.title,title);assert.equal(course.content_timing,'outside');
  }
  assert.equal(route('PATCH','courses/3/',undefined,{content_timing:'unknown'}).status,400);
  assert.equal(course.content_timing,'outside');
  state.switchView('learner');
  const response=route('PATCH','courses/3/',undefined,{content_timing:'always'});
  assert.equal(response.status,403);assert.equal((await response.json()).detail,'Permission denied.');
  assert.equal(course.content_timing,'outside');
});
test('material order is returned and restored in the requested order, with manager-only writes',async()=>{
  const {state,route,storage,now}=setup();
  const added=await route('POST','courses/3/materials/',undefined,{title:'Second material',url:'https://example.test/guide'}).json();
  const order=[added.id,3];
  const response=route('POST','courses/3/materials/',undefined,{order});
  assert.equal(response.status,200);assert.deepEqual((await response.json()).map((row:{id:number})=>row.id),order);
  const restored=createRouter(createState(storage,now));
  assert.deepEqual((await restored('GET','courses/3/materials/').json()).map((row:{id:number})=>row.id),order);
  state.switchView('learner');
  for(const path of ['courses/3/materials/','courses/3/links/']){
    const refused=route('POST',path,undefined,{});
    assert.equal(refused.status,403);assert.equal((await refused.json()).detail,'Permission denied.');
  }
});
test('an untimed quiz in progress closes outside-quiz materials and before-quiz lessons',async()=>{
  const {state,route}=setup();
  state.switchView('learner');
  assert.equal(route('POST','courses/3/enroll/',undefined,{session:31}).status,200);
  state.data.attempts=state.data.attempts.filter(a=>a.user_id!==state.data.userId);
  const exam=state.data.exams[0];exam.courses.push(3);exam.style='standard';exam.duration_minutes=0;exam.ends_at=null;
  state.data.courses.find(c=>c.id===3)!.content_timing='before';
  state.data.materials.find(m=>m.id===3)!.timing='outside';
  assert.equal((await route('GET','courses/3/materials/').json())[0].available,true);
  const started=route('POST','exams/1/start/');
  assert.equal(started.status,200);assert.equal((await started.json()).deadline,null);
  const material=(await route('GET','courses/3/materials/').json())[0];
  assert.equal(material.state,'during');assert.equal(material.available,false);
  assert.equal((await route('GET','courses/3/').json()).lessons_state,'closed');
});
test('leaving an internal quiz keeps its materials and lessons closed until it has a result',async()=>{
  const {state,now}=setup();
  let clock=now;
  const route=createRouter(state,{now:()=>clock,appPath:path=>'/Training-System/demo'+path});
  state.switchView('learner');
  assert.equal(route('POST','courses/3/enroll/',undefined,{session:31}).status,200);
  state.data.attempts=state.data.attempts.filter(a=>a.user_id!==state.data.userId);
  const exam=state.data.exams[0];exam.courses.push(3);exam.style='internal';exam.duration_minutes=30;exam.ends_at=null;
  state.data.courses.find(c=>c.id===3)!.content_timing='outside';
  state.data.materials.find(m=>m.id===3)!.timing='outside';
  const material=async()=>(await route('GET','courses/3/materials/').json())[0];
  const lessons=async()=>(await route('GET','courses/3/').json()).lessons_state;
  assert.equal((await material()).available,true);
  const started=await route('POST','exams/1/start/').json();
  assert.equal(started.style,'internal');
  // Left for three hours, well past the sitting's own time: it was started, so it still counts.
  clock+=3*3600000;
  assert.equal((await route('GET',`attempts/${started.id}/`).json()).left,true);
  assert.deepEqual([(await material()).state,(await material()).available,await lessons()],['during',false,'during']);
  // The quiz closes without a submission: the sitting can no longer be taken up and stops counting.
  exam.ends_at=new Date(clock-60000).toISOString();
  assert.deepEqual([(await material()).state,await lessons()],['open','open']);
  // Open again: it counts again, until a result exists.
  exam.ends_at=null;
  assert.equal((await material()).state,'during');
  state.data.attempts.find(a=>a.id===started.id)!.status='graded';
  assert.deepEqual([(await material()).state,await lessons()],['open','open']);
});
test('material settings persist and the PDF viewer requires its header',async()=>{
  const {state,route,storage,now}=setup();
  let response=route('PATCH','courses/3/materials/3/',undefined,{access:'view',timing:'after'});
  assert.equal(response.status,200);
  const rows=await route('GET','courses/3/materials/').json();
  assert.equal(rows[0].access,'view');assert.equal(rows[0].timing,'after');
  assert.equal(createState(storage,now).data.materials[0].access,'view');
  assert.equal(route('GET','courses/3/materials/3/view/').status,403);
  response=route('GET','courses/3/materials/3/view/',undefined,undefined,new Headers({'X-Material-Viewer':'1'}));
  assert.equal(response.status,200);assert.equal(response.headers.get('Content-Type'),'application/pdf');assert.match(await response.text(),/^%PDF-1.4/);
  state.switchView('learner');
  assert.equal(route('POST','courses/3/enroll/',undefined,{session:31}).status,200);
  state.data.attempts=state.data.attempts.filter(a=>a.user_id!==state.data.userId);
  const exam=state.data.exams[0];exam.courses.push(3);
  state.data.courses[2].content_timing='after';
  const learnerRows=await route('GET','courses/3/materials/').json();
  assert.equal(learnerRows.length,1);assert.equal(learnerRows[0].available,false);assert.equal(learnerRows[0].state,'later');assert.equal(learnerRows[0].view_url,'');
  const before=await route('GET','courses/3/').json();assert.equal(before.lessons_state,'later');assert.deepEqual(before.blocks,[]);
  state.data.attempts.push({...structuredClone(state.data.attempts[0]),user_id:state.data.userId!,exam_id:exam.id,status:'graded',passed:false});
  const after=await route('GET','courses/3/materials/').json();assert.equal(after[0].available,true);assert.equal(after[0].download_url,'');assert.ok(after[0].view_url);
  // A released material must not release the scheduled lesson before the session starts.
  const scheduled = await route('GET', 'courses/3/').json();
  assert.equal(scheduled.can_learn, false);
  assert.deepEqual(scheduled.blocks, []);
  state.data.courses[2].sessions[0].starts_at = new Date(now - 60_000).toISOString();
  const lessons=await route('GET','courses/3/').json();assert.equal(lessons.lessons_state,'open');assert.ok(lessons.blocks.length);

});
test('demo video parts, cancellation, blob playback and status checks follow material access',async()=>{
  const {state,route}=setup(),base='courses/3/materials/';
  const file=new File([new Uint8Array(20000)],'synthetic.mp4',{type:'video/mp4'});
  const started=await route('POST',base+'uploads/',undefined,{filename:file.name,size:file.size}).json();
  assert.equal(started.part_size,16384);
  assert.equal(route('POST',base+'uploads/part/',undefined,{upload:started.upload,offset:1,part:file.slice(0,4)}).status,409);
  for(let offset=0;offset<file.size;offset+=started.part_size){
    assert.equal(route('POST',base+'uploads/part/',undefined,{upload:started.upload,offset,part:file.slice(offset,offset+started.part_size)}).status,200);
  }
  const finished=route('POST',base,undefined,{upload:started.upload,title:'Synthetic video',access:'view',timing:'always'});
  assert.equal(finished.status,201);const row=await finished.json();assert.match(row.stream_url,/^blob:/);
  let listed=(await route('GET',base).json()).find((m:{id:number})=>m.id===row.id);
  assert.match(listed.stream_url,/^blob:/);assert.equal(listed.view_url,'');assert.match(listed.view_status_url,/view-status\/$/);
  const status=base+row.id+'/view-status/',headers=new Headers({'X-Material-Viewer':'1'});
  assert.equal(route('GET',status).status,403);assert.equal(route('GET',status,undefined,undefined,headers).status,204);
  const bytes=await route('GET',base+row.id+'/download/').arrayBuffer();assert.equal(bytes.byteLength,file.size);
  state.switchView('learner');route('POST','courses/3/enroll/',undefined,{session:31});
  listed=(await route('GET',base).json()).find((m:{id:number})=>m.id===row.id);
  assert.equal(listed.download_url,'');assert.match(listed.stream_url,/^blob:/);
  assert.equal(route('GET',base+row.id+'/download/').status,403);
  state.switchView('admin');
  assert.equal(route('PATCH',base+row.id+'/',undefined,{access:'view',timing:'after'}).status,200);
  state.switchView('learner');
  listed=(await route('GET',base).json()).find((m:{id:number})=>m.id===row.id);
  assert.equal(listed.stream_url,'');assert.equal(route('GET',status,undefined,undefined,headers).status,403);
  state.switchView('admin');assert.equal(route('DELETE',base+row.id+'/').status,204);
  const cancelled=await route('POST',base+'uploads/',undefined,{filename:file.name,size:file.size}).json();
  assert.equal(route('DELETE',base+'uploads/',undefined,{upload:cancelled.upload}).status,204);
  assert.equal(route('POST',base,undefined,{upload:cancelled.upload,title:'Cancelled'}).status,400);
  assert.equal((await route('GET',base).json()).length,1);
});
test('training link verification, quiz selection, reload and disabling work in the demo',async()=>{
  const {state,route,storage,now}=setup();
  const response=route('POST','courses/3/links/',undefined,{materials:'always',max_attempts:2,days:90});
  assert.equal(response.status,201);const link=await response.json();
  for(const body of [{days:366},{max_attempts:0},{materials:'none'}])assert.equal(route('POST','courses/3/links/',undefined,body).status,400);
  assert.match(link.url,/\/join#/);assert.equal(link.materials,'always');
  const quiz=state.data.exams.find(e=>e.published)!;quiz.courses.push(3);
  assert.equal((await route('POST','guest/training/exchange/',undefined,{token:link.id}).json()).email_required,true);
  assert.equal(route('POST','guest/email/request/',undefined,{email:'visitor@example.test'}).status,200);
  const verified=await route('POST','guest/email/verify/',undefined,{code:'123456'}).json();
  assert.equal(verified.kind,'training');assert.equal(verified.lessons.state,'open');assert.equal(verified.materials.length,1);assert.ok(verified.quizzes.length);assert.equal(state.data.trainingLinks[0].participants,1);
  const selected=await route('POST','guest/training/quiz/',undefined,{exam:quiz.id}).json();assert.equal(selected.training,true);
  assert.equal((await route('GET','guest/exam/').json()).exam_id,quiz.id);
  const restored=createRouter(createState(storage,now));assert.equal((await restored('GET','guest/training/').json()).kind,'training');
  assert.equal(route('POST',`courses/3/links/${link.id}/revoke/`).status,200);
  assert.equal(route('GET','guest/training/').status,403);assert.equal(route('GET','guest/exam/').status,403);
});
test('general link materials default to per-material settings while existing links hide them',async()=>{
  const {route,state}=setup();assert.equal(state.data.generalInvitations[0].materials,'none');
  const result=await route('POST','general-invitations/',undefined,{exam:1}).json();assert.equal(result.materials,'set');
  const custom=await route('POST','general-invitations/',undefined,{exam:1,materials:'after'}).json();assert.equal(custom.materials,'after');
});

test('course duplication isolates exams, attachments and roster and obeys the feature switch',async()=>{
  const {state,route,storage,now}=setup();
  const source=structuredClone(state.data.exams[0]);
  const response=route('POST',`exams/${source.id}/duplicate/`);
  assert.equal(response.status,201);
  const copy=await response.json() as Exam;
  assert.notEqual(copy.id,source.id);assert.equal(copy.title,'Copy of '+source.title);
  assert.equal(copy.published,false);assert.deepEqual(copy.courses,[]);
  assert.equal(copy.attempts_used,0);assert.equal(copy.last_result,null);
  assert.equal(copy.questions?.length,source.questions?.length);
  assert.notEqual(copy.questions?.[0].id,source.questions?.[0].id);
  assert.deepEqual(state.data.exams.find(e=>e.id===source.id),source);
  assert.equal(createState(storage,now).data.exams.find(e=>e.id===copy.id)?.published,false);
  if(copy.questions?.[0])copy.questions[0].description='Synthetic edit';
  assert.deepEqual(state.data.exams.find(e=>e.id===source.id),source);
  const original=structuredClone(state.data.courses[6]);
  const weights = [{id:state.data.exams[1].id, weight:60}];
  state.data.gradePolicies[7] = {revision:1,policy:{name:'Scale',visible:true,ranges:[{minimum:0,label:'Band'}],
    course_weight:40, exams:weights}};
  const course=route('POST','courses/7/duplicate/');
  assert.equal(course.status,201);
  const draft=await course.json();
  assert.equal(draft.published,false);
  assert.equal(draft.enrollment,null);
  assert.equal(draft.enrolled_count,0);
  assert.deepEqual(draft.sessions,[]);
  assert.equal(draft.copied_exams.length,1);
  const saved=createState(storage,now).data;
  const exam=saved.exams.find(e=>e.id===draft.copied_exams[0].id)!;
  assert.deepEqual(exam.courses,[draft.id]);
  assert.equal(saved.gradePolicies[draft.id].policy?.visible,false);
  assert.deepEqual(saved.gradePolicies[draft.id].policy?.exams,[{id:exam.id,weight:60}]);
  assert.equal(exam.published,false);
  assert.notEqual(exam.questions![0].id,saved.exams[1].questions![0].id);
  assert.notEqual(saved.materials.find(m=>m.course===draft.id)!.id,saved.materials.find(m=>m.course===7)!.id);
  state.data.exams.find(e=>e.id===exam.id)!.questions![0].description='Edited copy';
  assert.notEqual(state.data.exams[1].questions![0].description,'Edited copy');
  assert.deepEqual(state.data.courses[6],original);
  state.data.options.duplicate=false;
  assert.equal(route('POST','courses/1/duplicate/').status,403);
  assert.equal(route('POST','exams/1/duplicate/').status,403);
  state.data.options.duplicate=true;
  state.switchView('learner');
  assert.equal(route('POST',`exams/${source.id}/duplicate/`).status,403);
});
test('the demo keeps only known site options that are switches, and refuses other settings', async () => {
  const { call, route } = setup();
  const saved = await call<{ options: Record<string, boolean> }>('settings/options/', 'PUT', { answer_legend: true, unknown: true, duplicate: 'no' });
  assert.equal(saved.options.answer_legend, true);
  assert.equal(saved.options.duplicate, true);
  assert.ok(!('unknown' in saved.options));
  assert.equal(route('PUT', 'settings/organization/', undefined, { name: 'Other' }).status, 400);
});
test('all nine demo switches save partial changes without replacing other option values', async () => {
  const { call, storage, now } = setup();
  const expected = optionDefaults();
  assert.deepEqual((await call<{ options: OptionValues }>('settings/')).options, expected);
  for (const key of optionKeys) {
    expected[key] = !expected[key];
    const saved = await call<{ options: OptionValues }>('settings/options/', 'PUT', { [key]: expected[key] });
    assert.deepEqual(saved.options, expected);
    assert.deepEqual((await call<{ options: OptionValues }>('auth/session/')).options, expected);
  }
  const restored = createRouter(createState(storage, now));
  assert.deepEqual((await restored('GET', 'settings/').json()).options, expected);
});

test('country packs add linked drafts once and protect the question key', async () => {
  const { call, route, state } = setup();
  const pack = await call<{items: {id:string}[]}>('settings/curriculum/?country=TW');
  assert.equal(pack.items.length, 12);
  const selection = {country: 'TW', ids: [pack.items[0].id]};
  assert.equal((await call('settings/curriculum/', 'POST', selection)).created, 1);
  assert.equal((await call('settings/curriculum/', 'POST', selection)).created, 0);
  const course = state.data.courses.at(-1)!;
  const exam = state.data.exams.at(-1)!;
  type Installed = {records: Record<string, {title:string; exams:{title:string}[]}>};
  const before = await call<Installed>('settings/curriculum/?country=TW');
  assert.deepEqual(before.records[selection.ids[0]], {
    id: course.id, title: course.title, published: false,
    exams: [{id: exam.id, title: exam.title, published: false}],
  });
  course.title = 'Revised course';
  exam.title = 'Revised quiz';
  const after = await call<Installed>('settings/curriculum/?country=TW');
  assert.equal(after.records[selection.ids[0]].title, course.title);
  assert.equal(after.records[selection.ids[0]].exams[0].title, exam.title);
  assert.deepEqual(exam.courses, [course.id]);
  assert.equal(course.published, false);
  assert.equal(exam.published, false);
  assert.equal(exam.questions?.length, 5);
  state.data.userId = 3;
  assert.equal(route('GET', 'settings/curriculum/', new URLSearchParams('country=TW')).status, 403);
});

test('learner and guest views exclude unpublished drafts, editor audiences and solutions', async () => {
  const { call, state, route } = setup();
  await call('settings/curriculum/', 'POST', { country: 'TW', ids: ['quality-hold'] });
  const course = state.data.courses.at(-1)!, exam = state.data.exams.at(-1)!;
  const guest = await call<Exam>('guest/exam/');
  assert.equal(guest.questions, undefined);
  assert.equal(guest.can_manage, false);
  state.switchView('learner');
  assert.equal(route('GET', 'question-bank/').status, 403);
  assert.equal(route('GET', 'exams/link-options/').status, 403);
  assert.equal(route('GET', 'exams/' + exam.id + '/').status, 404);
  assert.equal(route('GET', 'courses/' + course.id + '/').status, 404);
  assert.equal(route('POST', 'courses/' + course.id + '/enroll/').status, 404);
  const exams = await call<Exam[]>('exams/');
  assert.ok(exams.length);
  assert.ok(exams.every(row => row.published && !('questions' in row) && !('allowed_users' in row)));
  for (const row of await call<Course[]>('courses/')) {
    for (const linked of row.assessments) assert.equal('questions' in linked, false);
  }
  const attempt = state.data.attempts.find(a => a.user_id === state.data.userId)!;
  for (const url of ['results/' + attempt.id + '/review/', 'attempts/' + attempt.id + '/inspection/', 'previews/1/review/']) {
    assert.equal(route('GET', url).status, 403);
  }
});

test('curriculum explanations stay private until a graded visible review', async () => {
  const { call, state } = setup();
  await call('settings/curriculum/', 'POST', {country:'TW', ids:['quality-hold']});
  const exam=state.data.exams.at(-1)!;
  const explanation=exam.questions![0].explanation;
  assert.ok(explanation);
  exam.published = true;
  exam.allow_response_review = true;
  state.data.courses.at(-1)!.published = true;
  state.switchView('learner');
  await call('courses/'+exam.courses[0]+'/enroll/', 'POST');
  assert.equal((await call('courses/'+exam.courses[0]+'/complete/', 'POST')).progress,100);
  const attempt=await call<Attempt>('exams/'+exam.id+'/start/', 'POST');
  assert.equal(attempt.questions.some(q=>'explanation' in q), false);
  const done=await call<Attempt>('attempts/'+attempt.id+'/', 'POST', {answers:{}});
  assert.equal(done.questions.find(q=>q.id===exam.questions![0].id)?.explanation, explanation);
  exam.allow_response_review=false;
  assert.equal((await call<Attempt>('attempts/'+attempt.id+'/')).questions.length, 0);
});

test('bank trials persist independent labels, grade in isolation and require author access', async () => {
  const { call, route, state, storage, now } = setup();
  const count = state.data.attempts.length;
  const created = await call('question-bank/', 'POST', {
    type: 'single', description: 'Pick a station', category:'Assembly', options: ['A', 'B'],
    solution: [1], points: 8, tags: [' LINE 2 ', 'line 2', '機台'], language: 'zh-TW', topic: 'Assembly',
  });
  assert.deepEqual(created.tags, ['LINE 2', '機台']);
  const path = 'question-bank/' + created.id + '/';
  assert.deepEqual(await call(path + 'check/', 'POST', {answer:1}), {points:8, maximum:8});
  assert.deepEqual(await call(path + 'check/', 'POST', {answer:0}), {points:0, maximum:8});
  assert.equal(state.data.attempts.length, count);
  await call(path, 'PATCH', {archived:true});
  assert.equal(createState(storage, now).data.questionBank[0].archived, true);
  state.switchView('learner');
  assert.equal(route('POST', path + 'check/').status,403);
});

test('sampled attempts preserve authored order and count only assigned questions in analytics', async t => {
  const {state,call}=setup();
  const exam=state.data.exams[0];
  const authored=structuredClone(exam.questions!);
  state.data.attempts=[];
  exam.questions_per_attempt=2;
  exam.shuffle_options=true;
  t.mock.method(Math,'random',()=>0);
  const attempt=await call<Attempt>('exams/1/start/','POST');
  assert.deepEqual(attempt.questions.map(q=>q.id),[2,3]);
  const first=attempt.questions[0];
  assert.notDeepEqual(first.options,authored[1].options);
  const selected=[3,0,1].map(i=>first.options.indexOf(authored[1].options[i]));
  assert.equal(first.solution,undefined);
  const graded=await call<Attempt>('attempts/'+attempt.id+'/','POST',{answers:{'2':selected,'3':'IT-64'}});
  assert.equal(graded.score,100);
  const report=await call<{questions:{responses:number;full_credit:number}[]}>('exams/1/insights/');
  assert.deepEqual(report.questions.map(row=>[row.responses,row.full_credit]),[[0,0],[1,1],[1,1]]);
  assert.deepEqual(exam.questions,authored);
});

test('private course editors can create, rotate and use scoped invitations with real prerequisite checks', async () => {
  const { call, state, route, now } = setup();
  const body = {title:'Basics', published:true, hidden:false, blocks:[{type:'text', text:'Read this.'}]};
  const first = await call<Course>('courses/', 'POST', body);
  const second = await call<Course>('courses/', 'POST', {...body, title:'Advanced', prerequisite:first.id, hidden:true});
  const path = `courses/${second.id}/`;
  const link = path + 'registration-link/';
  assert.equal(route('PATCH', `courses/${first.id}/`, undefined, {prerequisite:second.id}).status, 400);
  assert.equal(route('PATCH', path, undefined, { enrollment_opens_at: new Date(now).toISOString(), enrollment_closes_at: new Date(now).toISOString() }).status, 400);
  const previous = (await call<{url:string}>(link, 'POST')).url.split('#')[1];
  const key = (await call<{url:string}>(link, 'POST', {rotate:true})).url.split('#')[1];
  state.switchView('learner');
  assert.equal(route('GET', path).status, 404);
  assert.equal(route('POST', 'registration/lookup/', undefined, {key:previous}).status, 404);
  await call('registration/lookup/', 'POST', {key});
  assert.equal((await call<Course>(path)).enrollment_block, 'prerequisite');
  assert.equal(route('POST', path + 'enroll/').status, 403);
  await call(`courses/${first.id}/complete/`, 'POST');
  assert.equal((await call<Course>(path)).can_learn, false);
  await call(path + 'enroll/', 'POST');
  assert.equal((await call<Course>(path)).can_learn, true);
});

test('SCORM review keeps sessions and instructor feedback scoped to the active learner', async () => {
  const { state, call, route } = setup();
  state.switchView('learner');
  const path = 'courses/4/scorm-sessions/';
  assert.equal(route('GET', path).status, 403);
  const {nonce} = await call<{nonce:string}>('scorm/demo-digital-tools/launch/', 'POST');
  await call('scorm/demo-digital-tools/commit/', 'POST', {
    nonce, sequence: 1, cmi: { 'cmi.core.lesson_status': 'completed' },
  });
  const own = await call<{items: {id:number, status:string}[]}>(path + '?mine=1');
  assert.equal(own.items.length, 1);
  assert.equal(own.items[0].status, 'completed');
  const message = {session: own.items[0].id, feedback: 'Please revisit the last lesson'};
  assert.equal(route('POST', path, undefined, message).status, 403);
  state.switchView('admin');
  await call(path, 'POST', message);
  assert.equal((await call<{items:unknown[]}>(path + '?mine=1')).items.length, 0);
  state.switchView('learner');
  const reloaded = await call<{items:{feedback:string}[]}>(path + '?mine=1');
  assert.equal(reloaded.items[0].feedback, message.feedback);
});

test('CSV enrollment in the demo is previewable, atomic, admin-only and never sends email', async () => {
  const {call, state, route} = setup();
  const total = state.data.users.length;
  const csv = 'firstname,lastname,email,username,password,institute,department,roll_no,remove\n"Lin, Mei",Tan,import@example.test,csv-new,,Taiwan,Operations,,false';
  const body = {course:1, csv, notify:true};
  const path = 'users/import/';
  const preview = await call<{valid:boolean}>(path, 'POST', body);
  assert.equal(preview.valid, true);
  assert.equal(state.data.users.length, total);
  const bad = await call<{valid:boolean}>(path, 'POST', {...body, apply:true, csv:csv + '\n' + csv.split('\n')[1]});
  assert.equal(bad.valid, false);
  assert.equal(state.data.users.length, total);
  const result = await call<{changes:{enrolled:number;notified:number}}>(path, 'POST', {...body, apply:true});
  assert.equal(result.changes.enrolled, 1);
  assert.equal(result.changes.notified, 0);
  assert.equal(state.data.users.at(-1)!.role, 'learner');
  const row = state.data.enrollments.find(r => r.username === 'csv-new')!;
  assert.equal(row.status, 'approved');
  await call(path, 'POST', {...body, csv:csv.replace('false','true'), apply:true});
  assert.equal(row.status, 'removed');
  state.switchView('learner');
  assert.equal(route('POST', path, undefined, body).status, 403);
});

test('practice checks separate bank copies with no official grades or learner leakage',async()=>{
  const {call,state,route}=setup();
  const exam=await call<Exam>('exams/1/','PATCH',{title:'Review',practice_ids:[4]});
  assert.equal(exam.practice_count,1);
  state.switchView('learner');
  const attempts=state.data.attempts.length;
  const path='exams/1/practice/';
  const exercise=await call<{questions:Question[]; revision:string}>(path);
  assert.equal(exercise.questions[0].solution,undefined);
  const check={revision:exercise.revision,question:4,answer:'4',seconds:5};
  const result=await call<{results:Record<string,{points:number}>}>(path,'POST',check);
  assert.equal(result.results['4'].points,10);
  assert.equal(route('POST',path,undefined,check).status,409);
  assert.equal(state.data.attempts.length,attempts);
  state.data.userId=4;
  assert.deepEqual((await call(path)).results,{});
  state.data.exams[0].published=false;
  assert.equal(route('GET',path).status,404);
});

test('demo gradebook honors publication, scoped enrollment, policy revisions, evidence and CSV', async () => {
  const {call, route, state} = setup();
  const course = await call<Course>('courses/', 'POST', {title:'Evidence', hidden:false, published:true,
    blocks:[{type:'heading', text:'One'}, {type:'heading', text:'Two'}]});
  const path = `courses/${course.id}/`;
  const grades = path + 'grades/';
  const policy = {name:'Readiness', visible:false, course_weight:100, exams:[],
    ranges:[{minimum:0, label:'Practice'}, {minimum:50, label:'Ready'}]};
  const saved = await call<{revision:number}>(grades, 'POST', {revision:0, policy});
  assert.equal(saved.revision, 1);
  assert.equal(route('POST', grades, undefined, {revision:0, policy}).status, 409);
  assert.equal(route('POST', grades, undefined, {revision:1, policy:{...policy, course_weight:0}}).status, 400);
  state.switchView('learner');
  assert.equal(route('GET', grades).status, 403);
  assert.equal(route('GET', grades, new URLSearchParams('mine=1')).status, 403);
  await call(path + 'enroll/', 'POST');
  const modules = (await call<Course>(path + 'content/', 'POST')).modules!;
  await call(path + 'complete/', 'POST', {module:modules[0].id});
  type Report = {policy:unknown;rows:{grade:string|null;progress:number}[]};
  const hidden = await call<Report>(grades + '?mine=1');
  assert.equal(hidden.policy, null);
  assert.equal(hidden.rows[0].grade, null);
  assert.equal(hidden.rows[0].progress, 50);
  assert.equal(route('GET', grades, new URLSearchParams('mine=1&csv=1')).status, 403);
  state.switchView('admin');
  await call(grades, 'POST', {revision:1, policy:{...policy, visible:true}});
  const csv = await route('GET', grades, new URLSearchParams('csv=1')).text();
  assert.match(csv, /One/);
  assert.match(csv, /Ready/);
  state.switchView('learner');
  const shown = await call<Report>(grades + '?mine=1');
  assert.equal(shown.rows[0].grade, 'Ready');
});

function poolDraft() {
  return {
    title: 'Pool test', style: 'standard', published: true, audience: 'all', allow_skip: true,
    shuffle_options: false, shuffle_questions: false, questions_per_attempt: null,
    question_pools: [{name: 'Safety', count: 1, points: 40}, {name: '維修', count: 1, points: 50}],
    questions: ['', 'Safety', 'Safety', '維修', '維修'].map((pool, index) => ({
      pool, type:'single', options:['A','B'], description:'Step ' + index, solution:[0], points:10,
    })),
  };
}

test('named pools in the demo validate changes atomically, copy and freeze graded points', async () => {
  const {state, route, call} = setup();
  const draft = poolDraft();
  const exam = await call<Exam>('exams/', 'POST', draft);
  const path = 'exams/' + exam.id + '/';
  assert.equal(exam.question_count, 3);
  assert.deepEqual(exam.question_pools, draft.question_pools);
  assert.equal(route('PATCH', path, undefined, {title:'Invalid', questions_per_attempt:2, practice_ids:[state.data.questionBank[0].id]}).status, 400);
  assert.equal(state.data.practice[exam.id], undefined);
  assert.equal(route('PATCH', path, undefined, {question_pools:[draft.question_pools[0]]}).status, 400);
  assert.equal((await call<Exam>(path)).title, draft.title);
  const duplicate = route('POST', path + 'duplicate/');
  assert.equal(duplicate.status, 201);
  const copy = await duplicate.json();
  assert.deepEqual(copy.question_pools, draft.question_pools);
  assert.notEqual(copy.questions[0].id, exam.questions![0].id);
  state.switchView('learner');
  const seen = await call<Exam>(path);
  assert.equal(seen.question_pools, undefined);
  assert.equal(seen.questions, undefined);
  const attempt = await call<Attempt>(path + 'start/', 'POST');
  assert.deepEqual(attempt.questions.map(q => q.points), [10,40,50]);
  assert.ok(attempt.questions.every(q => !('solution' in q) && !('pool' in q)));
  state.switchView('admin');
  await call<Exam>(path, 'PATCH', {question_pools:draft.question_pools.map(rule => ({...rule,points:1}))});
  state.switchView('learner');
  assert.deepEqual((await call<Attempt>(path + 'start/', 'POST')).questions, attempt.questions);
  const graded = await call<Attempt>('attempts/' + attempt.id + '/', 'POST', {answers:{[attempt.questions[2].id!]:0}});
  assert.equal(graded.score, 50);
});

test('private preview keeps separate scores, unlocks progressively and can be reviewed and removed', async () => {
  const {state, route, call} = setup();
  const draft = poolDraft();
  const exam = await call<Exam>('exams/', 'POST', {...draft, published:false, allow_skip:false,
    questions:draft.questions.map(q => q.pool === '維修' ? {...q,type:'essay',options:[],solution:[]} : q)});
  const link = 'exams/' + exam.id + '/previews/';
  const attempts = structuredClone(state.data.attempts);
  assert.equal(route('POST', link, undefined, {mode:'learner'}).status, 403);
  const start = route('POST', link, undefined, {mode:'unrestricted'});
  assert.equal(start.status, 201);
  let trial: Attempt = await start.json();
  const path = 'previews/' + trial.id + '/';
  assert.equal(trial.deadline, null);
  assert.equal(trial.questions.length, 1);
  assert.equal(trial.question_count, 3);
  assert.equal(route('GET', path + 'review/').status, 400);
  assert.equal(route('POST', path, undefined, {answers:{},answer_revision:0}).status, 400);
  assert.equal(route('PATCH', path, undefined, {answers:{'999':0},answer_revision:0}).status, 400);
  for (let i = 0; i < 2; i++) {
    const body = {answers:{...trial.answers,[trial.questions[i].id!]:0}, answer_revision:i};
    trial = await call<Attempt>(path, 'PATCH', body);
    assert.equal(trial.questions.length, i+2);
    assert.equal(route('PATCH',path,undefined,body).status,409);
  }
  const essay = String(trial.questions[2].id);
  assert.deepEqual(trial.questions.map(q => q.points), [10,40,50]);
  trial = await call<Attempt>(path, 'POST', {answers:{...trial.answers,[essay]:'Practice'},answer_revision:2});
  assert.equal(trial.status, 'pending_review');
  assert.equal(route('POST', path + 'review/', undefined, {grades:{[essay]:{points:51}}}).status,400);
  const graded = await call<Attempt>(path + 'review/', 'POST', {grades:{[essay]:{points:50}},grading_revision:0});
  assert.equal(graded.score,100);
  assert.equal(graded.status,'graded');
  assert.equal((await call<Attempt[]>(link))[0].id, trial.id);
  assert.deepEqual(state.data.attempts, attempts);
  state.switchView('learner');
  assert.equal(route('GET',path).status,403);
  assert.equal(route('POST',link,undefined,{mode:'unrestricted'}).status,403);
  state.switchView('admin');
  assert.equal(route('DELETE',path).status,204);
  assert.equal(route('GET',path).status,404);
  assert.deepEqual(await call(link),[]);
});

test('learner preview uses the live window and deadline without consuming exam attempts', async () => {
  const {state, now, call} = setup();
  const exam = await call<Exam>('exams/', 'POST', {...poolDraft(), duration_minutes:1});
  let clock = now;
  const route = createRouter(state, {now:() => clock});
  const link = 'exams/' + exam.id + '/previews/';
  const start = route('POST', link, undefined, {mode:'learner'});
  assert.equal(start.status,201);
  const trial = await start.json() as Attempt;
  const path = 'previews/' + trial.id + '/';
  assert.equal(Date.parse(trial.deadline!), now + 60000);
  assert.deepEqual(trial.questions.map(q => q.points), [10,40,50]);
  assert.ok(trial.questions.every(q => !q.solution && !q.pool));
  clock += 60001;
  assert.equal((await route('GET', path).json()).status, 'graded');
  assert.deepEqual((await route('GET', path).json()).answers, {});
  assert.equal((await call<Exam>('exams/' + exam.id + '/')).attempts_used, 0);
  clock += 7 * day;
  assert.equal(route('GET', path).status, 404);
  assert.deepEqual(await route('GET', link).json(), []);
});

test('attempt grants are scoped, revocable and consumed once across learner view changes', async () => {
  const now = Date.now();
  const {state,route,call} = setup(now);
  const exam = await call<Exam>('exams/', 'POST', {...poolDraft(), max_attempts:1});
  const path = 'exams/' + exam.id + '/';
  const key = state.data.users[2].username;
  const data = {key, operation:'grant', starts_at:new Date(now).toISOString(), ends_at:new Date(now+60000).toISOString()};
  state.switchView('learner');
  const first = await call<Attempt>(path+'start/', 'POST');
  await call('attempts/'+first.id+'/', 'POST', {answers:{}});
  assert.equal(route('POST', path+'budget/',undefined,data).status,403);
  state.switchView('admin');
  await call(path+'budget/', 'POST', data);
  assert.equal(route('POST', path+'budget/',undefined,data).status,400);
  await call(path+'budget/', 'POST', {key,operation:'revoke'});
  state.switchView('learner');
  assert.equal((await call<Exam>(path)).attempts_remaining,0);
  state.switchView('admin');
  await call(path+'budget/', 'POST', data);
  state.switchView('learner');
  assert.equal((await call<Exam>(path)).extra_expires_at,data.ends_at);
  const second = await call<Attempt>(path+'start/', 'POST');
  assert.notEqual(first.id,second.id);
  await call('attempts/'+second.id+'/', 'POST', {answers:{}});
  assert.equal(route('POST', path+'start/').status,403);
  state.switchView('admin');
  await call(path+'budget/', 'POST', {key,limit:3});
  state.switchView('learner');
  assert.equal((await call<Exam>(path)).attempts_remaining,1);
});

test('demo regrading uses frozen variants and refuses stale or unauthorized changes', async () => {
  const {state, route, call} = setup();
  const exam = await call<Exam>('exams/', 'POST', poolDraft());
  const root = 'exams/' + exam.id + '/';
  const path = root + 'marks/regrades/';
  state.switchView('learner');
  const sitting = await call<Attempt>(root + 'start/','POST');
  const key = String(sitting.questions[0].id);
  const result = await call<Attempt>('attempts/' + sitting.id + '/', 'POST', {answers:{[key]:1}});
  assert.equal(result.score,0);
  assert.equal(route('GET',path).status,403);
  state.switchView('admin');
  const options = await call<{questions:{variant:string;points:number}[]}>(path+'?choices=1&scope=exam');
  assert.equal(options.questions.length,3);
  const variant = options.questions.find(q=>q.points===10)!.variant;
  const body = {reason:'Key review',scope:'learner',attempt_id:sitting.id,variant,action:'replace',correction:{solution:[1]}};
  const preview = route('POST',path,undefined,body);
  assert.equal(preview.status,201);
  const data = await preview.json();
  assert.equal(data.attempt_count,1);
  assert.equal(data.outcomes[0].after.score,10);
  assert.deepEqual(data.regrade.question.options,['A','B']);
  assert.deepEqual(data.regrade.question.solution,[0]);
  assert.equal((await call<Attempt>('results/' + sitting.id + '/review/')).score,0);
  const later = await route('POST',path,undefined,body).json();
  const applied = await call(path+data.id+'/', 'POST');
  assert.equal(applied.status,'applied');
  assert.equal((await call(path+data.id+'/', 'POST')).status,'applied');
  const reviewed = await call<Attempt>('results/' + sitting.id + '/review/');
  assert.equal(reviewed.grading_revision,1);
  assert.equal(reviewed.score,10);
  assert.deepEqual(reviewed.questions[0].solution,[0]);
  assert.equal(route('POST',path+later.id+'/').status,409);
  const fresh = await route('POST',path,undefined,{scope:'attempt',attempt_id:sitting.id,reason:'Restore',action:'rescore'}).json();
  assert.equal(fresh.outcomes[0].after.score,0);
  state.switchView('learner');
  assert.equal(route('GET',path + data.id + '/').status,403);
  assert.equal(route('POST',path + fresh.id + '/').status,403);
});

test('attendance charts use approved effective marks, keep automatic evidence and reject cancelled writes', async () => {
  const { call, state, route } = setup();
  const url = 'courses/7/sessions/73/attendance/';
  const row = state.data.enrollments.find(e => e.id === 10)!;
  row.attended_at = new Date().toISOString();
  const another = state.data.enrollments.find(e => e.id === 11)!;
  another.status = 'removed';
  const marked = await call<{counts: Record<string, number>}>(url, 'POST', {enrollment: row.id, attendance: 'absent'});
  assert.deepEqual(marked.counts, {present: 1, absent: 1, no_record: 0});
  const cleared = await call<typeof marked>(url, 'POST', {enrollment: row.id, attendance: ''});
  assert.deepEqual(cleared.counts, {present: 2, absent: 0, no_record: 0});
  const overview = await call<TrainingOverview>('courses/7/training/');
  assert.equal(overview.sessions.find(s => s.id === 73)?.counts.present, 2);
  state.data.courses[6].sessions.find(s => s.id === 73)!.cancelled = true;
  assert.equal((await call<{can_mark: boolean}>(url)).can_mark, false);
  assert.equal(route('POST', url, undefined, {all_present: true, attendance: 'present'}).status, 400);
  state.switchView('learner');
  assert.equal(route('GET', url).status, 403);
});

test('directory pages search all metadata, preserve full catalog lookups and cap stale pages', async () => {
  const { call, state, route } = setup();
  type Page<T> = {results: T[]; page: number; total: number; page_size: number};
  for (const path of ['courses/', 'question-bank/']) {
    const all = await call<{ id: number; description: string }[]>(path);
    assert.ok(Array.isArray(all));
    const requested = await call<Page<{ id: number }>>(path + '?page=999&page_size=1');
    assert.equal(requested.page, all.length);
    assert.equal(requested.results[0].id, all.at(-1)!.id);
    assert.equal((await call<Page<unknown>>(path + '?page_size=999')).page_size, 100);
    assert.equal(route('GET', path, new URLSearchParams('page=bad')).status, 400);
  }
  const bank = state.data.questionBank;
  bank[0].tags = ['機台設定'];
  bank[0].archived = true;
  assert.equal((await call<Page<unknown>>('question-bank/?page=1&search=機台&archived=false')).total, 0);
  assert.equal((await call<Page<unknown>>('question-bank/?page=1&search=機台&archived=true')).total, 1);
  assert.equal((await call<Page<unknown>>('courses/?page=1&search=Forklift')).total, 1);
  const user = state.data.users.at(-1)!;
  user.is_active = false;
  user.has_signed_in = false;
  const people = await call<Page<{id: number}>>('users/?status=disabled&signed_in=no&page_size=1');
  assert.deepEqual(people.results.map(r => r.id), [user.id]);
  assert.equal((await call<Page<unknown>>('users/?status=active')).total, state.data.users.length - 1);
  state.switchView('learner');
  assert.equal(route('GET', 'question-bank/', new URLSearchParams('page=1')).status, 403);
});

test('learner view retains the signed-in account, removes staff controls and restores without changing role', async () => {
  const {state,route,call} = setup();
  const original = (await call<{user:User}>('auth/session/')).user;
  assert.equal(original.can_switch_view,true);
  const profile = await call<{user:User}>('auth/profile/','PATCH',{display_name:'Synthetic coach', time_zone:'Asia/Taipei'});
  assert.equal(profile.user.time_zone,'Asia/Taipei');
  assert.equal(profile.user.display_name,'Synthetic coach');
  assert.equal(profile.user.can_change_email,false);
  assert.equal(route('POST','auth/profile/email/request/',undefined,{email:'unavailable@example.test'}).status,403);
  assert.equal(route('PATCH','auth/profile/',undefined,{department:'Unassigned'}).status,400);
  assert.equal(route('PATCH','auth/profile/',undefined,{time_zone:'Bad/Zone'}).status,400);
  const user = (await call<{user:User}>('auth/learner-view/','POST',{active:true})).user;
  assert.equal(user.id,original.id);
  assert.equal(user.learner_view,true);
  assert.equal(user.access.system_admin,false);
  assert.equal(state.data.users[0].access.system_admin,true);
  assert.equal(route('GET','settings/').status,403);
  assert.equal((await call<Exam>('exams/1/')).questions,undefined);
  const restored = (await call<{user:User}>('auth/learner-view/','POST',{active:false})).user;
  assert.deepEqual(restored.access,original.access);
  assert.equal(restored.display_name,'Synthetic coach');
  state.switchView('learner');
  assert.equal(route('POST','auth/learner-view/',undefined,{active:false}).status,403);
});

test('teaching team changes survive a reload and delegated tasks stay course-scoped', async () => {
  const { call, route, state, storage } = setup();
  const team = 'courses/7/teaching-team/';
  const people = await call<{results: {id: number}[]}>('courses/7/teaching-options/?search=Chen');
  assert.deepEqual(people.results.map(p => p.id), [2]);
  const change = (body: object) => call<import('../src/teaching.ts').TeachingTeam>(team, 'POST', body);
  const first = await change({action: 'subject', revision: 0, title: 'Daily checks'});
  const subject = first.subjects[0].id;
  const assignment = {action: 'assign', role: 'instructor', user: 2, subjects: [subject]};
  assert.equal(route('POST', team, undefined, {...assignment, user: 3, revision: 1}).status, 400);
  assert.equal(route('POST', team, undefined, {...assignment, subjects: [1000], revision: 1}).status, 400);
  const assigned = await change({...assignment, revision: first.revision});
  assert.deepEqual(createState(storage, state.data.createdAt).data.teams[7], assigned);
  state.switchView('teacher');
  const duties = await call<import('../src/teaching.ts').TeachingDuty[]>('courses/teaching/');
  assert.deepEqual(duties.map(d => d.id), [7]);
  assert.equal(route('GET', team).status, 403);
  assert.equal(route('GET', 'courses/7/training/').status, 403);
  const plan = {action: 'plan', subject, plan: 'Prepare materials', revision: assigned.revision};
  await call(team, 'POST', plan);
  assert.equal(route('POST', team, undefined, plan).status, 409);
  const attendance = 'courses/7/sessions/73/attendance/';
  const rows = await call<{results: {id: number}[]}>(attendance);
  assert.ok(rows.results.length);
  assert.deepEqual(Object.keys(rows.results[0]).sort(), ['attendance','effective_attendance','id','person']);
  await call(attendance, 'POST', {enrollment: rows.results[0].id, attendance: 'present'});
  assert.equal(route('POST', attendance, undefined, {all_present: true, attendance: 'present'}).status, 403);
  state.switchView('admin');
  const updated = await change({...assignment, role: 'assistant', revision: assigned.revision + 1});
  assert.equal(updated.subjects[0].plan, plan.plan);
  state.switchView('teacher');
  assert.equal(route('POST', team, undefined, {...plan, revision: updated.revision}).status, 403);
  state.switchView('admin');
  await change({action: 'remove', user: 2, revision: updated.revision});
  state.switchView('teacher');
  assert.deepEqual(await call('courses/teaching/'), []);
  assert.equal(route('GET', attendance).status, 403);
});

test('training levels and cohort supervision stay separate from groups and follow membership changes', async () => {
  const {state,route,call,storage,now} = setup();
  const groups = structuredClone(state.data.groups);
  const level = route('POST','learning/levels/',undefined,{name:'Core',position:1});
  assert.equal(level.status,201);
  const tier = await level.json();
  assert.equal(route('POST','learning/levels/',undefined,{name:'core',position:2}).status,400);
  const cohort = {name:'East',capacity:1,members:[4],level:tier.id,supervisor:3};
  assert.equal(route('POST','learning/cohorts/',undefined,{...cohort,members:[4,5]}).status,400);
  assert.equal(route('POST','learning/cohorts/',undefined,{...cohort,members:[3]}).status,400);
  const data = await route('POST','learning/cohorts/',undefined,cohort).json();
  const item = 'learning/cohorts/'+data.id+'/';
  assert.equal(data.members[0].id,4);
  assert.equal(route('DELETE','learning/levels/'+tier.id+'/',undefined,{revision:1}).status,409);
  assert.equal(route('PUT',item,undefined,{...cohort,revision:0}).status,409);
  assert.equal((await call<{cohorts:{size:number}[]}>('learning/structure/')).cohorts[0].size,1);
  const own = await call<{calendar:{kind:string}[]}>('learning/records/1/');
  assert.ok(own.calendar.some(row=>row.kind==='teaching'));
  state.switchView('learner');
  const loaded = createState(storage,now);
  assert.equal(createRouter(loaded)('GET','learning/records/4/').status,200);
  const profile = 'learning/profiles/4/';
  assert.equal(route('GET',item).status,403);
  assert.equal(route('GET','learning/structure/').status,403);
  assert.equal(route('PATCH',profile,undefined,{revision:0,goals:'Forbidden'}).status,403);
  assert.equal(route('PATCH','learning/profiles/3/',undefined,{revision:0,supervisor:1}).status,403);
  await call('learning/profiles/3/','PATCH',{revision:0,goals:'Practice'});
  assert.equal(route('GET','learning/records/5/').status,404);
  assert.equal((await call('learning/team/')).total,1);
  const record = await call<{courses:unknown[]; exams:unknown[]; calendar:unknown[]}>('learning/records/4/');
  assert.ok(record.courses.length && record.exams.length && record.calendar.length);
  assert.doesNotMatch(JSON.stringify(record),/answers|meeting_url|solution/);
  state.switchView('admin');
  await call(item,'PUT',{...cohort,revision:1,members:[]});
  state.switchView('learner');
  assert.equal(route('GET','learning/records/4/').status,404);
  state.switchView('admin');
  await call(profile,'PATCH',{revision:0,supervisor:3});
  await call(item,'DELETE',{revision:2});
  state.switchView('learner');
  assert.equal(route('GET','learning/records/4/').status,200);
  assert.deepEqual(state.data.groups,groups);
});

test('the personal calendar loses delegated sessions when the assignment is removed', async () => {
  const {state,call} = setup();
  state.switchView('teacher');
  const calendar = async () => (await call<{calendar:{kind:string;title:string}[]}>('learning/records/2/')).calendar
    .filter(item => item.kind === 'teaching' && item.title === state.data.courses[6].title);
  state.data.teams[7] = {revision:1, subjects:[], members:[{user:2, name:'Staff', role:'assistant', subjects:[], active:true}]};
  assert.equal((await calendar()).length, state.data.courses[6].sessions.filter(s => !s.cancelled).length);
  state.data.teams[7].members = [];
  assert.deepEqual(await calendar(),[]);
});

test('native course lessons in demo keep checkpoint solutions private and record playback per learner', async () => {
  const {call, state, route, storage} = setup();
  const path = 'courses/6/lessons/';
  const outline = await call<import('../src/nativeLessons.ts').LessonOutline>(path);
  const lesson = outline.lessons[0], unit = path + lesson.id + '/';
  assert.equal(lesson.markers[0].answer, 0);
  assert.equal(route('POST', path, undefined, {...lesson, revision: 100}).status, 409);
  assert.equal(route('POST', path, undefined, {...lesson, exam: 1}).status, 400);
  state.switchView('learner');
  assert.equal(route('GET', path).status, 403);
  await call('courses/6/enroll/', 'POST');
  const reader = await call<typeof outline>(path);
  assert.equal(reader.lessons[0].markers[0].answer, undefined);
  const event = {revision: lesson.revision, kind:'answer', at:2, option:0, attempt:1};
  assert.equal(route('POST', path, undefined, lesson).status, 403);
  await call(unit+'activity/', 'POST', event);
  const watch = {kind:'watch', revision:lesson.revision, session:crypto.randomUUID(), sequence:1,
    duration_ms:8000, watched_ms:7800, position_ms:8000};
  await call(unit+'activity/', 'POST', watch);
  await call(unit+'activity/', 'POST', watch);
  const result = await call(unit+'activity/', 'POST', {kind:'complete', revision:lesson.revision});
  assert.equal(result.completed, true);
  assert.equal(route('GET', unit+'statistics/').status, 403);
  state.switchView('admin');
  const report = await call<{results: {sessions: number; watched_ms:number}[]}>(unit+'statistics/');
  assert.equal(report.results[0].sessions, 1);
  assert.equal(report.results[0].watched_ms, 7800);
  assert.deepEqual(createState(storage,state.data.createdAt).data.lessonStudies, state.data.lessonStudies);
  const copy = route('POST', 'courses/6/duplicate/');
  assert.equal(copy.status, 201);
  const copied = await call<typeof outline>('courses/'+(await copy.json()).id+'/lessons/');
  assert.notEqual(copied.lessons[0].id, lesson.id);
  assert.notEqual(copied.lessons[0].video, lesson.video);
});

test('demo allows only the built-in chapter template through the download guard', async () => {
  const {chapterTemplate} = await import('../src/nativeLessons.ts');
  const blocked = (href:string) => blockedLink({href,hasAttribute:()=>true}, 'https://example.test/demo/', '/demo/api/', '/demo/studio/');
  assert.equal(blocked(chapterTemplate),false);
  const sample='/demo/courses/handover-zh-TW.exam.json';
  assert.equal(blocked(sample),false);
  for(const other of ['https://elsewhere.test'+sample,sample+'?id=1',sample+'.bak',sample.replace('handover','staff')])
    assert.equal(blocked(other),true);
  assert.equal(blocked(chapterTemplate+'extra'),true);
  assert.equal(blocked('data:application/json,[]'),true);
});

test('native archive transfers never return protected definitions or create draft records in the demo', async () => {
  const { route, state } = setup();
  const before = JSON.stringify(state.data.courses);
  for (const kind of ['zip', 'markdown']) {
    const response = route('GET', 'courses/6/portable/', new URLSearchParams({kind}));
    assert.equal((await response.json()).detail, notAvailable);
  }
  assert.equal((await route('POST', 'courses/restore/').json()).detail, notSaved);
  assert.equal(JSON.stringify(state.data.courses), before);
});

test('programming requires a configured service and is never scored by demo arithmetic', async () => {
  const {route} = setup();
  const q:Question = {type:'code', description:'sample', options:[], solution:[], points:10};
  assert.equal(questionPoints(q,'0'), null);
  assert.equal((await route('POST','question-bank/',undefined,q).json()).detail, notSaved);
  assert.equal((await route('POST','exams/',undefined,{questions:[q]}).json()).detail, notSaved);
});

test('SCORM reports keep answers, failures and bookmarks separate by launch and learner', async () => {
  const {state, call, route} = setup();
  const root = 'scorm/demo-digital-tools/';
  const launch = () => call<{nonce:string;url:string}>(root+'launch/', 'POST');
  const commit = (nonce:string, sequence:number, cmi:Record<string,string>) =>
    route('POST', root+'commit/', undefined, {nonce,sequence,cmi}).status;
  const bookmark = (nonce:string) => state.launchContext('demo-digital-tools',nonce)?.['cmi.suspend_data'];
  const first = await launch();
  const partial = {'cmi.suspend_data':'[[1]]','cmi.progress_measure':'0.25'};
  assert.equal(commit(first.nonce, 1, partial), 200);
  const second = await launch();
  assert.notEqual(first.nonce, second.nonce);
  assert.equal(bookmark(second.nonce), '[[1]]');
  assert.equal(commit(first.nonce, 2, partial), 409);
  assert.equal(commit(second.nonce, 1, {
    'cmi.completion_status':'completed', 'cmi.success_status':'failed', 'cmi.score.raw':'0',
    'cmi.interactions.0.id':'verify', 'cmi.interactions.0.description':'Check invoice',
    'cmi.interactions.0.learner_response':'A[,]C', 'cmi.interactions.0.result':'incorrect',
  }), 200);
  assert.equal(commit(second.nonce, 1, partial), 409);
  const report = await call<{items:{score:string;success:string;interactions:{response:string}[]}[]}>('courses/4/scorm-sessions/?mine=1');
  assert.equal(report.items[0].score, '0');
  assert.equal(report.items[0].success, 'failed');
  assert.equal(report.items[0].interactions[0].response, 'A, C');
  assert.ok(!bookmark((await launch()).nonce));
  state.switchView('learner');
  assert.ok(!bookmark((await launch()).nonce));
  assert.equal(commit(second.nonce, 2, partial), 409);
});

test('localized scenarios remain playable after upgrading an older tab without overwriting its own courses', async () => {
  const {state, storage, now, call} = setup();
  const catalogue = await call<Course[]>('courses/');
  assert.equal(catalogue.filter(c => c.package?.version === '2004').length, 4);
  const old = JSON.parse(JSON.stringify(state.data));
  delete old.showcaseVersion;
  old.courses = old.courses.slice(0, 8);
  old.courses.push({...old.courses[0],id:9,title:'My own draft'});
  storage.setItem(storageKey, JSON.stringify(old));
  const restored = createState(storage, now);
  assert.equal(restored.data.courses.find(c => c.id === 9)?.title, 'My own draft');
  assert.equal(new Set(restored.data.courses.map(c => c.id)).size, 12);
  const simulations = restored.data.courses.filter(c => c.package);
  assert.equal(simulations.length, 4);
  restored.save();
  assert.equal(createState(storage, now).data.courses.length, 12);
  state.switchView('learner');
  for (const course of catalogue.filter(c => c.package)) {
    assert.equal((await call<Course>('courses/' + course.id + '/')).can_learn, true);
    const {url} = await call<{url:string}>('scorm/' + course.package!.id + '/launch/', 'POST');
    assert.equal(new URLSearchParams(url.split('#')[1]).get('package'), course.package!.id);
  }
});

test('a retry reports current progress without erasing the completed enrollment', async () => {
  const {call} = setup();
  const path = 'scorm/demo-digital-tools/';
  const first = await call<{nonce:string}>(path+'launch/','POST');
  await call(path+'commit/','POST',{nonce:first.nonce,sequence:1,cmi:{'cmi.completion_status':'completed'}});
  const retry = await call<{nonce:string}>(path+'launch/','POST');
  const result = await call(path+'commit/','POST',{nonce:retry.nonce,sequence:1,cmi:{'cmi.progress_measure':'0.25'}});
  assert.deepEqual(result, {completed:false,progress_known:true,progress:25});
  assert.equal((await call<Course>('courses/4/')).progress,100);
});

test('blocked or full storage reports volatile demo state until a write succeeds', () => {
  let blocked = true;
  const state = createState({getItem:()=>null,removeItem(){},setItem(){if (blocked) throw new Error('Quota');}});
  state.save();
  assert.equal(state.volatile,true);
  blocked = false;
  state.save();
  assert.equal(state.volatile,false);
  assert.equal(createState().volatile,true);
});

test('the demo launch context keeps feedback and work out of URLs and isolates accounts and sessions', async () => {
  const {state,call} = setup();
  const launch = () => call<{nonce:string;url:string}>('scorm/demo-digital-tools/launch/','POST');
  const first = await launch();
  await call('scorm/demo-digital-tools/commit/','POST',{nonce:first.nonce,sequence:1,
    cmi:{'cmi.suspend_data':'first selection','cmi.progress_measure':'0.25'}});
  await call('courses/4/scorm-sessions/','POST',{session:1,feedback:'Review the budget'});
  const current = await launch();
  assert.doesNotMatch(current.url,/suspend|selection|budget/);
  assert.equal(state.launchContext('demo-digital-tools',current.nonce)?.['cmi.comments_from_lms.0.comment'],'Review the budget');
  assert.equal(state.launchContext('demo-digital-tools',first.nonce),undefined);
  assert.equal(state.launchContext('demo-handover',current.nonce),undefined);
  state.switchView('learner');
  assert.equal(state.launchContext('demo-digital-tools',current.nonce),undefined);
  const learner = await launch();
  assert.equal(state.launchContext('demo-digital-tools',learner.nonce)?.['cmi.comments_from_lms.0.comment'],undefined);
});

test('SCORM copies use the original case with independent registrations, including copies of copies', async () => {
  const {state, call, route} = setup();
  for (const original of state.data.courses.filter(c => c.package)) {
    const source = original.package!.id;
    let current = original.id;
    for (let depth = 0; depth < 2; depth++) {
      const response = route('POST','courses/' + current + '/duplicate/');
      assert.equal(response.status,201);
      const copy: Course = await response.json();
      current = copy.id;
      const id = copy.package!.id;
      assert.notEqual(id, source);
      const path = 'scorm/' + id + '/';
      const launch = () => call<{nonce:string}>(path + 'launch/', 'POST');
      const {nonce} = await launch();
      const cmi = state.launchContext(id,nonce);
      assert.equal(cmi?.['cmi.launch_data'],source);
      assert.equal(cmi?.['cmi.suspend_data'],'');
      assert.equal(state.launchContext(source,nonce),undefined);
      await call(path + 'commit/', 'POST', {nonce, sequence:1, cmi:{'cmi.suspend_data':'draft'}});
      assert.equal(state.launchContext(id,(await launch()).nonce)?.['cmi.suspend_data'],'draft');
    }
    assert.ok(!state.data.scormActivity.some(a => a.course === original.id));
  }
});

test('an editor changes just the selected link, and newly imported papers wait for completion', async () => {
  const {state,call,route} = setup();
  await call('settings/curriculum/', 'POST', {country:'TW', ids:['quality-hold']});
  const course = state.data.courses.at(-1)!;
  const exam = state.data.exams.at(-1)!;
  const path = 'courses/' + course.id + '/assessments/';
  const get = async () => (await call<{linked:Course['assessments']}>(path)).linked[0];
  assert.equal((await get()).release,'after_completion');
  assert.equal(exam.style,'standard');
  assert.equal(exam.shuffle_questions,true);
  await call(path,'PATCH',{exam:exam.id,release:'immediate'});
  assert.equal((await get()).release,'immediate');
  await call(path,'PATCH',{exam:exam.id,release:'after_completion'});
  assert.equal((await get()).release,'after_completion');
  state.switchView('learner');
  assert.ok([403,404].includes(route('PATCH',path,new URLSearchParams(),{exam:exam.id,release:'immediate'}).status));
  state.switchView('admin');
  assert.equal((await get()).release,'after_completion');
});

test('each SCORM course releases a separate final only to the learner who completed it', async () => {
  const {state,call,route} = setup();
  state.switchView('learner');
  for (const course of state.data.courses.filter(c => c.package)) {
    const paper = state.data.exams.find(e => e.courses.includes(course.id))!;
    assert.ok(paper);
    assert.equal(paper.pass_score,80);
    assert.equal(paper.question_count,5);
    assert.equal(paper.max_attempts,2);
    assert.equal(paper.style,'standard');
    const exam = 'exams/' + paper.id + '/';
    const start = exam + 'start/';
    assert.equal(route('POST',start).status,403);
    const path = 'scorm/' + course.package!.id + '/';
    const {nonce} = await call<{nonce:string}>(path+'launch/','POST');
    await call(path+'commit/','POST',{nonce,sequence:1,cmi:{'cmi.progress_measure':'0.75'}});
    assert.equal(route('POST',start).status,403);
    await call(path+'commit/','POST',{nonce,sequence:2,cmi:{'cmi.completion_status':'completed'}});
    assert.equal((await call<Exam>(exam)).available_to_me,true);
    assert.equal((await call<Exam>(exam)).questions,undefined);
    const first = await call<Attempt>(start,'POST');
    assert.equal((await call<Attempt>(start,'POST')).id,first.id);
    assert.ok(first.questions.every(q => !q.solution && !q.explanation));
    const answers = Object.fromEntries(first.questions.map((q,i) => {
      const original = paper.questions!.find(item => item.id === q.id)!;
      const answer = q.options.indexOf(original.options[Number(original.solution![0])]);
      return [q.id, i === 0 ? (answer + 1) % q.options.length : answer];
    }));
    await call('attempts/' + first.id + '/','POST',{answers});
    const summary = await call<Exam>(exam);
    assert.equal(summary.last_result?.score,80);
    assert.equal(summary.has_passed,true);
    assert.equal(summary.attempts_remaining,1);
    state.switchView('admin');
    assert.equal(route('POST',start).status,403);
    state.switchView('learner');
  }
});

test('assessment links persist, detach independently, and never publish a draft implicitly', async () => {
  const {state, call, storage, now, route} = setup();
  const path = 'courses/9/assessments/';
  const other = 'courses/10/assessments/';
  const exam = state.data.exams.find(e => e.completionCourses?.includes(10))!.id;
  const link = {exam,attach:true};
  type Options = {linked:Course['assessments'];available:Course['assessments']};
  for (let n=0;n<2;n++) {
    const updated = await call<Options>(path,'POST',link);
    assert.equal(updated.linked.filter(e => e.id === exam).length,1);
    assert.equal(updated.available.some(e => e.id === exam),false);
  }
  await call(path,'PATCH',{exam,release:'after_completion'});
  const restored = createState(storage,now).data.exams.find(e => e.id===exam)!;
  assert.deepEqual(restored.completionCourses,[10,9]);
  state.switchView('learner');
  assert.equal(route('POST',path,undefined,{exam,attach:false}).status,403);
  state.switchView('admin');
  for (let n=0;n<2;n++) {
    const updated = await call<Options>(path,'POST',{exam,attach:false});
    assert.equal(updated.available.some(e=>e.id===exam),true);
    assert.equal(updated.linked.some(e=>e.id===exam),false);
  }
  assert.deepEqual(state.data.exams.find(e=>e.id===exam)?.completionCourses,[10]);
  assert.equal((await call<Options>(other)).linked[0].release,'after_completion');
  const draft=await route('POST','exams/'+exam+'/duplicate/').json() as Exam;
  const response=await call<Options>(path,'POST',{exam:draft.id,attach:true});
  assert.equal(response.linked.find(e=>e.id===draft.id)?.published,false);
  assert.equal(route('POST',path,undefined,{exam,attach:'false'}).status,400);
});

test('regional drafts publish independently from course settings with their completion gate intact',async()=>{
  const {state,route,call,storage,now}=setup();
  await call('settings/curriculum/','POST',{country:'US',ids:[(await call<{items:{id:string}[]}>('settings/curriculum/?country=US')).items[0].id]});
  const course=state.data.courses.at(-1)!, exam=state.data.exams.at(-1)!;
  const paper='exams/'+exam.id+'/', path='courses/'+course.id+'/';
  assert.equal((await call<Exam>(paper,'PATCH',{published:true,audience:'course'})).published,true);
  assert.equal(course.published,false);
  assert.deepEqual(exam.completionCourses,[course.id]);
  await call(path,'PATCH',{published:true});
  state.switchView('learner');
  assert.equal(route('PATCH',paper,undefined,{published:false}).status,403);
  await call(path+'enroll/','POST');
  assert.equal(route('POST',paper+'start/').status,403);
  await call(path+'complete/','POST');
  assert.equal((await call<Exam>(paper)).available_to_me,true);
  state.switchView('admin');
  await call(paper,'PATCH',{published:false});
  assert.equal(createState(storage,now).data.exams.at(-1)?.published,false);
  assert.equal(course.published,true);
  const empty=await call<Exam>('exams/','POST',{title:'No paper'});
  assert.equal(route('PATCH','exams/'+empty.id+'/',undefined,{published:true}).status,400);
  assert.equal(route('PATCH',paper,undefined,{published:'true'}).status,400);
  assert.equal(exam.published,false);
});

test('the earliest eligible enrollment sets the exam clock without borrowing an unfinished link',async()=>{
  const {state,call,route,now}=setup();
  const scheduled=state.data.courses.find(c=>c.id===7)!;
  const session=scheduled.sessions[0];
  const registration=state.data.enrollments.find(e=>e.course===7 && e.user_id===3)!;
  registration.status='approved';
  const exam=state.data.exams.find(e=>e.id===2)!;
  exam.courses.push(1);
  exam.completionCourses=[1];
  const path='exams/2/';
  state.switchView('learner');
  assert.equal((await call<Exam>(path)).starts_at,session.ends_at);
  assert.equal(route('POST',path+'start/').status,403);
  state.switchView('admin');
  await call('courses/7/assessments/','PATCH',{exam:2,allow_before_session_end:true});
  state.switchView('learner');
  assert.equal((await call<Exam>(path)).starts_at,exam.starts_at);
  scheduled.published=false;
  assert.equal((await call<Exam>(path)).available_to_me,false);
  const self=state.data.enrollments.find(e=>e.course===1 && e.user_id===3)!;
  self.completed_at=new Date(now).toISOString();
  assert.equal((await call<Exam>(path)).available_to_me,true);
  state.data.courses[0].release_at=new Date(now+86400000).toISOString();
  assert.equal((await call<Exam>(path)).available_to_me,false);
});

test('SCORM activity paginates newest first, validates cursors and filters before slicing',async()=>{
  const {call,route,state}=setup();
  const path='courses/4/scorm-sessions/';
  type Page={items:{id:number}[];next:number|null};
  await call('scorm/demo-digital-tools/launch/','POST');
  state.switchView('learner');
  for (let i=0;i<24;i++) await call('scorm/demo-digital-tools/launch/','POST');
  const first=await call<Page>(path+'?mine=1');
  assert.equal(first.items.length,20);
  assert.equal(first.next,6);
  const second=await call<Page>(path+'?mine=1&before='+first.next);
  assert.deepEqual(second.items.map(row=>row.id),[5,4,3,2]);
  assert.equal(second.next,null);
  for(const arg of ['before=no','before=-1','before=0','before=2.5','search='+'a'.repeat(101)])
    assert.equal(route('GET',path,new URLSearchParams('mine=1&'+arg)).status,400,arg);
  state.switchView('admin');
  assert.deepEqual((await call<Page>(path+'?mine=1')).items.map(row=>row.id),[1]);
  assert.equal((await call<Page>(path+'?search=missing')).next,null);
  assert.deepEqual((await call<Page>(path+'?before=3')).items.map(row=>row.id),[2,1]);
});

test('each gallery lesson has a separate, localized, portable instructor exam',async()=>{
  const {finalBundle}=await import('./showcase/finalBundle.ts');
  const {default:bank}=await import('./showcase/finals.json',{with:{type:'json'}});
  const {default:messages}=await import('./messages.json',{with:{type:'json'}});
  const data=createData();
  assert.equal(Object.keys(bank).length,4);
  for (const [id,paper] of Object.entries(bank)) {
    const course=data.courses.find(c=>c.package?.id===id)!;
    const source=data.exams.find(e=>e.courses.includes(course.id)&&e.completionCourses?.includes(course.id))!;
    for (const locale of ['en','zh-TW','es'] as const) {
      const translate=(key:string)=>messages[key as keyof typeof messages][locale];
      const {format,exam,questions}=finalBundle(paper,translate);
      assert.equal(format,'exam-bundle/1');
      assert.equal(exam.title,translate(source.title));
      assert.ok(exam.description && exam.description===translate(source.description));
      assert.equal(exam.audience,'course');
      assert.equal(exam.duration_minutes,10);
      assert.equal(exam.pass_score,80);
      assert.equal(exam.max_attempts,2);
      assert.equal(questions.length,5);
      assert.equal(questions.reduce((n,q)=>n+q.points,0),100);
      for (const [i,q] of questions.entries()) {
        const original=source.questions![i];
        assert.equal(q.description,translate(original.description));
        assert.deepEqual(q.options,original.options.map(translate));
        assert.deepEqual(q.solution,original.solution);
        assert.ok(q.explanation && q.explanation===translate(original.explanation!));
        assert.ok(q.options[q.solution[0]]);
        assert.ok(!('id' in q));
      }
    }
  }
});

test('an exam draft can opt into completion release only at creation on one self-paced course', async()=>{
  const {state,call,route}=setup();
  const payload={title:'Companion', style:'standard', audience:'course', published:false, courses:[9],
    release_after_completion:true,questions:[{type:'single',description:'Select',options:['a','b'],solution:[0],points:20}]};
  const created=await call<Exam>('exams/','POST',payload);
  assert.equal(created.published,false);
  assert.deepEqual(state.data.exams.at(-1)?.completionCourses,[9]);
  const count=state.data.exams.length;
  for (const invalid of [{courses:[]},{courses:[7]},{course:9},{courses:[9,10]},{published:true},{audience:'all'},{questions:[]}])
    assert.equal(route('POST','exams/',undefined,{...payload,...invalid}).status,400);
  assert.equal(route('PATCH','exams/'+created.id+'/',undefined,{release_after_completion:true}).status,400);
  state.switchView('learner');
  assert.equal(route('POST','exams/',undefined,payload).status,403);
  assert.equal(state.data.exams.length,count);
});

test('new drafts and companion imports do not inherit the first exam’s audience or retry budget',async()=>{
  const {state,call}=setup();
  const source=state.data.exams[0];
  const settings={title:'Custom source',audience:'people',allowed_users:[3],retry_interval_minutes:720,attempt_reset_minutes:1440};
  await call('exams/'+source.id+'/','PATCH',settings);
  const draft=await call<Exam>('exams/','POST',{title:'From scratch'});
  assert.equal(draft.audience,'all');
  assert.deepEqual(draft.allowed_users,[]);
  const companion=await call<Exam>('exams/','POST',{title:'Import',style:'standard',audience:'course',
    courses:[9],release_after_completion:true,questions:[source.questions![0]]});
  for (const exam of [draft,companion]) {
    assert.equal(exam.published,false);
    assert.equal(exam.retry_interval_minutes,0);
    assert.equal(exam.attempt_reset_minutes,0);
    assert.deepEqual(exam.allowed_users,[]);
  }
  assert.equal(source.retry_interval_minutes,720);
});

test('direct and course grants use the current person, never cached author eligibility',async()=>{
  const {state,call,route}=setup();
  const exam=await call<Exam>('exams/','POST',{...poolDraft(),title:'Audience review',courses:[]});
  const path='exams/'+exam.id+'/';
  const learner=state.data.users[2];
  const paper=state.data.exams.at(-1)!;
  state.switchView('learner');
  for (const [audience,allowed] of [
    ['employees',true],['contractors',false],['people',false],['groups',false],['departments',false],['invitation',false],
  ] as const) {
    paper.audience=audience;
    paper.available_to_me=!allowed;
    assert.equal((await call<Exam>(path)).available_to_me,allowed,audience);
    if(!allowed) assert.equal(route('POST',path+'start/').status,403,audience);
  }
  paper.allowed_users=[learner.id];
  paper.allowed_departments=[learner.department];
  paper.allowed_groups=[state.data.groups.find(g=>g.members.includes(learner.id))!.id];
  for(const audience of ['people','departments','groups'] as const) {
    paper.audience=audience;
    paper.available_to_me=false;
    assert.equal((await call<Exam>(path)).available_to_me,true,audience);
  }
  paper.audience='people';
  paper.allowed_users=[];
  paper.courses=[9];
  paper.completionCourses=[9];
  await call('courses/9/enroll/','POST');
  const enrollment=state.data.enrollments.find(e=>e.course===9&&e.user_id===learner.id)!;
  assert.equal((await call<Exam>(path)).available_to_me,false);
  enrollment.completed_at=new Date().toISOString();
  assert.equal((await call<Exam>(path)).available_to_me,true);
  paper.audience='invitation';
  assert.equal(route('POST',path+'start/').status,403);
});

const requiredPaper = {
  title:'Release inspection', style:'standard', audience:'course', courses:[9], required_training:true,
  questions:[{type:'single',description:'Which lot can ship?',options:['Released','Held'],solution:[0],points:20}],
};

test('mandatory exams are dedicated to one self-paced course and cannot be shared or silently detached', async()=>{
  const {state,call,route}=setup();
  const count=state.data.exams.length;
  for (const invalid of [{required_training:'true'},{release_after_completion:true},{courses:[]},{courses:[7]},{courses:[9,10]},
      {course:9},{published:true},{audience:'all'},{questions:[]}])
    assert.equal(route('POST','exams/',undefined,{...requiredPaper,...invalid}).status,400);
  assert.equal(state.data.exams.length,count);
  const {id:exam}=await call<Exam>('exams/','POST',requiredPaper);
  const path='courses/9/assessments/', paper='exams/'+exam+'/';
  const get=async()=>(await call<{linked:Course['assessments']}>(path)).linked.find(q=>q.id===exam)!;
  assert.equal((await get()).release,'required');
  const link=(await call<Exam>(paper)).course_links[0];
  assert.equal(link.can_remove,false);
  assert.equal(link.release,'required');
  assert.equal(route('POST',path,undefined,{exam,attach:false}).status,400);
  assert.equal(route('POST',path,undefined,{exam,publish:true}).status,400);
  assert.equal(route('POST','courses/10/assessments/',undefined,{exam}).status,400);
  for (const changes of [{required_training:false},{course:10},{courses:[]},{courses:[9,10]},{audience:'all'}])
    assert.equal(route('PATCH',paper,undefined,{title:'Updated',...changes}).status,400);
  await call(path,'PATCH',{exam,release:'after_completion'});
  assert.equal((await get()).release,'after_completion');
  await call(path,'PATCH',{exam,release:'required'});
  await call(paper,'PATCH',{published:true});
  await call(path,'PATCH',{exam,release:'required'});
  assert.equal(route('PATCH',path,undefined,{exam,release:'immediate'}).status,400);
  assert.equal(route('POST','general-invitations/',undefined,{exam}).status,400);
  const overview=await call<TrainingOverview>('courses/9/training/');
  assert.equal(overview.quizzes.find(q=>q.id===exam)?.release,'required');
});

test('mandatory conversion rejects existing attempts, invitations and shared or published exams',async()=>{
  const {state,call,route}=setup();
  const {id:exam}=await call<Exam>('exams/','POST',{...requiredPaper,required_training:false});
  const path='courses/9/assessments/';
  const convert=()=>route('PATCH',path,undefined,{exam,release:'required'}).status;
  const locked=async()=>(await call<{linked:{id:number;requirement_locked:boolean}[]}>(path))
    .linked.find(q=>q.id===exam)!.requirement_locked;
  const paper=state.data.exams.at(-1)!;
  paper.courses.push(10);
  assert.equal(convert(),400);
  paper.courses.pop();
  paper.published=true;
  assert.equal(convert(),400);
  paper.published=false;
  assert.equal(await locked(),false);
  state.data.attempts.push({...state.data.attempts[0],exam_id:exam});
  assert.equal(await locked(),true);
  assert.equal(convert(),400);
  state.data.attempts.pop();
  state.data.generalInvitations.push({...state.data.generalInvitations[0],exam});
  assert.equal(await locked(),true);
  assert.equal(convert(),400);
  state.data.generalInvitations.pop();
  assert.equal(convert(),200);
});

test('mandatory curriculum requires study before assessment, ignores grants, and reports only current proof of qualification',async()=>{
  const {state,call,route,now}=setup();
  const selection={country:'TW',ids:['quality-hold']};
  assert.equal(route('POST','settings/curriculum/',undefined,{...selection,required_training:'false'}).status,400);
  await call('settings/curriculum/','POST',{...selection,required_training:true});
  const course=state.data.courses.at(-1)!, exam=state.data.exams.at(-1)!;
  const path='courses/'+course.id+'/', paper='exams/'+exam.id+'/';
  await call(path,'PATCH',{published:true});
  await call(paper,'PATCH',{published:true});
  const download=()=>route('GET',path+'grades/',new URLSearchParams('csv=1')).text();
  const mine=async()=>(await call<{rows:{qualification:string}[]}>(path+'grades/?mine=1')).rows[0].qualification;
  state.switchView('learner');
  state.data.assignments.push({...state.data.assignments[0],kind:'exam',target_id:exam.id,user_id:3,available:true});
  assert.equal((await call<Course>(path)).assessments.length,0);
  assert.equal(route('POST',paper+'start/').status,403);
  await call(path+'enroll/','POST');
  const [locked]=(await call<Course>(path)).assessments;
  assert.equal(locked.release,'required');
  assert.equal(locked.available_to_me,false);
  assert.equal('questions' in locked,false);
  assert.equal(await mine(),'study');
  assert.equal(route('POST',paper+'start/').status,403);
  await call(path+'complete/','POST');
  assert.equal(await mine(),'exam');
  const first=await call<Attempt>(paper+'start/','POST');
  await call('attempts/'+first.id+'/','POST',{answers:{}});
  assert.equal(await mine(),'retake');
  const second=await call<Attempt>(paper+'start/','POST');
  const attempt=state.data.attempts.find(a=>a.id===second.id)!;
  const answers=Object.fromEntries(attempt.questions.map(q=>[q.id,q.solution]));
  await call('attempts/'+second.id+'/','POST',{answers});
  assert.equal(await mine(),'qualified');
  state.switchView('admin');
  const csv=await download();
  assert.match(csv.split('\r\n')[0],/,"qualification"$/);
  assert.match(csv.trim(),/,"qualified"$/);
  state.switchView('learner');
  attempt.status='pending_review';
  assert.equal(await mine(),'review');
  attempt.status='graded';
  for (const row of state.data.attempts.filter(a=>a.exam_id===exam.id)) row.started_at=new Date(now-1000).toISOString();
  const [reset]=(await call<Course>(path)).assessments;
  assert.equal(reset.has_passed,false);
  assert.equal(reset.last_result,null);
  assert.equal(reset.attempts_remaining,0);
  assert.equal(await mine(),'exam');
});

test('mandatory exams stay outside guest training links and count together only after publication', async()=>{
  const {state,call,route}=setup();
  const path='courses/9/';
  const one=await call<Exam>('exams/','POST',requiredPaper);
  const two=await call<Exam>('exams/','POST',requiredPaper);
  const download=()=>route('GET',path+'grades/',new URLSearchParams('csv=1')).text();
  assert.doesNotMatch(await download(),/"qualification"/);
  await call('exams/'+one.id+'/','PATCH',{published:true});
  const link=await route('POST',path+'links/',undefined,{materials:'always',max_attempts:2,days:90}).json();
  await call('guest/training/exchange/','POST',{token:link.id});
  await call('guest/email/request/','POST',{email:'visitor@example.test'});
  const verified=await call<{quizzes:{exam_id:number}[]}>('guest/email/verify/','POST',{code:'123456'});
  assert.ok(!verified.quizzes.some(q=>q.exam_id===one.id));
  assert.equal(route('POST','guest/training/quiz/',undefined,{exam:one.id}).status,403);
  await call('guest/end/','POST');
  state.switchView('learner');
  await call(path+'enroll/','POST');
  state.data.enrollments.at(-1)!.completed_at=new Date(state.data.attempts[0].started_at).toISOString();
  state.data.attempts.push({...state.data.attempts[0],exam_id:one.id,user_id:3,status:'graded',passed:true});
  const mine=async()=>(await call<{rows:{qualification:string}[]}>(path+'grades/?mine=1')).rows[0].qualification;
  assert.equal(await mine(),'qualified');
  state.data.exams.find(e=>e.id===two.id)!.published=true;
  assert.equal(await mine(),'exam');
  state.data.attempts.push({...state.data.attempts.at(-1)!,exam_id:two.id});
  assert.equal(await mine(),'qualified');
});

test('mandatory attempt read, heartbeat, resume and writes stop after revocation while unrelated grades stay independent',async()=>{
  const {state,call,route}=setup();
  await call('settings/curriculum/','POST',{country:'TW',ids:['quality-hold'],required_training:true});
  const course=state.data.courses.at(-1)!, exam=state.data.exams.at(-1)!;
  course.published=true;
  const path='courses/'+course.id+'/', start='exams/'+exam.id+'/start/';
  state.switchView('learner');
  await call(path+'enroll/','POST');
  const report=await call<{rows:{qualification:string|null}[]}>(path+'grades/?mine=1');
  assert.equal(report.rows[0].qualification,null);
  exam.published=true;
  await call(path+'complete/','POST');
  const seat=state.data.enrollments.find(r=>r.course===course.id&&r.user_id===state.data.userId)!;
  const attempt=await call<Attempt>(start,'POST');
  const url='attempts/'+attempt.id+'/';
  seat.status='removed';
  for (const [method,api] of [['POST',start],['GET',url],['POST',url+'heartbeat/'],['PATCH',url],['POST',url]]) {
    assert.equal(route(method,api,undefined,{answer_revision:attempt.answer_revision,answers:{}}).status,403);
  }
  assert.equal(state.data.attempts.find(a=>a.id===attempt.id)?.status,'in_progress');
  seat.status='approved';
  assert.equal((await call<Attempt>(start,'POST')).id,attempt.id);
});

test('mandatory course prerequisites do not use a pass from before current study', async()=>{
  const {state,call,now}=setup();
  await call('settings/curriculum/','POST',{country:'TW',ids:['quality-hold'],required_training:true});
  const course=state.data.courses.at(-1)!, exam=state.data.exams.at(-1)!;
  course.published=exam.published=true;
  const next=await call<Course>('courses/','POST',{title:'Advanced',published:true,prerequisite:course.id,require_exam_pass:true});
  state.switchView('learner');
  await call('courses/'+course.id+'/enroll/','POST');
  await call('courses/'+course.id+'/complete/','POST');
  const result={...state.data.attempts[0],exam_id:exam.id,user_id:3,status:'graded',passed:true,started_at:new Date(now-1000).toISOString()};
  state.data.attempts.push(result);
  const blocked=async()=>(await call<Course>('courses/'+next.id+'/')).enrollment_block;
  assert.equal(await blocked(),'passes');
  const target=state.data.courses.find(c=>c.id===next.id)!;
  target.require_exam_pass=false;
  assert.equal(await blocked(),'prerequisite');
  result.started_at=new Date(now).toISOString();
  result.passed=false;
  assert.equal(await blocked(),'prerequisite');
  result.passed=true;
  assert.equal(await blocked(),null);
  target.require_exam_pass=true;
  assert.equal(await blocked(),null);
});

test('mandatory assignments and personal records follow qualification without overwriting the study timestamp', async()=>{
  const {state,call,now}=setup();
  await call('settings/curriculum/','POST',{country:'TW',ids:['quality-hold'],required_training:true});
  const course=state.data.courses.at(-1)!, first=state.data.exams.at(-1)!;
  const second=await call<Exam>('exams/','POST',{...requiredPaper,courses:[course.id]});
  course.published=first.published=true;
  await call('exams/'+second.id+'/','PATCH',{published:true});
  const assignment={...state.data.assignments[0],id:100,kind:'course',target_id:course.id,user_id:3,available:true,
    due_at:new Date(now-1000).toISOString()};
  state.data.assignments.push(assignment);
  type Row={id:number;qualification?:string;status:string;completed_at:string|null;overdue:boolean};
  const assigned=async(report=false)=>(await call<Row[]>('assignments/'+(report?'?report=1':''))).find(a=>a.id===assignment.id)!;
  const records=async()=>(await call<{courses:Row[]}>('learning/records/3/')).courses;
  const record=async()=>(await records()).find(c=>c.id===course.id)!;
  state.switchView('learner');
  const path='courses/'+course.id+'/';
  assert.equal('qualification' in await assigned(),false);
  await call(path+'enroll/','POST');
  assert.equal((await assigned()).qualification,'study');
  assert.equal((await record()).qualification,'study');
  assert.ok((await records()).filter(c=>c.id!==course.id).every(row=>!('qualification' in row)));
  assert.ok((await call<Row[]>('assignments/')).filter(a=>a.id!==assignment.id).every(row=>!('qualification' in row)));
  await call(path+'complete/','POST');
  const study=new Date(now).toISOString(), last=new Date(now+5000).toISOString();
  const attempt={...state.data.attempts[0],user_id:3,exam_id:first.id,started_at:study,submitted_at:study,status:'graded',passed:true};
  state.data.attempts.push(attempt,{...attempt,exam_id:second.id,user_id:4},
    {...attempt,exam_id:second.id,started_at:new Date(now-1000).toISOString()});
  const check=async(qualification:string,status:string,date:string|null=null)=>{
    const a=await assigned(), c=await record();
    assert.equal(a.qualification,qualification);
    assert.equal(a.status,status);
    assert.equal(a.completed_at,date);
    assert.equal(a.overdue,date===null);
    assert.equal(c.qualification,qualification);
    assert.equal(c.completed_at,study);
  };
  await check('exam','in_progress');
  state.data.attempts.push({...attempt,exam_id:second.id,passed:false});
  await check('retake','in_progress');
  const final={...attempt,exam_id:second.id,status:'pending_review',submitted_at:last};
  state.data.attempts.push(final);
  await check('review','pending_review');
  final.status='graded';
  await check('qualified','completed',last);
  state.data.attempts.unshift({...final,submitted_at:new Date(now+10000).toISOString()});
  await check('qualified','completed',last);
  state.switchView('admin');
  assert.equal((await assigned(true)).completed_at,last);
  assert.equal((await record()).qualification,'qualified');
  state.data.enrollments.find(e=>e.course===course.id&&e.user_id===3)!.status='removed';
  assert.equal((await assigned(true)).completed_at,null);
  assert.equal('qualification' in await assigned(true),false);
  assert.equal((await record()),undefined);
});

test('missed lessons follow the frozen question, not the shuffled position or a hidden review', async () => {
  const {state, call} = setup();
  state.switchView('learner');
  for (const course of state.data.courses.filter(c => c.package)) {
    const paper = state.data.exams.find(e => e.courses.includes(course.id))!;
    const scorm = 'scorm/' + course.package!.id + '/';
    const {nonce} = await call(scorm + 'launch/', 'POST');
    await call(scorm + 'commit/', 'POST', {nonce, sequence:1, cmi:{'cmi.completion_status':'completed'}});
    const attempt = await call<Attempt>('exams/' + paper.id + '/start/', 'POST');
    assert.equal(attempt.study_links, undefined);
    const path = 'attempts/' + attempt.id + '/';
    const fail = await call<Attempt>(path, 'POST', {answers:{}});
    const slug = course.package!.id.slice(5);
    assert.deepEqual(fail.study_links?.map(item => item.path), [1,2,3].map(lesson => '/?course=' + slug + '&lesson=' + lesson));
    paper.allow_response_review = false;
    assert.equal((await call<Attempt>(path)).study_links, undefined);
    paper.allow_response_review = true;
    paper.courses = [];
    assert.equal((await call<Attempt>(path)).study_links, undefined);
  }
});

test('the gallery loads only the requested region and a cancelled install leaves no drafts', async () => {
  const state = createState();
  const curriculum = {};
  const route = createRouter(state, {curriculum});
  const origin = 'https://example.com';
  const fetch = demoFetch(() => {throw new Error('unexpected network call');}, route, origin, '/api/', curriculum);
  const endpoint = '/api/settings/curriculum/';
  await fetch('/api/courses/');
  assert.deepEqual(curriculum, {});
  const tw = await fetch(endpoint + '?country=TW');
  assert.deepEqual((await tw.json()).items, taiwan);
  assert.deepEqual(Object.keys(curriculum), ['TW']);
  const start = state.data.courses.length;
  const controller = new AbortController();
  const install = fetch(endpoint, {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({country:'US', ids:[usa[0].id]}), signal:controller.signal});
  controller.abort();
  await assert.rejects(install, {name:'AbortError'});
  assert.equal(state.data.courses.length, start);
  assert.deepEqual((await (await fetch(endpoint + '?country=US')).json()).items, usa);
});
