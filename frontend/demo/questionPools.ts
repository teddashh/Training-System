import type { Exam, Question, QuestionPool } from '../src/types.ts';

import { validPoints } from './grading.ts';

function shuffle(indices: number[]) {
  for (let i = indices.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [indices[i], indices[j]] = [indices[j], indices[i]];
  }
}

// Validate before saving or consuming an attempt. Never write selection weights
// back to the authoring bank, which might change during an active sitting.
export function planPaper(exam: Exam) {
  const bank = exam.questions || [];
  const rules = exam.question_pools === undefined ? [] : exam.question_pools;
  const limit = exam.questions_per_attempt;
  if (!Array.isArray(bank) || !Array.isArray(rules) || rules.length > 200)
    return 'Invalid question pool settings.';
  if (rules.length && limit != null) return 'Clear Questions per attempt before using named pools.';
  if (limit != null && (!Number.isInteger(limit) || limit < 1 || limit > bank.length))
    return 'Questions per attempt must be between 1 and the question pool size.';
  const names = new Set<string>();
  const groups = new Map<string, QuestionPool & {indices:number[]}>();
  for (const rule of rules) {
    if (!rule || typeof rule.name !== 'string' || Object.keys(rule).length !== 3)
      return 'Invalid question pool settings.';
    const {name, count, points} = rule;
    if (!name || name.trim() !== name || [...name].length > 60 || /[\p{C}\p{Zl}\p{Zp}]/u.test(name) || names.has(name.toLowerCase()))
      return 'Give each pool a different name, up to 60 characters.';
    if (!Number.isInteger(count) || count < 1 || count > 200 || !validPoints(points, 1000))
      return 'Use a positive whole draw count and 0.01 to 1000 points per question, with at most two decimal places.';
    names.add(name.toLowerCase());
    groups.set(name, {...rule, indices:[]});
  }
  const fixed: number[] = [];
  for (const [index, question] of bank.entries()) {
    if (!question || typeof question !== 'object' || !Array.isArray(question.options)) return 'Invalid question pool settings.';
    if (!validPoints(question.points, 2147483647) || (question.partial_grading && question.type !== 'multiple'))
      return 'Invalid question.';
    if (question.pool === undefined || question.pool === '') fixed.push(index);
    else {
      const group = groups.get(question.pool);
      if (!group) return 'Assign every question to an existing pool or mark it fixed.';
      group.indices.push(index);
    }
  }
  let count = limit ?? fixed.length;
  for (const group of groups.values()) {
    if (group.count > group.indices.length) return 'A pool cannot draw more questions than it contains.';
    count += group.count;
  }
  function draw(): Question[] {
    const selected = fixed.slice();
    if (limit != null && limit < selected.length) {
      shuffle(selected);
      selected.length = limit;
    }
    for (const group of groups.values()) {
      shuffle(group.indices);
      selected.push(...group.indices.slice(0, group.count));
    }
    if (exam.shuffle_questions) shuffle(selected);
    else selected.sort((a,b) => a-b);
    const questions = structuredClone(selected.map(i => bank[i]));
    for (const q of questions) {
      if (q.pool) q.points = groups.get(q.pool)!.points;
      delete q.pool;
      if (q.type !== 'ordering' && !(exam.shuffle_options && ['single', 'multiple'].includes(q.type))) continue;
      const order = q.options.map((_, i) => i);
      shuffle(order);
      q.options = order.map(i => q.options[i]);
      q.solution = q.solution?.map(i => order.indexOf(Number(i)));
    }
    return questions;
  }
  return {count, draw};
}
