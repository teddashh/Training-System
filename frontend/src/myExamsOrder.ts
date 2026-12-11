import type { Exam } from './types';
import { examLearnerState } from './examLearnerState.ts';

/** Use one caller-supplied time and preserve server order within equal priorities. */
export function orderMyExams(exams: readonly Exam[], now: number): Exam[] {
  const tiers = {'To do': 0, Closed: 1, Completed: 2};
  return exams.map(exam => ({exam, tier: tiers[examLearnerState(exam, now).group]}))
    .sort((a, b) => {
      if (a.tier !== b.tier) return a.tier - b.tier;
      if (a.tier !== 0) return 0;
      const dueA = a.exam.assignment_due_at, dueB = b.exam.assignment_due_at;
      if (!!dueA !== !!dueB) return dueA ? -1 : 1;
      return dueA && dueB ? Date.parse(dueA) - Date.parse(dueB) : 0;
    }).map(({exam}) => exam);
}
