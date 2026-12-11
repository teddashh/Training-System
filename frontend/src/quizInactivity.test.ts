import test from 'node:test';
import assert from 'node:assert/strict';
import {quizInactivity} from './quizInactivity.ts';
test('countdown at four minutes; any input resets it; expiry fires once at five', context => {
  context.mock.timers.enable({apis:['Date', 'setInterval']});
  let seconds: number | null = null, calls = 0;
  const timer = quizInactivity(value => {seconds = value;}, () => {calls++;}, () => Date.now());
  context.mock.timers.tick(239000); assert.equal(seconds, null);
  context.mock.timers.tick(1000); assert.equal(seconds, 60);
  context.mock.timers.tick(1000); assert.equal(seconds, 59);
  timer.input(); assert.equal(seconds, null);
  context.mock.timers.tick(240000); assert.equal(seconds, 60);
  context.mock.timers.tick(59000); assert.equal(calls, 0); assert.equal(seconds, 1);
  context.mock.timers.tick(1000); assert.equal(calls, 1);
  timer.input(); context.mock.timers.tick(300000); assert.equal(calls, 1);
  timer.stop();
});
test('stopping on leaving, results or preview never signs out', context => {
  context.mock.timers.enable({apis:['Date', 'setInterval']});
  let calls = 0;
  const timer = quizInactivity(() => {}, () => {calls++;}, () => Date.now());
  timer.stop(); context.mock.timers.tick(600000); assert.equal(calls, 0);
});
test('changing the computer clock never signs out; only the monotonic clock counts', context => {
  context.mock.timers.enable({apis:['Date', 'setInterval']});
  let monotonic = 0, calls = 0;
  const timer = quizInactivity(() => {}, () => {calls++;}, () => monotonic);
  // Jump well past the idle limit without making mocked intervals replay decades.
  context.mock.timers.setTime(Date.now() + 3600000);
  context.mock.timers.tick(1000); monotonic += 1000; assert.equal(calls, 0);
  monotonic += 299000; context.mock.timers.tick(1000); assert.equal(calls, 1);
  timer.stop();
});
