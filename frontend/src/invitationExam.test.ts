import test from 'node:test';
import assert from 'node:assert/strict';
import {invitationExam, canInvite} from './invitationExam.ts';
const exams = [{id: 41, can_manage: true, published: true}, {id: 24, can_manage: true, published: true}, {id: 30, can_manage: false, published: true}];
test('exam menu context wins over list sorting for every invitation form', () => {
  assert.equal(invitationExam(exams, '24'), '24');
  assert.equal(invitationExam([...exams].reverse(), '24'), '24');
});
test('invalid, unavailable or not-yet-loaded context never falls back to another exam', () => {
  for (const requested of ['999', '30', '0', 'NaN']) assert.equal(invitationExam(exams, requested), '');
  assert.equal(invitationExam([], '24'), '');
  assert.equal(invitationExam([{id: 24, can_manage: true, published: false}], '24'), '');
});
test('unscoped invitations keep a published manageable default', () => {
  assert.equal(invitationExam(exams), '41');
});

test('a required exam cannot be invited by deep link or selected as a default', () => {
  const required = {...exams[0], course_links: [{id: 4, title: 'Inspection', can_remove: false, release: 'required' as const}]};
  const rows = [required, exams[1]];
  assert.deepEqual(rows.filter(canInvite), [exams[1]]);
  assert.equal(invitationExam(rows, '41'), '');
  assert.equal(invitationExam(rows), '24');
});
