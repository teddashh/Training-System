import type { Course } from '../src/types.ts';
import type { DemoData } from './data.ts';
import { afterStudy } from './courseGrades.ts';

export function registrationWindow(course: Course, now: number) {
  if (course.enrollment_opens_at && Date.parse(course.enrollment_opens_at) > now) return 'early';
  if (course.enrollment_closes_at && Date.parse(course.enrollment_closes_at) <= now) return 'closed';
  return null;
}

export function missingRequirement(data: DemoData, course: Course, user: number | null) {
  if (!course.prerequisite) return null;
  const completed = data.enrollments.find(row => row.course === course.prerequisite && row.user_id === user &&
    row.status === 'approved' && row.completed_at && row.progress === 100 && row.progress_known !== false && row.attendance !== 'absent');
  if (!completed) return 'prerequisite';
  const exams = data.exams.filter(exam => exam.published && exam.courses.includes(course.prerequisite!) &&
    (course.require_exam_pass || exam.requiredCourse === course.prerequisite));
  if (!exams.length) return course.require_exam_pass ? 'passes' : null;
  return exams.every(exam => data.attempts.some(attempt => attempt.exam_id === exam.id &&
    attempt.user_id === user && attempt.status === 'graded' && attempt.passed &&
    (!exam.requiredCourse || afterStudy(attempt,completed.completed_at)))) ? null : course.require_exam_pass ? 'passes' : 'prerequisite';
}

// Keep editor input separate from server-owned enrolments, sessions, packages and permissions.
export function saveCourse(courses: Course[], original: Course | undefined, body: Record<string, unknown>, now: number): Course | string {
  const course: Course = original ? {...original} : {
    id: Math.max(0, ...courses.map(c => c.id)) + 1, title: '', description: '', category: '', cover: 'learning-skills',
    duration_minutes: 30, published: false, blocks: [], assessments: [], venue: 'online', server_time: new Date(now).toISOString(),
    delivery_mode: 'self_paced', release_at: null, sessions: [], requires_approval: false, can_learn: false, enrollment: null,
    can_manage: true, package: null, progress: null, enrolled_count: 0, created_at: new Date(now).toISOString(),
  };
  for (const key of ['title', 'description', 'category', 'cover'] as const) {
    if (typeof body[key] === 'string') course[key] = body[key].trim();
  }
  if (!course.title) return 'This field may not be blank.';
  for (const key of ['hidden', 'require_exam_pass', 'requires_approval', 'published'] as const) {
    if (typeof body[key] === 'boolean') course[key] = body[key];
  }
  if (body.delivery_mode === 'scheduled' || body.delivery_mode === 'self_paced') course.delivery_mode = body.delivery_mode;
  if (body.venue === 'onsite' || body.venue === 'online') course.venue = body.venue;
  if (typeof body.duration_minutes === 'number' && body.duration_minutes > 0) course.duration_minutes = body.duration_minutes;
  if (Array.isArray(body.blocks) && body.blocks.every(block => typeof block?.text === 'string')) course.blocks = structuredClone(body.blocks);
  for (const key of ['release_at', 'enrollment_opens_at', 'enrollment_closes_at'] as const) {
    if (!(key in body)) continue;
    const value = body[key];
    if (value !== null && (typeof value !== 'string' || !Number.isFinite(Date.parse(value)))) return 'Enter a valid date and time.';
    course[key] = value;
  }
  if (course.enrollment_opens_at && course.enrollment_closes_at && Date.parse(course.enrollment_opens_at) >= Date.parse(course.enrollment_closes_at))
    return 'Course registration must open before it closes.';
  if ('prerequisite' in body) {
    if (body.prerequisite !== null && !courses.some(c => c.id === body.prerequisite)) return 'Select an available prerequisite course.';
    course.prerequisite = body.prerequisite as number | null;
  }
  if (course.require_exam_pass && !course.prerequisite) return 'Select a prerequisite course first.';
  const seen = new Set([course.id]);
  for (let id = course.prerequisite; id; id = courses.find(c => c.id === id)?.prerequisite) {
    if (seen.has(id)) return 'A course cannot require itself, even through another course.';
    seen.add(id);
  }
  if (original && JSON.stringify(original.blocks) !== JSON.stringify(course.blocks))
    course.current_version = (original.current_version || 1) + 1;
  if (original) Object.assign(original, course);
  else courses.push(course);
  return course;
}
