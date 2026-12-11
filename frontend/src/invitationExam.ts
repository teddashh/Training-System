import type { Exam } from './types';

export function invitationExam(exams: Pick<Exam, 'id' | 'can_manage' | 'published'>[], requested?: string | null): string {
  const allowed = exams.filter(exam => exam.can_manage && exam.published);
  // An invalid deep link must never silently invite people to a different exam.
  return (requested ? allowed.find(exam => String(exam.id) === requested) : allowed[0])?.id.toString() || '';
}
