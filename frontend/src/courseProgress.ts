import type { Assessment, Course } from "./types";
import { examLearnerState } from "./examLearnerState.ts";

/** Only published requirements count. A SCORM percentage cannot substitute for a recorded completion. */
export function trainingStatus(course: Pick<Course, 'enrollment' | 'assessments'>) {
  const required = course.assessments?.filter(exam => exam.published && exam.release === 'required');
  if (!required?.length) return null;
  if (!course.enrollment?.completed_at) return 'study';
  return required.every(exam => exam.has_passed) ? 'qualified' : 'exam';
}

export function requiredExamLabel(exam: Assessment, now: number) {
  if (!exam.available_to_me) return 'Complete the course to unlock this required exam.';
  if (exam.has_passed) return 'Required exam passed';
  const {state} = examLearnerState(exam, now);
  if (state === 'active') return 'Required exam in progress';
  if (state === 'grading' || exam.last_result?.status === 'pending_review') return 'Awaiting grading';
  if (state === 'closed' || state === 'upcoming') return 'Required exam';
  if (exam.attempts_remaining === 0 && !exam.next_round_at) return 'No attempts remaining';
  return exam.last_result?.passed === false ? 'Retake required' : 'Required exam';
}

/** Badge and button of a personal course card. Both call a course started only while its measured progress is between 0 and 100. */
export function courseProgressLabels({ progress, progress_known }: Pick<Course, "progress" | "progress_known">) {
  const started = progress_known !== false && progress !== null && progress > 0 && progress < 100;
  return { status: started ? "In progress" : "Not started", action: started ? "Continue" : "Open" } as const;
}

/** A missing attendance mark is optional; only an explicit absence prevents completion. */
export function endedAbsent(course: Pick<Course, 'enrollment'>, now: number): boolean {
  const enrollment = course.enrollment;
  return (enrollment?.attendance ?? '') === 'absent' && !!enrollment?.session && Date.parse(enrollment.session.ends_at) <= now;
}

export const qualificationLabels = {
  study: 'Study required', exam: 'Exam required', review: 'Awaiting grading',
  retake: 'Retake required', qualified: 'Qualified',
} as const;
