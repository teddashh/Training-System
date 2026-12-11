import type { Guest, GuestChallenge, GuestEmailEntry } from './types.ts';

export type GuestEntry = Guest | GuestChallenge | GuestEmailEntry;

/** Both exchange and reload can require a verification step before returning an exam. */
export function isVerifiedGuest(value: GuestEntry): value is Guest {
  return !('email_required' in value && value.email_required)
    && !('verification_required' in value && value.verification_required);
}
