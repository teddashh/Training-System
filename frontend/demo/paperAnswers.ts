import type { DemoAttempt } from './data.ts';

export function availableQuestions(attempt: DemoAttempt) {
  return attempt.allow_skip || attempt.status !== 'in_progress'
    ? attempt.questions : attempt.questions.slice(0, attempt.unlocked ?? 1);
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function recordAnswers(attempt: DemoAttempt, answers: unknown, submitting: boolean) {
  if (!object(answers)) return 'Invalid answer format.';
  const available = availableQuestions(attempt);
  const byId = new Map(available.map(q => [String(q.id), q]));
  for (const [key, answer] of Object.entries(answers)) {
    const q = byId.get(key);
    if (!q) return 'The answers contain questions outside this attempt.';
    if (q.type === 'integer' || q.type === 'numeric') {
      if (typeof answer !== 'string' || answer.length > 128) return 'Numeric answers must be text of at most 128 characters.';
    } else if (q.type === 'short' || q.type === 'essay') {
      if (typeof answer !== 'string' || answer.length > 20000) return 'The text answer exceeds the length limit.';
    } else {
      const values = Array.isArray(answer) ? answer : [answer];
      if (q.type === 'single' && values.length > 1) return 'Select only one answer for a single-choice question.';
      if (values.some(i => !Number.isInteger(i) || i < 0 || i >= q.options.length)) return 'This option does not exist.';
      if (q.type === 'ordering' && (!Array.isArray(answer) || values.length && (values.length !== q.options.length || new Set(values).size !== values.length)))
        return 'An ordering answer must contain every item exactly once.';
    }
  }
  if (!attempt.allow_skip) {
    const complete = available.every(q => {
      const value = answers[String(q.id)];
      return typeof value === 'string' ? value.trim().length > 0 : Array.isArray(value) ? value.length > 0 : Number.isInteger(value);
    });
    if (submitting && (!complete || available.length < attempt.questions.length))
      return 'Answer every question before submitting this exam.';
    if (complete) attempt.unlocked = Math.min(available.length + 1, attempt.questions.length);
  }
  attempt.answers = structuredClone(answers) as DemoAttempt['answers'];
  attempt.answer_revision++;
}

export function markPreview(attempt: DemoAttempt, grades: unknown) {
  if (!object(grades)) return 'Invalid grading format.';
  const essay = new Map(attempt.questions.filter(q => q.type === 'essay').map(q => [String(q.id),q]));
  const valid: DemoAttempt['manual_grades'] = {};
  for (const [key, mark] of Object.entries(grades)) {
    const q = essay.get(key);
    if (!q || !object(mark) || typeof mark.points !== 'number' || !Number.isFinite(mark.points)
      || mark.points < 0 || mark.points > q.points || String(mark.feedback ?? '').length > 5000)
      return 'The written-response score exceeds its points or the question does not exist.';
    valid[key] = {points: mark.points, feedback:String(mark.feedback ?? '')};
  }
  Object.assign(attempt.manual_grades, valid);
  attempt.grading_revision++;
}
