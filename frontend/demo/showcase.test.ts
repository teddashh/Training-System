import assert from 'node:assert/strict';
import test from 'node:test';
import { cases } from './showcase/cases.ts';
import { allLocales } from '../src/localeResolution.ts';

test('the four simulations have complete localized evidence, unambiguous keys and feedback', () => {
  assert.deepEqual(cases.map(c => c.slug).sort(), ['ai', 'digital-tools', 'handover', 'payments']);
  for (const course of cases) {
    assert.deepEqual(course.steps.map(s => s.mode), ['inspect','decide','order','apply']);
    for (const step of course.steps) {
      assert.equal(new Set(step.key).size, step.key.length);
      assert.equal(step.key.length, step.mode === 'inspect' ? 2 : step.mode === 'order' ? step.options.length : 1);
      assert.ok(step.key.every(i => Number.isInteger(i) && i >= 0 && i < step.options.length));
      for (const lang of allLocales) {
        assert.equal(new Set(step.options.map(o => o[lang])).size, step.options.length);
        for (const copy of [course.title, course.summary, course.role, step.prompt, step.record, step.effect, step.coach, ...step.options])
          assert.ok(copy[lang]?.trim(), course.slug + '/' + lang + '/' + step.mode);
      }
    }
  }
});

import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { correct, resume, save, type Scorm } from './showcase/player.ts';

test('all cases commit through the product SCORM 2004 API with real scoring and valid interaction fields', () => {
  const source = readFileSync(new URL('../../backend/training/scorm_runtime.js', import.meta.url), 'utf8');
  for (const c of cases) for (const lang of allLocales) for (const hits of [0, 2, 3, 4]) {
    const window = {} as {API_1484_11:Scorm};
    let committed:Record<string,string> = {};
    runInNewContext(source, {window, CONFIG:{cmi:{}, version:'2004'}, addEventListener(){}, setInterval(){},
      parent:{postMessage(msg:{cmi:Record<string,string>}){committed = msg.cmi;}}});
    const api = window.API_1484_11;
    assert.equal(api.Initialize(''), 'true');
    const state = resume(c, '');
    c.steps.forEach((step, i) => {
      const picks = i < hits ? step.key : step.key.map(n => (n + 1) % step.options.length);
      assert.equal(correct(step, picks), i < hits);
      state.answers.push({picks, seconds:2.33});
      save(api, c, lang, state, 10);
      assert.deepEqual(resume(c, committed['cmi.suspend_data']), state);
      assert.equal(committed['cmi.completion_status'], i < 3 ? 'incomplete' : 'completed');
      assert.equal(committed['cmi.interactions.' + i + '.result'], i < hits ? 'correct' : 'incorrect');
    });
    assert.equal(committed['cmi.score.raw'], String(hits * 25));
    assert.equal(committed['cmi.success_status'], hits >= 3 ? 'passed' : 'failed');
    assert.equal(committed['cmi.interactions.2.type'], 'sequencing');
    assert.equal(resume(c, '{').answers.length, 0);
    state.answers[0].picks = [1,1];
    assert.equal(resume(c, JSON.stringify(state)).answers.length, 0);
  }
});
