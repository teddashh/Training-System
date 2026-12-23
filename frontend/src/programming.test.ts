import {test} from 'node:test';
import assert from 'node:assert/strict';
import {configureProgramming, languages, newProgram, programSource, publicProgram, changeTest} from './programming.ts';

test('session capabilities generate the language picker, default closed and never retain another session', () => {
  assert.deepEqual(languages, []);
  configureProgramming(['unknown', 'java', 'python', 'java', '__proto__', null]);
  assert.deepEqual(languages, ['java', 'python']);
  const task = newProgram();
  assert.equal(task.language, 'java');
  assert.equal(task.time_ms, 2000);
  assert.equal(task.memory_kib, 131072);
  assert.equal(task.tests.length, 1);
  configureProgramming(undefined);
  assert.deepEqual(languages, []);
  configureProgramming(['python','c','cpp','java','bash','r','scilab']);
  assert.equal(languages.length, 7);
  configureProgramming('python');
  assert.deepEqual(languages, []);
});

test('form switches remove stale private fields and only public fields reach the answer control', () => {
  const example = {kind:'custom' as const, harness:'hidden', stdin:'a', expected:'b', weight:3};
  assert.deepEqual(changeTest(example,'stdin'), {kind:'stdin', stdin:'a', expected:'b', weight:3});
  const spec = {...newProgram(), tests:[example], starter_code:'starter'};
  assert.deepEqual(publicProgram({solution:[spec]}), {language:spec.language, starter_code:'starter'});
  assert.equal(programSource('   '), false);
  assert.equal(programSource('test\u0000text'), false);
  assert.equal(programSource('test'), true);
  assert.equal(programSource('t'.repeat(20001)), false);
});
