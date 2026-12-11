import test from 'node:test';
import assert from 'node:assert/strict';
import {attemptExit, leftMessage} from './attemptExit.ts';
test('a left payload selects the restart card without needing answers or timing', () => {
  assert.equal(attemptExit({id:'1', exam_id:1, title:'Quiz', status:'in_progress', left:true}), leftMessage);
});
for (const code of ['run_ended', 'run_expired']) test(`${code} selects the restart card with the server sentence`, () => {
  assert.equal(attemptExit({code, message:'Server sentence'}), 'Server sentence');
});
test('a reopened answer conflict keeps the existing reload flow', () => {
  assert.equal(attemptExit({code:'answer_conflict', message:'Reload saved answers'}), null);
});

test('quiz rules keep the exact contract text and API-only errors keep all translations', async () => {
  const {readFileSync} = await import('node:fs');
  const messages = JSON.parse(readFileSync(new URL('../../shared/locales/messages.json', import.meta.url), 'utf8'));
  const rules = [
    ['If you exit before submitting, you must restart the exam.', '若未提交就離開，須重新開始考試。'],
    ['If you exit the exam or the time limit expires, you must restart the exam.', '若離開考試或作答時間截止，須重新開始考試。'],
    ['After 5 minutes of inactivity, you will be signed out and must restart the exam.', '閒置 5 分鐘後將自動登出，並須重新開始考試。'],
    ['Only submitted exams count toward your attempt limit.', '只有已提交的考試會計入作答次數。'],
  ];
  for (const [key, zh] of rules) { assert.equal(messages[key]?.en, key); assert.equal(messages[key]?.['zh-TW'], zh); assert.ok(messages[key]?.es); }
  // The backend translates these detail sentences, even without a frontend t() call. The keys keep the earlier
  // wording; the catalogue's English value is what people read.
  for (const key of ['This quiz was left or started again. Start it again to continue.', 'Time is up. Nothing was submitted and no attempt was used. Start again from the beginning.']) {
    assert.ok(messages[key]?.en);
    assert.ok(messages[key]?.['zh-TW']); assert.ok(messages[key]?.es);
  }
});

test('reading an expired run opens the timeout message without restoring answers', () => {
  assert.equal(attemptExit({id:'1', exam_id:1, title:'Quiz', status:'in_progress', left:true, code:'run_expired'}),
    'Time is up. Nothing was submitted and no attempt was used. Start again from the beginning.');
});
