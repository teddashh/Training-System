import assert from 'node:assert/strict';
import { test } from 'node:test';
import { courseNow, nextSessionDelay } from './sessionBoundary.ts';
import type { Course } from './types';

const course = (start: number, end: number) => ({enrollment: {session: {starts_at: new Date(start).toISOString(), ends_at: new Date(end).toISOString()}}}) as Course;
test('nearest own session boundary schedules start, then end, and ignores past boundaries', () => {
  assert.equal(nextSessionDelay([course(1000, 2000), course(1500, 3000)], 500), 501);
  assert.equal(nextSessionDelay([course(1000, 2000)], 1000), 1001);
  assert.equal(nextSessionDelay([course(1000, 2000)], 2000), null);
  assert.equal(nextSessionDelay([course(1000, 2000), course(1500, 3000)], 1000), 501);
  assert.equal(nextSessionDelay([course(1000, 2000), course(1500, 3000)], 1500), 501);
});
test('long waits are capped and invalid dates are ignored', () => {
  assert.equal(nextSessionDelay([course(3000000000, 4000000000)], 0), 2147483647);
  assert.equal(nextSessionDelay([{enrollment: {session: {starts_at: 'invalid', ends_at: 'invalid'}}} as Course], 0), null);
});

test('session boundaries follow server time even when the device clock differs', async () => {
  const { noteArrival } = await import('./serverClock.ts');
  const row = {...course(1000, 2000), server_time: new Date(500).toISOString()};
  noteArrival(row, 100);
  assert.equal(courseNow(row, 350), 750);
  assert.equal(nextSessionDelay([row], courseNow(row, 350)), 251);
  assert.equal(nextSessionDelay([row], courseNow(row, 600)), 1001);
  assert.equal(nextSessionDelay([row], courseNow(row, 1600)), null);
});
test('cancelled sessions never schedule a refresh', () => {
  const row = course(1000, 2000);
  row.enrollment!.session!.cancelled = true;
  assert.equal(nextSessionDelay([row], 500), null);
});
