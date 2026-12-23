import assert from 'node:assert/strict';
import test from 'node:test';
import { cases } from './showcase/cases.ts';
import { allLocales } from '../src/localeResolution.ts';

test('the four simulations have complete localized evidence, unambiguous keys and feedback', () => {
  assert.deepEqual(cases.map(c => c.slug).sort(), ['ai', 'digital-tools', 'handover', 'payments']);
  for (const course of cases) {
    assert.deepEqual(course.steps.map(s => s.mode), ['inspect','decide','order','apply']);
    for (const step of [...course.steps, course.recovery]) {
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
import { correct, itinerary, resume, save, type Scorm } from './showcase/player.ts';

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
    let graded = 0;
    for (let i = 0; i < itinerary(c, state.answers).length; i++) {
      const step = itinerary(c, state.answers)[i];
      const matched = step.mode === 'recover' || graded++ < hits;
      const picks = matched ? step.key : step.key.map(n => (n + 1) % step.options.length);
      assert.equal(correct(step, picks), matched);
      state.answers.push({picks, seconds:2.33});
      save(api, c, lang, state, 10);
      if (graded === 4) assert.equal(committed['cmi.suspend_data'], '');
      else assert.deepEqual(resume(c, committed['cmi.suspend_data']), state);
      assert.equal(committed['cmi.completion_status'], graded < 4 ? 'incomplete' : 'completed');
      assert.equal(committed['cmi.interactions.' + i + '.result'], matched ? 'correct' : 'incorrect');
    }
    assert.equal(committed['cmi.score.raw'], String(hits * 25));
    assert.equal(committed['cmi.success_status'], hits >= 3 ? 'passed' : 'failed');
    assert.equal(committed['cmi.interactions.' + (hits < 2 ? 3 : 2) + '.type'], 'sequencing');
    assert.equal(state.answers.length, hits < 2 ? 5 : 4);
    if (hits < 2) assert.equal(committed['cmi.interactions.2.weighting'], '0');
    assert.equal(resume(c, '{').answers.length, 0);
    state.answers[0].picks = [1,1];
    assert.equal(resume(c, JSON.stringify(state)).answers.length, 0);
  }
});

test('resume accepts an unfinished sequence but never counts it as an answer', () => {
  const course = cases[0];
  const state = {slug:course.slug, answers:course.steps.slice(0,2).map(s => ({picks:s.key,seconds:3})),
    review:false, draft:[2,0]};
  const restored = resume(course, JSON.stringify(state));
  assert.deepEqual(restored, state);
  const writes:Record<string,string> = {};
  save({Initialize:()=> 'true', GetValue:()=> '', Terminate:()=> 'true', Commit:()=> 'true',
    SetValue:(key,value)=>{writes[key]=value;return 'true';}},course,'en',restored,6);
  assert.equal(writes['cmi.progress_measure'],'0.5');
  assert.equal(writes['cmi.interactions.2.result'],undefined);
  assert.equal(writes['cmi.score.raw'],undefined);
  assert.deepEqual(resume(course,writes['cmi.suspend_data']).draft,[2,0]);
  for (const draft of [[2,2], [1,4], [0,-1], ['1'], [null], 'not an array']) {
    const invalid = resume(course,JSON.stringify({...state,draft}));
    assert.equal(invalid.draft,undefined);
    assert.equal(invalid.answers.length,2);
  }
  assert.equal(resume(course,JSON.stringify({...state,review:true})).draft,undefined);
});
