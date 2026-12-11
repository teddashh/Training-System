import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { attemptPlayerPolicy, examStyle, quizRuleLines } from './examStyle.ts';

test('internal rules distinguish restart, inactivity and submission; only timed exams mention expiry', () => {
  const lines = (restart: string) => [restart, 'After 5 minutes of inactivity, you will be signed out and must restart the exam.', 'Only submitted exams count toward your attempt limit.'];
  assert.equal(examStyle(), 'internal');
  assert.deepEqual(quizRuleLines(false, 'internal'), lines('If you exit before submitting, you must restart the exam.'));
  assert.deepEqual(quizRuleLines(false), quizRuleLines(false, 'internal'));
  assert.deepEqual(quizRuleLines(true, 'internal'), lines('If you exit the exam or the time limit expires, you must restart the exam.'));
  assert.deepEqual(quizRuleLines(true), quizRuleLines(true, 'internal'));
});

test('standard rules say that starting uses an attempt, and name the timer only when timed', () => {
  assert.deepEqual(quizRuleLines(false, 'standard'), ['Starting the exam uses one attempt.', 'You may leave and return to continue.']);
  assert.deepEqual(quizRuleLines(true, 'standard'), ['Starting the exam uses one attempt.',
    'You may leave and return to continue. The timer does not pause, and your answers are submitted automatically when time ends.']);
});

test('only open internal players run inactivity and intercept Back, including reopened internal attempts', () => {
  for (const style of [undefined, 'internal', 'standard'] as const) {
    assert.deepEqual(attemptPlayerPolicy(style), {
      inactivity: style !== 'standard', interceptBack: style !== 'standard',
    });
    assert.deepEqual(attemptPlayerPolicy(style, true), {inactivity: false, interceptBack: false});
    assert.deepEqual(attemptPlayerPolicy(style, false, false), {inactivity: false, interceptBack: false});
  }
});

test('all rule lines have English, Traditional Chinese and Spanish translations', () => {
  const catalogue = JSON.parse(readFileSync(new URL('../../shared/locales/messages.json', import.meta.url), 'utf8'));
  for (const style of ['internal', 'standard'] as const) for (const timed of [false, true]) {
    for (const line of quizRuleLines(timed, style)) for (const locale of ['en', 'zh-TW', 'es'])
      assert.ok(catalogue[line]?.[locale], `${locale}: ${line}`);
  }
});
