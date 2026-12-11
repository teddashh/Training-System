import assert from 'node:assert/strict';
import test from 'node:test';
import { isVerifiedGuest } from './guestEntry.ts';
import type { Guest } from './types.ts';

test('email entry and personal verification never expose the exam before verification', () => {
  assert.equal(isVerifiedGuest({ email_required: true, title: 'General exam' }), false);
  assert.equal(isVerifiedGuest({ verification_required: true, title: 'Personal exam', email_hint: 'p***@example.com' }), false);
});

test('verified general, personal and older guest answers all expose the normal exam', () => {
  // Only fields used by the discriminant are relevant to this transport guard.
  for (const extra of [{ general: true }, { general: false }, {}]) {
    assert.equal(isVerifiedGuest({ title: 'Exam', ...extra } as Guest), true);
    assert.equal(isVerifiedGuest({ title: 'Exam', verification_required: false, ...extra } as Guest), true);
  }
});
