import assert from 'node:assert/strict';
import { test } from 'node:test';
import { learnerCoursePage } from './courseRouting.ts';

test('every learner course route uses My Training', () => {
  for (const search of ['', '?course=1', '?course=1&action=learn', '?course=1&action=edit']) assert.equal(learnerCoursePage('none', search), true);
});
test('managers retain the catalog only outside learner links', () => {
  for (const access of ['own', 'all'] as const) {
    for (const search of ['?course=1', '?course=1&action=register', '?course=1&action=learn']) assert.equal(learnerCoursePage(access, search), true);
    for (const search of ['', '?action=create', '?course=1&action=edit', '?course=1&action=preview']) assert.equal(learnerCoursePage(access, search), false);
  }
});
