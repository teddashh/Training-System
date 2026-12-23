import { t } from './i18n';
import type { Question, QuestionPool } from './types';

export function paperSummary(questions: Question[], pools: QuestionPool[]) {
  const fixed = questions.filter(question => !question.pool);
  const count = fixed.length + pools.reduce((sum, pool) => sum + pool.count, 0);
  const points = (fixed.reduce((sum, question) => sum + Math.round(question.points * 100), 0)
    + pools.reduce((sum, pool) => sum + pool.count * Math.round(pool.points * 100), 0)) / 100;
  return count === 1 ? t('1 question per attempt · {points} points', {points})
    : t('{count} questions per attempt · {points} points', {count, points});
}
