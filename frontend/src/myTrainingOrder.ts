import type { Course } from './types';
import { endedAbsent, trainingStatus } from './courseProgress.ts';

/** Preserve the personal list's completion precedence, including explicit absence. */
export function myTrainingTier(course: Course, now: number): 0 | 1 | 2 {
  const status = trainingStatus(course);
  const completed = status ? status === 'qualified' : course.enrollment?.completed_at || course.progress === 100;
  if (!endedAbsent(course, now) && completed) return 2;
  return course.enrollment?.session && Date.parse(course.enrollment.session.ends_at) > now ? 0 : 1;
}

/** Time is supplied by the caller so ordering has no clock or input mutations. */
export function orderMyTraining(courses: readonly Course[], nowForCourse: (course: Course) => number): Course[] {
  return courses.map(course => ({course, tier: myTrainingTier(course, nowForCourse(course))}))
    .sort((a, b) => {
      if (a.tier !== b.tier) return a.tier - b.tier;
      if (a.tier === 1) return 0; // Keep the server's order.
      if (a.tier === 0) {
        const start = Date.parse(a.course.enrollment!.session!.starts_at) - Date.parse(b.course.enrollment!.session!.starts_at);
        if (start) return start;
      } else {
        const completedA = a.course.enrollment?.completed_at;
        const completedB = b.course.enrollment?.completed_at;
        if (!!completedA !== !!completedB) return completedA ? -1 : 1;
        if (completedA && completedB) {
          const completed = Date.parse(completedB) - Date.parse(completedA);
          if (completed) return completed;
        }
      }
      return a.course.title.localeCompare(b.course.title);
    }).map(({course}) => course);
}
