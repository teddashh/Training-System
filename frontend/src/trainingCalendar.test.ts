import assert from 'node:assert/strict';
import { test } from 'node:test';
import { calendarEvents, calendarPeriod, moveDate } from './trainingCalendar.ts';
import type { Course, CourseSession, Enrollment } from './types';

const session = (id: number, start: string, end: string, state: CourseSession['state'] = 'open') => ({
  id, starts_at: start, ends_at: end, state, remaining: 2, cancelled: state === 'cancelled',
}) as CourseSession;
const course = (sessions: CourseSession[]) => ({
  id: 1, published: true, delivery_mode: 'scheduled', sessions, enrollment: null,
}) as Course;
const enrollment = (session: CourseSession, status: Enrollment['status'] = 'approved'): Enrollment => ({
  id: 1, revision: 1, session, status, request_note: '', review_note: '', requested_at: null, reviewed_at: null,
  progress: 0, completed_at: null, effective_attendance: '', attended_at: null, attendance_marked_at: null,
});
const early = session(2, '2028-02-01T08:00', '2028-02-01T12:00');
const late = session(1, '2028-02-20T12:00', '2028-02-20T15:00');
const cancelled = session(3, '2028-02-25T12:00', '2028-02-25T15:00', 'cancelled');
const ids = (events: ReturnType<typeof calendarEvents>) => events.map(e => e.session.id);

test('personal schedule retains only own pending/approved sessions, including cancellations', () => {
  const row = course([late, early, cancelled]);
  row.can_manage = true;
  for (const status of ['approved', 'pending', 'cancelled', 'rejected', 'removed'] as const) {
    row.enrollment = enrollment(cancelled, status);
    assert.deepEqual(ids(calendarEvents([row], 'mine')), ['approved', 'pending'].includes(status) ? [3] : []);
  }
  row.enrollment = enrollment(early);
  assert.deepEqual(ids(calendarEvents([{ ...row, published: false }], 'mine')), []);
  assert.deepEqual(ids(calendarEvents([{ ...row, delivery_mode: 'self_paced' }], 'mine')), []);
});

test('catalogue exposes bookable and own sessions only; organizers see only courses they manage', () => {
  const full = { ...late, state: 'full' as const, remaining: 0 };
  const closed = { ...early, id: 4, state: 'closed' as const };
  const upcoming = { ...early, id: 5, state: 'upcoming' as const };
  const row = course([full, cancelled, closed, early, upcoming, { ...upcoming, id: 6, remaining: 0 }]);
  const draft = { ...course([late, cancelled]), can_manage: true, published: false };
  assert.deepEqual(ids(calendarEvents([row, draft], 'catalogue')), [2, 5]);
  assert.deepEqual(ids(calendarEvents([row, draft], 'manage')), [1, 3]);
  row.enrollment = enrollment(full);
  assert.deepEqual(ids(calendarEvents([row], 'catalogue')), [2, 5, 1]);
  assert.deepEqual(ids(calendarEvents([{ ...row, sessions: [session(8, 'bad', 'bad'), session(9, late.ends_at, late.starts_at)] }], 'catalogue')), []);
});

test('month counts a spanning session on every occupied date but shows it once, excluding midnight ends', () => {
  const events = calendarEvents([course([late, early, session(4, '2028-01-30T16:00', '2028-02-03T00:00')])], 'catalogue');
  const { days, events: shown } = calendarPeriod(events, new Date(2028, 1, 23), 'month');
  assert.equal(days.length, 29);
  assert.deepEqual(days.slice(0, 3).map(d => d.count), [2, 1, 0]);
  assert.deepEqual(ids(shown), [4, 2, 1]);
  assert.deepEqual(ids(calendarPeriod(events, new Date(2028, 1, 3), 'day').events), []);
  assert.deepEqual(ids(calendarPeriod(events, new Date(2028, 1, 1), 'week').events), [4, 2]);
  assert.equal(calendarPeriod(events, new Date(2028, 1, 1), 'week', 1).days[0].date.getDay(), 1);
});

test('calendar steps clamp month ends and respect local midnight across daylight saving changes', () => {
  const original = process.env.TZ;
  try {
    process.env.TZ = 'America/New_York';
    assert.equal(moveDate(new Date(2028, 0, 31), 'month', 1).getDate(), 29);
    assert.equal(moveDate(new Date(2028, 0, 7), 'week', -1).getFullYear(), 2027);
    for (const [month, day, hours] of [[2, 10, 23], [10, 3, 25]]) {
      const start = new Date(2024, month, day);
      const end = moveDate(start, 'day', 1);
      assert.equal(end.getHours(), 0);
      assert.equal((+end - +start) / 3600000, hours);
      const inside = session(7, new Date(+end - 1).toISOString(), end.toISOString());
      const outside = session(8, end.toISOString(), new Date(+end + 1).toISOString());
      assert.deepEqual(ids(calendarPeriod(calendarEvents([course([outside, inside])], 'catalogue'), start, 'day').events), [7]);
    }
  } finally {
    if (original === undefined) delete process.env.TZ;
    else process.env.TZ = original;
  }
});

test('the selected time zone groups midnight and overnight sessions on their displayed dates', async () => {
  const {setDisplayTimeZone,calendarDay} = await import('./datetime.ts');
  const events = calendarEvents([course([
    session(91,'2027-05-03T15:15:00Z','2027-05-03T16:00:00Z'),
    session(92,'2027-05-03T15:15:00Z','2027-05-03T16:15:00Z'),
  ])],'catalogue');
  try {
    setDisplayTimeZone('Asia/Taipei');
    assert.equal(calendarPeriod(events,new Date(2027,4,3),'day',0,calendarDay).events.length,2);
    assert.deepEqual(calendarPeriod(events,new Date(2027,4,4),'day',0,calendarDay).events.map(e=>e.session.id),[92]);
  } finally { setDisplayTimeZone(); }
});
