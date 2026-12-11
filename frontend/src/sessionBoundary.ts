import type { Course } from './types';
import { arrival } from './serverClock.ts';

/** Advance the server answer with monotonic elapsed time, independent of the device clock. */
export function courseNow(course: Pick<Course, 'server_time'>, monotonic = performance.now()): number {
  const server = Date.parse(course.server_time);
  return Number.isFinite(server) ? server + monotonic - arrival(course.server_time, monotonic) : Date.now();
}

export function nextSessionDelay(courses: Course[], now?: number): number | null {
  const delays = courses.flatMap(course => {
    const session = course.enrollment?.session;
    if (!session || session.cancelled) return [];
    const current = now ?? courseNow(course);
    return [Date.parse(session.starts_at), Date.parse(session.ends_at)].map(time => time - current).filter(delay => delay > 0);
  });
  return delays.length ? Math.min(Math.min(...delays) + 1, 2147483647) : null;
}
