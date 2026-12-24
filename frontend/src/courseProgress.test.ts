import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import type { Assessment, Course } from './types';
import { courseProgressLabels, requiredExamLabel, trainingStatus } from './courseProgress.ts';

const required = {release: 'required', published: true, available_to_me: true, has_passed: false, attempts_remaining: 1} as Assessment;

test('training requires actual lesson completion and a qualifying pass on every published required paper', () => {
  const course = {enrollment: {status: 'approved'}, assessments: [required], progress: 100} as Course;
  assert.equal(trainingStatus(course), 'study');
  course.enrollment!.completed_at = '2026-12-21T08:00:00Z';
  const passed = {...required, has_passed: true};
  course.assessments = [passed, {...required, attempts_remaining: 0}];
  assert.equal(trainingStatus(course), 'exam');
  course.assessments = [passed, {...required, published: false}, {...required, release: 'after_completion'}];
  assert.equal(trainingStatus(course), 'qualified');
  course.assessments.shift();
  assert.equal(trainingStatus(course), null);
});

test('exam instructions distinguish locked, review, retry, exhausted and qualified attempts', () => {
  const last_result = {id: 'attempt', score: 40, passed: false, status: 'graded'};
  const failed = {...required, last_result};
  assert.equal(requiredExamLabel({...required, available_to_me: false}, 0), 'Complete the course to unlock this required exam.');
  assert.equal(requiredExamLabel(required, 0), 'Required exam');
  assert.equal(requiredExamLabel({...failed, active_attempt_id: 'resume'}, 0), 'Required exam in progress');
  assert.equal(requiredExamLabel({...failed, last_result: {...last_result, passed: null, status: 'pending_review'}}, 0), 'Awaiting grading');
  assert.equal(requiredExamLabel(failed, 0), 'Retake required');
  assert.equal(requiredExamLabel({...failed, attempts_remaining: 0, next_round_at: '2027-01-01T08:00:00Z'}, 0), 'Retake required');
  assert.equal(requiredExamLabel({...failed, attempts_remaining: 0}, 0), 'No attempts remaining');
  assert.equal(requiredExamLabel({...failed, has_passed: true}, 0), 'Required exam passed');
});

test('a personal course card calls a course started only for measured progress between 0 and 100', () => {
  const cases: [Parameters<typeof courseProgressLabels>[0], string, string][] = [
    [{ progress: 0 }, 'Not started', 'Open'],
    [{ progress: 1 }, 'In progress', 'Continue'],
    [{ progress: 99, progress_known: true }, 'In progress', 'Continue'],
    [{ progress: 100 }, 'Not started', 'Open'],
    [{ progress: null }, 'Not started', 'Open'],
    [{ progress: 50, progress_known: false }, 'Not started', 'Open'],
    [{ progress: null, progress_known: false }, 'Not started', 'Open'],
  ];
  for (const [course, status, action] of cases)
    assert.deepEqual(courseProgressLabels(course), { status, action }, JSON.stringify(course));
});

test('only an explicit absence after the own session ends prevents completion', async () => {
  const { endedAbsent } = await import('./courseProgress.ts');
  const row = {enrollment: {attendance: 'absent', session: {ends_at: new Date(2000).toISOString()}}} as import('./types').Course;
  assert.equal(endedAbsent(row, 1999), false);
  assert.equal(endedAbsent(row, 2000), true);
  row.enrollment!.attendance = '';
  assert.equal(endedAbsent(row, 3000), false);
  delete row.enrollment!.attendance;
  assert.equal(endedAbsent(row, 3000), false);
  assert.equal(endedAbsent({enrollment: null}, 3000), false);
});
