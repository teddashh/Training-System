import type { Question } from '../src/types.ts';
import type { DemoAttempt } from './data.ts';

export function questionPoints(q: Question, answer: unknown): number | null {
  if (q.type === 'essay')
    return null;
  const solutions = q.solution || [];
  let correct = false;
  if (q.type === 'single' || q.type === 'multiple') {
    const values = Array.isArray(answer) ? answer : answer === undefined ? [] : [answer];
    correct = JSON.stringify([...new Set(values.map(String))].sort()) === JSON.stringify(solutions.map(String).sort());
  }
  else if (q.type === 'ordering')
    correct = JSON.stringify(answer) === JSON.stringify(solutions);
  else if (q.type === 'short') {
    correct = solutions.some((solution, i) => {
      const mode = q.answer_matching?.[i] || 'normalized';
      const normalize = (value: unknown) => mode === 'exact' ? String(value ?? '') : mode === 'lower' ? String(value ?? '').toLowerCase() : String(value ?? '').trim().toLowerCase();
      return normalize(answer) === normalize(solution);
    });
  }
  else {
    const value = String(answer ?? '').trim();
    const numeric = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value);
    correct = numeric && Number.isFinite(Number(value)) && (q.type !== 'integer' || /^[+-]?\d+$/.test(value)) && solutions.some((solution, i) => Math.abs(Number(value) - Number(solution)) <= Number(q.answer_tolerances?.[i] || 0) + Number.EPSILON);
  }
  return correct ? q.points : 0;
}
export function scoreAttempt(attempt: DemoAttempt) {
  let earned = 0, total = 0, pending = false;
  for (const q of attempt.questions) {
    const points = attempt.manual_grades[String(q.id)]?.points ?? questionPoints(q, attempt.answers[String(q.id)]);
    total += q.points;
    if (points === null)
      pending = true;
    else
      earned += points;
  }
  attempt.score = total ? Math.round(earned / total * 100) : 0;
  attempt.status = pending ? 'pending_review' : 'graded';
  attempt.passed = pending ? null : attempt.score >= attempt.pass_score;
}
