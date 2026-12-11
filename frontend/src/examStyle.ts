import type { ExamStyle } from './types.ts';

/** Missing styles belong to exams created before the style field existed. */
export function examStyle(style?: ExamStyle): ExamStyle {
  return style ?? 'internal';
}

export function attemptPlayerPolicy(style?: ExamStyle, preview = false, open = true) {
  const internal = examStyle(style) === 'internal';
  return { inactivity: internal && !preview && open, interceptBack: internal && !preview && open };
}

export function quizRuleLines(timed: boolean, style?: ExamStyle): string[] {
  if (examStyle(style) === 'standard') return ['Starting the exam uses one attempt.', timed
    ? 'You may leave and return to continue. The timer does not pause, and your answers are submitted automatically when time ends.'
    : 'You may leave and return to continue.'];
  return [
    timed ? 'If you exit the exam or the time limit expires, you must restart the exam.'
      : 'If you exit before submitting, you must restart the exam.',
    'After 5 minutes of inactivity, you will be signed out and must restart the exam.',
    'Only submitted exams count toward your attempt limit.',
  ];
}
