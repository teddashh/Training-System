export const MATERIAL_VIEW_CHECK_INTERVAL_MS = 15_000;
export const MATERIAL_VIEW_CHECK_TIMEOUT_MS = 10_000;
export type ViewCheckAnswer = 'confirmed' | 'refused' | 'unanswered';

export function materialViewDecision(answer: ViewCheckAnswer, failures: number, detail?: string) {
  if (answer === 'confirmed') return {failures: 0, remove: false, message: ''};
  if (answer === 'refused') return {failures, remove: true, message: detail || 'This material is not available now.'};
  const next = failures + 1;
  return {failures: next, remove: next >= 2, message: next >= 2 ? 'The material could not be opened.' : ''};
}
