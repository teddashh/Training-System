import test from 'node:test';
import assert from 'node:assert/strict';
import {setAttemptRun, attemptRunHeaders, clearAttemptRun, leaveAttemptAddress, retainAttemptRun, installRunPageLifecycle} from './attemptRun.ts';
test('runs are per sitting; leaving an address forgets the capability', () => {
  setAttemptRun('1', 'a'.repeat(32));
  assert.equal(attemptRunHeaders('1')['X-Attempt-Run'], 'a'.repeat(32));
  assert.deepEqual(attemptRunHeaders('2'), {});
  leaveAttemptAddress('/attempt/1?guest=1');
  assert.ok(attemptRunHeaders('1')['X-Attempt-Run']);
  leaveAttemptAddress('/exams');
  assert.deepEqual(attemptRunHeaders('1'), {});
  setAttemptRun('1', ''); assert.deepEqual(attemptRunHeaders('1'), {});
  clearAttemptRun();
});
test('StrictMode simulated cleanup retains the run; real unmount releases it', async () => {
  setAttemptRun('1', 'a');
  retainAttemptRun('1')();
  const release = retainAttemptRun('1');
  await Promise.resolve();
  assert.equal(attemptRunHeaders('1')['X-Attempt-Run'], 'a');
  release(); await Promise.resolve();
  assert.deepEqual(attemptRunHeaders('1'), {});
});
test('pagehide and bfcache restoration both forget the run', () => {
  const target = new EventTarget();
  const release = installRunPageLifecycle(target as Window);
  setAttemptRun('1', 'a'); target.dispatchEvent(new Event('pagehide'));
  assert.deepEqual(attemptRunHeaders('1'), {});
  setAttemptRun('1', 'b');
  target.dispatchEvent(Object.assign(new Event('pageshow'), {persisted: false}));
  assert.equal(attemptRunHeaders('1')['X-Attempt-Run'], 'b');
  target.dispatchEvent(Object.assign(new Event('pageshow'), {persisted: true}));
  assert.deepEqual(attemptRunHeaders('1'), {});
  release();
});
