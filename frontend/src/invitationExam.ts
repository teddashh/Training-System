import type { Exam } from './types';

type InviteTarget = Pick<Exam, 'id' | 'can_manage' | 'published'> & Partial<Pick<Exam, 'course_links'>>;

export function canInvite(exam: InviteTarget) {
  return exam.can_manage && !exam.course_links?.some(link => link.release === 'required');
}

export function invitationExam(exams: InviteTarget[], requested?: string | null): string {
  const allowed = exams.filter(exam => canInvite(exam) && exam.published);
  // An invalid deep link must never silently invite people to a different exam.
  return (requested ? allowed.find(exam => String(exam.id) === requested) : allowed[0])?.id.toString() || '';
}
