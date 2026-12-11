import assert from 'node:assert/strict';
import test from 'node:test';
import { shouldReloadPage } from './pageReload.ts';

test('failed language imports never trigger automatic reloads, including startup and settings refresh', () => {
  for (const route of ['/', '/my-training', '/settings', '/attempt/123']) {
    for (const lastReload of [0, 1, 590_000]) {
      assert.equal(shouldReloadPage({ languageLoading: true, route, lastReload, now: 600_000 }), false);
    }
  }
});

test('missing page files reload once per five minutes and never during an attempt', () => {
  assert.equal(shouldReloadPage({ languageLoading: false, route: '/people', lastReload: 0, now: 600_000 }), true);
  assert.equal(shouldReloadPage({ languageLoading: false, route: '/people', lastReload: 300_001, now: 600_000 }), false);
  assert.equal(shouldReloadPage({ languageLoading: false, route: '/people', lastReload: 300_000, now: 600_000 }), true);
  assert.equal(shouldReloadPage({ languageLoading: false, route: '/attempt/123', lastReload: 0, now: 600_000 }), false);
  assert.equal(shouldReloadPage({ languageLoading: false, route: '/attempt/123', lastReload: 1, now: 600_000 }), false);
});
