import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Exam } from './types';
import { orderMyExams } from './myExamsOrder.ts';

const now = Date.parse('2026-11-18T12:00:00Z');
const at = (offset: number) => new Date(now + offset).toISOString();
const exam = (title: string, values: Partial<Exam> = {}) => ({title, active_attempt_id: null,
  last_result: null, has_passed: false, attempts_remaining: 2, starts_at: null, ends_at: null,
  assignment_due_at: null, ...values} as Exam);
const ordered = (rows: readonly Exam[]) => orderMyExams(rows, now).map(e => e.title);

test('My Exams puts dated to-dos first by due time, then undated to-dos, closed, and completed', () => {
  assert.deepEqual(ordered([
    exam('Passed', {has_passed: true, assignment_due_at: at(-5000)}),
    exam('Undated Zulu'), exam('Closed', {ends_at: at(-1), assignment_due_at: at(-4000)}),
    exam('Later due', {assignment_due_at: at(2000)}), exam('Undated Alpha'),
    exam('Overdue', {assignment_due_at: at(-1000)}), exam('Soon due', {assignment_due_at: at(1000)}),
  ]), ['Overdue', 'Soon due', 'Later due', 'Undated Zulu', 'Undated Alpha', 'Closed', 'Passed']);
});

test('My Exams preserves server order for tied dates, undated to-dos, closed and completed', () => {
  assert.deepEqual(ordered([
    exam('Completed Zulu', {has_passed: true}), exam('Closed Zulu', {ends_at: at(-1)}),
    exam('Undated Zulu'), exam('Due Zulu', {assignment_due_at: at(1000)}),
    exam('Completed Alpha', {attempts_remaining: 0, assignment_due_at: at(-1000)}),
    exam('Due Alpha', {assignment_due_at: at(1000)}), exam('Undated Alpha'),
    exam('Closed Alpha', {ends_at: at(-2000), assignment_due_at: at(-1000)}),
  ]), ['Due Zulu', 'Due Alpha', 'Undated Zulu', 'Undated Alpha',
    'Closed Zulu', 'Closed Alpha', 'Completed Zulu', 'Completed Alpha']);
});

test('My Exams uses the supplied time for all rows and retains learner-state precedence', () => {
  const rows = [exam('Boundary', {ends_at: at(0)}), exam('Passed closed', {has_passed: true, ends_at: at(-1)}),
    exam('Upcoming', {starts_at: at(1000)}),
    exam('Active passed closed', {active_attempt_id: 'active', has_passed: true, ends_at: at(-1)}),
    exam('Retake', {last_result: {id: 'failed', status: 'graded', passed: false, score: 0}})];
  assert.deepEqual(ordered(rows), ['Upcoming', 'Active passed closed', 'Retake', 'Boundary', 'Passed closed']);
  assert.deepEqual(orderMyExams(rows, now - 1).map(e => e.title),
    ['Boundary', 'Upcoming', 'Active passed closed', 'Retake', 'Passed closed']);
});

test('My Exams returns a new list without mutating the input or its rows, including an empty list', () => {
  const completed = Object.freeze(exam('Completed', {has_passed: true}));
  const todo = Object.freeze(exam('To-do'));
  const rows = Object.freeze([completed, todo]);
  const result = orderMyExams(rows, now);
  assert.deepEqual(result, [todo, completed]);
  assert.deepEqual(rows, [completed, todo]);
  assert.notStrictEqual(result, rows);
  assert.deepEqual(ordered([]), []);
});
