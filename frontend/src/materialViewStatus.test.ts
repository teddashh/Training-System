import test from 'node:test';
import assert from 'node:assert/strict';
import {materialViewDecision} from './materialViewStatus.ts';

test('a confirmed view resets failures; two consecutive unanswered checks remove it', () => {
  const first = materialViewDecision('unanswered', 0);
  assert.deepEqual(first, {failures: 1, remove: false, message: ''});
  assert.deepEqual(materialViewDecision('unanswered', first.failures), {
    failures: 2, remove: true, message: 'The material could not be opened.',
  });
  const confirmed = materialViewDecision('confirmed', first.failures);
  assert.deepEqual(confirmed, {failures: 0, remove: false, message: ''});
  assert.deepEqual(materialViewDecision('unanswered', confirmed.failures), first);
});
test('a refused view is removed immediately with the server detail or the fallback', () => {
  for (const failures of [0, 1]) {
    assert.deepEqual(materialViewDecision('refused', failures, 'Access refused.'), {
      failures, remove: true, message: 'Access refused.',
    });
    assert.deepEqual(materialViewDecision('refused', failures), {
      failures, remove: true, message: 'This material is not available now.',
    });
  }
});
