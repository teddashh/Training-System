import type { Course, GradingPolicy } from '../src/types.ts';
import type { qualificationLabels } from '../src/courseProgress.ts';
import type { DemoAttempt, DemoEnrollment, DemoExam } from './data.ts';

export function courseSections(course: Pick<Course, 'blocks' | 'package' | 'venue' | 'current_version'>, dates: Partial<Record<string, string>> = {}) {
  if (course.package || course.venue === 'onsite') return [];
  const starts = course.blocks.flatMap((b, i) => i === 0 || b.type === 'heading' ? [i] : []);
  return starts.map((start, i) => {
    const end = (starts[i+1] ?? course.blocks.length) - 1;
    const id = [course.current_version || 1, start, end].join('-');
    const block = course.blocks[start];
    return {id, end, title:block.type === 'heading' ? block.text : '', completed:!!dates[id], completed_at:dates[id] ?? null};
  });
}

export function normalizePolicy(input: unknown, examIds: number[]): GradingPolicy | string | null {
  if (input === null) return null;
  const policy = input as GradingPolicy;
  const percent = (n: number) => Number.isInteger(n) && n >= 0 && n <= 100;
  if (!policy || typeof policy.name !== 'string' || !policy.name.trim() || policy.name.length > 100 ||
      typeof policy.visible !== 'boolean' || !percent(policy.course_weight) || !Array.isArray(policy.exams) ||
      !Array.isArray(policy.ranges)) return 'Check the required fields.';
  if (policy.exams.some(e => !e || !examIds.includes(e.id) || !percent(e.weight) || !e.weight) ||
      new Set(policy.exams.map(e => e.id)).size !== policy.exams.length) return 'Use each linked exam at most once.';
  if (policy.exams.reduce((sum, e) => sum + e.weight, policy.course_weight) !== 100) return 'The weights must add up to 100%.';
  const bands = policy.ranges;
  if (bands.length > 20 || !bands.some(b => b?.minimum === 0) ||
      bands.some(b => !b || typeof b.label !== 'string' || !b.label.trim() || b.label.length > 40 || !percent(b.minimum)) ||
      new Set(bands.map(b => b.label.trim().toLowerCase())).size !== bands.length ||
      new Set(bands.map(b => b.minimum)).size !== bands.length)
    return 'Use distinct grade labels and minimum scores. Start at zero.';
  return {name:policy.name.trim(), visible:policy.visible, course_weight:policy.course_weight,
    exams:policy.exams.map(({id,weight}) => ({id,weight})),
    ranges:bands.map(({label,minimum}) => ({label:label.trim(), minimum})).sort((a,b) => b.minimum-a.minimum)};
}

export function afterStudy(attempt: DemoAttempt, completed: string | null | undefined) {
  return !!completed && Date.parse(attempt.started_at) >= Date.parse(completed);
}

export function requiredByCourse(exams: DemoExam[]) {
  const courses = new Map<number, Set<number>>();
  for (const {id,published,requiredCourse} of exams) {
    if (!published || requiredCourse === undefined) continue;
    const ids = courses.get(requiredCourse);
    if (ids) ids.add(id);
    else courses.set(requiredCourse,new Set([id]));
  }
  return courses;
}

export function qualification(row: DemoEnrollment | undefined, required: Set<number> | undefined,
    attempts: DemoAttempt[]): {state:keyof typeof qualificationLabels | null; earnedAt:string | null} {
  if (!required?.size || row?.status !== 'approved') return {state:null, earnedAt:null};
  if (!row.completed_at) return {state:'study', earnedAt:null};
  const passed = new Map<number,string>();
  const review = new Set<number>(), failed = new Set<number>();
  for (const attempt of attempts) {
    const id = attempt.exam_id;
    if (attempt.user_id !== row.user_id || !required.has(id) || !afterStudy(attempt,row.completed_at)) continue;
    if (attempt.status === 'pending_review') review.add(id);
    if (attempt.status !== 'graded') continue;
    if (!attempt.passed) failed.add(id);
    else {
      const earned = attempt.submitted_at || row.completed_at, prior = passed.get(id);
      if (!prior || Date.parse(earned) < Date.parse(prior)) passed.set(id,earned);
    }
  }
  const missing = [...required].filter(id => !passed.has(id));
  if (!missing.length) {
    // Later retakes do not move the first date on which every required paper had a pass.
    const earnedAt = [...passed.values()].reduce((a,b) => Date.parse(a) > Date.parse(b) ? a : b);
    return {state:'qualified', earnedAt};
  }
  if (missing.some(id => review.has(id))) return {state:'review', earnedAt:null};
  return {state:missing.some(id => failed.has(id)) ? 'retake' : 'exam', earnedAt:null};
}

export function gradeRow(row: DemoEnrollment, policy: GradingPolicy | null, modules: ReturnType<typeof courseSections>,
    scores: Record<number, number>, required?: Set<number>, attempts: DemoAttempt[] = []) {
  const progress = row.progress_known === false ? null : row.progress;
  let score: number|null = null, grade: string|null = null;
  if (policy && (!policy.course_weight || progress !== null) && policy.exams.every(exam => scores[exam.id] != null)) {
    const sum = policy.exams.reduce((n, e) => n + scores[e.id] * e.weight, (progress || 0) * policy.course_weight);
    score = Math.round(sum)/100;
    grade = policy.ranges.find(band => score! >= band.minimum)?.label ?? null;
  }
  return {username:row.username, person:row.person, session:row.session?.title || '', progress, completed_at:row.completed_at,
    score, grade, modules, scores, qualification:qualification(row,required,attempts).state};
}

export function gradeCsv(id: number, rows: ReturnType<typeof gradeRow>[], policy: GradingPolicy | null, required: boolean) {
  const columns = ['username', 'person', 'session', 'progress', 'completed_at', 'score', 'grade'] as const;
  const ids = policy?.exams.map(item => item.id) || [];
  const values = rows.map(row => [...columns.map(key => row[key]), JSON.stringify(row.modules),
    ...ids.map(key => row.scores[key]), ...(required ? [row.qualification] : [])]);
  const records = [[...columns, 'modules', ...ids.map(pk => 'exam_' + pk), ...(required ? ['qualification'] : [])], ...values];
  return reportCsv('course-' + id + '-grades.csv', records);
}

export function reportCsv(filename:string, records:unknown[][]) {
  const csv = records.map(row => row.map(value => {
    const text = String(value ?? '');
    const safe = /^[\p{Cc}\p{Cf}]|^[\s\p{Cc}\p{Cf}]*[=+@-]/u.test(text) ? "'" + text : text;
    return '"' + safe.replaceAll('"', '""') + '"';
  }).join(',')).join('\r\n');
  return new Response('\uFEFF' + csv + '\r\n', {headers:{'Content-Type':'text/csv; charset=utf-8',
    'Content-Disposition':'attachment; filename="' + filename + '"'}});
}
