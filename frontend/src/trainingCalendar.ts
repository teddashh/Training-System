import type { Course, CourseSession } from './types';

export type ScheduleScope = 'mine' | 'catalogue' | 'manage';
export type CalendarView = 'day' | 'week' | 'month';
type CalendarEvent = { course: Course; session: CourseSession; start: number; end: number; own: boolean };

/** Narrow the server's visible sessions to the active surface, even for users with two roles. */
export function calendarEvents(courses: Course[], scope: ScheduleScope): CalendarEvent[] {
  const events: CalendarEvent[] = [];
  for (const course of courses) {
    if (course.delivery_mode !== 'scheduled' || !(scope === 'manage' ? course.can_manage : course.published)) continue;
    const row = course.enrollment;
    const reserved = row && (row.status === 'approved' || row.status === 'pending') ? row.session?.id : undefined;
    for (const session of course.sessions) {
      const own = reserved === session.id;
      if (scope === 'mine' && !own) continue;
      if (scope === 'catalogue' && !own && (session.cancelled || !['open', 'upcoming'].includes(session.state) || session.remaining <= 0)) continue;
      const start = Date.parse(session.starts_at), end = Date.parse(session.ends_at);
      if (end > start) events.push({ course, session, own, start, end });
    }
  }
  return events.sort((a, b) => a.start - b.start || a.session.id - b.session.id);
}

/** Local dates can span 23 or 25 hours. Always compute the next local date directly. */
export function moveDate(date: Date, view: CalendarView, step: number) {
  const year = date.getFullYear(), month = date.getMonth(), day = date.getDate();
  if (view === 'month') {
    const last = new Date(year, month + step + 1, 0).getDate();
    return new Date(year, month + step, Math.min(day, last));
  }
  return new Date(year, month, day + step * (view === 'week' ? 7 : 1));
}

export function calendarPeriod<T extends Pick<CalendarEvent, 'start' | 'end'>>(events: T[], date: Date, view: CalendarView, weekStart = 0, dayOf?: (instant:number)=>Date) {
  const offset = view === 'month' ? date.getDate() - 1 : view === 'week' ? (date.getDay() - weekStart + 7) % 7 : 0;
  const first = moveDate(date, 'day', -offset);
  const until = moveDate(first, view, 1);
  const days: {date:Date; start:number; end:number; count:number}[] = [];
  for (let day = first; day < until;) {
    const next = moveDate(day, 'day', 1);
    days.push({ date: day, start: +day, end: +next, count: 0 });
    day = next;
  }
  // Half-open ranges keep a session ending at midnight off the following day.
  const matches = events.filter(event => {
    const start = dayOf ? +dayOf(event.start) : event.start;
    const end = dayOf ? +moveDate(dayOf(event.end - 1), 'day', 1) : event.end;
    if (start >= +until || end <= +first) return false;
    for (const day of days) if (start < day.end && end > day.start) day.count++;
    return true;
  });
  return { days, events: matches };
}
