import test from "node:test";
import assert from "node:assert/strict";
import { awakeClock, attemptDeadline, isCountdownVisible, remainingSeconds } from "./attemptTiming.ts";

test("countdown is visible only with a deadline at most 24 hours away, including zero", () => {
  const deadline = "2026-11-21T17:00:00Z";
  assert.equal(isCountdownVisible(null, 0), false);
  assert.equal(isCountdownVisible(deadline, 0), true);
  assert.equal(isCountdownVisible(deadline, 86399), true);
  assert.equal(isCountdownVisible(deadline, 86400), true);
  assert.equal(isCountdownVisible(deadline, 86401), false);
});

test("no deadline never expires; a later heartbeat can start the countdown", () => {
  const serverTime = "2026-11-17T12:00:00Z";
  let deadline = attemptDeadline(null, serverTime, 1000);
  assert.equal(deadline, Infinity);
  assert.equal(remainingSeconds(deadline, 86400000), 0);
  assert.equal(86400000 >= deadline, false);
  deadline = attemptDeadline("2026-11-17T12:02:00Z", serverTime, 86400000);
  assert.equal(remainingSeconds(deadline, 86401001), 119);
  assert.equal(remainingSeconds(deadline, 86520000), 0);
  assert.equal(remainingSeconds(deadline, 86521000), 0);
});

test("heartbeats move an existing deadline later and earlier", () => {
  let deadline = attemptDeadline("2026-11-17T12:02:00Z", "2026-11-17T12:00:00Z", 1000);
  assert.equal(remainingSeconds(deadline, 11000), 110);
  deadline = attemptDeadline("2026-11-17T12:05:00Z", "2026-11-17T12:00:10Z", 11000);
  assert.equal(remainingSeconds(deadline, 11000), 290);
  deadline = attemptDeadline("2026-11-17T12:01:00Z", "2026-11-17T12:00:20Z", 21000);
  assert.equal(remainingSeconds(deadline, 21000), 40);
});

test("removing a deadline clears expiry and a later heartbeat can time the attempt again", () => {
  let deadline = attemptDeadline("2026-11-17T12:00:29Z", "2026-11-17T12:00:30Z", 31000);
  assert.equal(remainingSeconds(deadline, 31000), 0);
  assert.equal(31000 >= deadline, true);
  deadline = attemptDeadline(null, "2026-11-17T12:00:31Z", 32000);
  assert.equal(deadline, Infinity);
  assert.equal(remainingSeconds(deadline, 33000), 0);
  assert.equal(33000 >= deadline, false);
  deadline = attemptDeadline("2026-11-17T12:00:40Z", "2026-11-17T12:00:32Z", 33000);
  assert.equal(remainingSeconds(deadline, 33000), 8);
  assert.equal(33000 >= deadline, false);
});

test('the awake clock ignores the wall clock and adds the time a device slept', () => {
  let monotonic = 0;
  const clock = awakeClock(() => monotonic);
  clock.anchor('2026-11-20T10:00:00Z', 0);
  monotonic = 1000; assert.equal(clock.now(), 1000);
  // Ten minutes asleep: the monotonic clock stood still, the server's did not.
  clock.anchor('2026-11-20T10:10:01Z', 1000); assert.equal(clock.now(), 601000);
  // A slower answer never moves it back.
  monotonic = 2000; clock.anchor('2026-11-20T10:10:01.500Z', 2000); assert.equal(clock.now(), 602000);
  clock.anchor('not a time', 2000); assert.equal(clock.now(), 602000);
});
