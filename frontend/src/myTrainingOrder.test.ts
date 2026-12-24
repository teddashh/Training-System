import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Course, Enrollment } from './types';
import { myTrainingTier, orderMyTraining } from './myTrainingOrder.ts';

test('a completed lesson stays in the work queue until its required exam is passed', () => {
  const row = course('Compliance', {completed_at: at(-1000), status: 'approved'}, 100);
  row.assessments = [{release: 'required', published: true, has_passed: false} as Course['assessments'][number]];
  assert.equal(myTrainingTier(row, now), 1);
  row.assessments[0].has_passed = true;
  assert.equal(myTrainingTier(row, now), 2);
});

const now = Date.parse('2026-11-18T12:00:00Z');
const at = (offset: number) => new Date(now + offset).toISOString();
const session = (start: number, end = start + 3600000) => ({starts_at: at(start), ends_at: at(end)} as NonNullable<Enrollment['session']>);
const course = (title: string, enrollment: Partial<Enrollment> = {}, progress = 0) =>
  ({title, enrollment, progress} as Course);
const ordered = (courses: Course[]) => orderMyTraining(courses, () => now).map(c => c.title);

test('My Training orders the three tiers and preserves the middle tier server order without mutating input', () => {
  const rows = [course('Completed', {completed_at: at(-1000)}), course('Middle B'),
    course('Upcoming', {session: session(1000)}), course('Middle A')];
  const original = [...rows];
  assert.deepEqual(ordered(rows), ['Upcoming', 'Middle B', 'Middle A', 'Completed']);
  assert.deepEqual(rows, original);
  assert.notStrictEqual(orderMyTraining(rows, () => now), rows);
  assert.deepEqual(ordered([]), []);
});

test('My Training sorts own sessions by start then title, including running and cancelled sessions', () => {
  const cancelled = course('Cancelled', {session: {...session(2000), cancelled: true}});
  cancelled.sessions = [session(-2000) as Course['sessions'][number]];
  assert.deepEqual(ordered([
    course('Middle'), course('Zulu', {session: session(1000)}), cancelled,
    course('Running', {session: session(-1000)}), course('Alpha', {session: session(1000)}),
  ]), ['Running', 'Alpha', 'Zulu', 'Cancelled', 'Middle']);
});

test('My Training sorts completion dates newest first, then undated completions by title', () => {
  assert.deepEqual(ordered([
    course('Undated Zulu', {}, 100), course('Older', {completed_at: at(-2000)}),
    course('Dated Zulu', {completed_at: at(-1000)}), course('Undated Alpha', {completed_at: null}, 100),
    course('Dated Alpha', {completed_at: at(-1000)}),
  ]), ['Dated Alpha', 'Dated Zulu', 'Older', 'Undated Alpha', 'Undated Zulu']);
});

test('My Training keeps completion precedence and puts ended absent sessions in the middle tier', () => {
  const absent = course('Absent', {attendance: 'absent', session: session(-3600000, 0), completed_at: at(-1000)}, 100);
  assert.deepEqual(ordered([
    course('Completed future session', {session: session(1000)}, 100), absent,
    course('Future absent', {attendance: 'absent', session: session(2000)}),
    course('Unmarked ended', {session: session(-3600000, 0)}),
  ]), ['Future absent', 'Absent', 'Unmarked ended', 'Completed future session']);
});
