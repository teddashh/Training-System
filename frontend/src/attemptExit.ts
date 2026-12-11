import type { Attempt, LeftAttempt } from './types';
export const expiredMessage = 'Time is up. Nothing was submitted and no attempt was used. Start again from the beginning.';
export const leftMessage = 'It starts again from the beginning. No attempt was used.';
export const inactivityMessage = 'You were signed out after 5 minutes without activity. Nothing was submitted and no attempt was used.';
export function attemptExit(value: Attempt | LeftAttempt | {code?: string; message: string}): string | null {
  if ('left' in value && value.left) return value.code === 'run_expired' ? expiredMessage : leftMessage;
  if ('code' in value && ['run_ended', 'run_expired'].includes(value.code || '')) return value.message;
  return null;
}
