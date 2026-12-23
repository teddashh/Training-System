import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const source = readFileSync(new URL('../../backend/training/scorm_runtime.js', import.meta.url), 'utf8');

function launch(cmi: Record<string, string> = {}, limit?: number, navigation?: unknown) {
  const events: Record<string, (event?: unknown) => void> = {};
  const messages: { type: string; navigation_request?: string; terminated?: boolean; exited?: boolean; notify?: boolean; cmi: typeof cmi, close_request?: string }[] = [];
  const parent = { postMessage: (message: typeof messages[number]) => messages.push(message) };
  const window = {} as Record<string, Record<string, (...values: string[]) => string>>;
  let timer: (() => void) | undefined;
  let now = 0, removed = false;
  let timeout: { callback: () => void; at: number } | undefined;
  const advance = (ms: number) => {
    now += ms;
    if (timeout && now >= timeout.at) {
      const { callback } = timeout;
      timeout = undefined;
      callback();
    }
  };
  runInNewContext(source, {
    window, parent, CONFIG: { cmi, navigation, time_limit_ms: limit, origin: 'https://example.test', nonce: 'test' },
    document: { getElementById: () => removed ? null : { remove: () => { removed = true; } } },
    performance: { now: () => now },
    setTimeout: (callback: () => void, delay: number) => { timeout = {callback, at: now + delay}; return 1; },
    clearTimeout: () => { timeout = undefined; },
    setInterval: (callback: () => void) => { timer = callback; return 1; },
    clearInterval: () => { timer = undefined; },
    addEventListener: (key: string, callback: () => void) => { events[key] = callback; },
  });
  return { advance, removed: () => removed, legacy: window.API, modern: window.API_1484_11, messages, events, parent, tick: () => timer?.() };
}

test('2004 lifecycle errors, write-only fields, timed flush and final close acknowledgement', () => {
  const { modern: api, messages, events, parent, tick } = launch();
  const error = (code: string) => assert.equal(api.GetLastError(), code);
  assert.equal(api.GetValue('cmi.location'), ''); error('122');
  assert.equal(api.Commit(''), 'false'); error('142');
  assert.equal(api.SetValue('cmi.location', 'A'), 'false'); error('132');
  assert.equal(api.Initialize(''), 'true');
  assert.equal(api.Initialize(''), 'false'); error('103');
  assert.equal(api.GetValue('cmi._version'), '1.0');
  assert.equal(api.GetValue('cmi.mode'), 'normal');
  assert.equal(api.GetValue('cmi.credit'), 'credit');
  assert.equal(api.SetValue('cmi.learner_name', 'forged'), 'false'); error('404');
  assert.equal(api.SetValue('cmi.total_time', 'PT1S'), 'false'); error('404');
  assert.equal(api.SetValue('cmi.session_time', 'PT3.42S'), 'true');
  assert.equal(api.GetValue('cmi.session_time'), ''); error('405');
  assert.equal(api.SetValue('cmi.session_time', 'P2X'), 'false'); error('406');
  assert.equal(api.GetValue('cmi.nosuchfield'), ''); error('401');
  assert.equal(api.GetValue('cmi.score.scaled'), ''); error('403');
  assert.equal(api.SetValue('cmi.location', 'B'), 'true');
  tick(); tick();
  assert.equal(messages.length, 1);
  events.message({ source: parent, origin: 'https://example.test', data: { nonce: 'test', type: 'scorm.ack', sequence: 1, ok: false } });
  tick(); assert.equal(messages.length, 2);
  assert.equal(api.Terminate(''), 'true');
  assert.equal(api.GetValue('cmi.location'), ''); error('123');
  assert.equal(api.SetValue('cmi.location', 'C'), 'false'); error('133');
  assert.equal(api.Commit(''), 'false'); error('143');
  assert.equal(api.Terminate(''), 'false'); error('113');
  assert.equal(api.Initialize(''), 'false'); error('104');
  tick(); assert.equal(messages.length, 3);
  events.message({ source: parent, origin: 'https://example.test', data: { nonce: 'test', type: 'scorm.flush', close_request: 'end' } });
  assert.equal(messages.at(-1)?.close_request, 'end');
  assert.equal(messages.at(-1)?.cmi['cmi.location'], 'B');
});

test('2004 collections, dependencies, score ranges, preferences and comments', () => {
  const { modern: api } = launch({ 'cmi.comments_from_lms.0.comment': 'Review' });
  api.Initialize('');
  function write(key: string, value: string, code = '0') {
    assert.equal(api.SetValue('cmi.' + key, value), code === '0' ? 'true' : 'false', key);
    assert.equal(api.GetLastError(), code, key);
  }
  assert.equal(api.GetValue('cmi.score._children'), 'scaled,raw,min,max');
  write('score.raw', '99.5');
  write('score.raw', 'NaN', '406');
  write('score.scaled', '-1');
  write('score.scaled', '1.01', '407');
  write('progress_measure', '-0.1', '407');
  write('completion_status', 'passed', '406');
  write('success_status', 'passed');
  write('learner_preference.audio_captioning', '2', '406');
  write('learner_preference.audio_level', '-1', '407');
  write('learner_preference.language', 'zh-TW');
  write('learner_preference.language', 'bad value!', '406');
  write('objectives.0.score.raw', '10', '408');
  write('objectives.0.id', 'intro');
  write('objectives.1.id', 'intro', '351');
  write('objectives.0.score.scaled', '0.9');
  write('interactions.1.id', 'gap', '351');
  write('interactions.0.id', 'quiz');
  write('interactions.0.learner_response', 'false', '408');
  write('interactions.0.type', 'true-false');
  write('interactions.0.learner_response', '0', '406');
  write('interactions.0.learner_response', 'true');
  write('interactions.0.objectives.0.id', 'intro');
  write('interactions.0.correct_responses.0.pattern', 'true');
  write('interactions.0.result', 'correct');
  write('interactions.0.latency', 'PT8S');
  write('interactions.0.latency', 'PT', '406');
  assert.equal(api.GetValue('cmi.interactions.0.correct_responses._count'), '1');
  assert.equal(api.GetValue('cmi.interactions.0.objectives._count'), '1');
  assert.equal(api.GetValue('cmi.comments_from_lms.0.comment'), 'Review');
  write('comments_from_lms.0.comment', 'forged', '404');
  write('comments_from_learner.0.comment', 'Help');
  write('comments_from_learner.0.timestamp', '2026-02-30T16:05:00Z', '406');
  write('comments_from_learner.0.timestamp', '2026-02-28T16:05:00Z');
  assert.equal(api.GetValue('cmi.comments_from_learner._count'), '1');
});

test('1.2 preserves progress extensions while enforcing legacy metadata and interaction rules', () => {
  const { legacy: api } = launch();
  api.LMSInitialize('');
  assert.equal(api.LMSGetValue('cmi.core.lesson_mode'), 'normal');
  assert.equal(api.LMSGetValue('cmi.core.credit'), 'credit');
  assert.match(api.LMSGetValue('cmi.core._children'), /lesson_status/);
  assert.equal(api.LMSSetValue('cmi.core.total_time', '0000:10:01'), 'false');
  assert.equal(api.LMSGetLastError(), '403');
  assert.equal(api.LMSSetValue('cmi.core.session_time', '0000:80:01'), 'false');
  assert.equal(api.LMSGetLastError(), '405');
  assert.equal(api.LMSSetValue('cmi.core.session_time', '0000:59:59.25'), 'true');
  assert.equal(api.LMSSetValue('cmi.core.score.raw', '101'), 'false');
  assert.equal(api.LMSSetValue('cmi.progress_measure', '0.5'), 'true');
  assert.equal(api.LMSSetValue('cmi.interactions.0.id', 'quiz'), 'true');
  assert.equal(api.LMSSetValue('cmi.interactions.0.type', 'choice'), 'true');
  assert.equal(api.LMSSetValue('cmi.interactions.0.student_response', 'a,b'), 'true');
  assert.equal(api.LMSSetValue('cmi.interactions.0.result', 'wrong'), 'true');
  assert.equal(api.LMSGetValue('cmi.interactions.0.result'), '');
  assert.equal(api.LMSGetLastError(), '404');
  assert.equal(api.LMSGetValue('cmi.interactions._count'), '1');
  assert.equal(api.LMSGetValue('cmi.core._count'), '');
  assert.equal(api.LMSGetLastError(), '203');
});

test('manifest targets derive status on read and before the SCO commits its snapshot', () => {
  const { modern: api, messages } = launch({'cmi.completion_threshold': '.6', 'cmi.scaled_passing_score': '.75'});
  api.Initialize('');
  api.SetValue('cmi.completion_status', 'completed');
  assert.equal(api.GetValue('cmi.completion_status'), 'completed');
  api.SetValue('cmi.progress_measure', '.59');
  api.SetValue('cmi.score.scaled', '.75');
  assert.equal(api.GetValue('cmi.completion_status'), 'incomplete');
  assert.equal(api.GetValue('cmi.success_status'), 'passed');
  api.SetValue('cmi.progress_measure', '.60');
  api.SetValue('cmi.score.scaled', '.74');
  api.SetValue('cmi.success_status', 'passed');
  api.Commit('');
  assert.equal(messages[0].cmi['cmi.completion_status'], 'completed');
  assert.equal(messages[0].cmi['cmi.success_status'], 'failed');
  const { legacy } = launch({'cmi.student_data.mastery_score': '85'});
  legacy.LMSInitialize('');
  legacy.LMSSetValue('cmi.core.score.raw', '84.9');
  assert.equal(legacy.LMSGetValue('cmi.core.lesson_status'), 'failed');
  legacy.LMSSetValue('cmi.core.score.raw', '85');
  assert.equal(legacy.LMSGetValue('cmi.core.lesson_status'), 'passed');
});

test('SCORM 1.2 validates all eight CMIFeedback formats for responses and answer patterns', () => {
  const { legacy: api } = launch();
  api.LMSInitialize('');
  const formats = [
    ['true-false', '1', 'true'], ['choice', '{a,b,2}', 'aa,bb'], ['matching', '{1.a,2.b}', '1.a,2'],
    ['sequencing', 'a,c,b', '1,,2'], ['likert', '6', 'bad'], ['numeric', '-1.2', 'NaN'],
    ['performance', 'Open the file', 'x'.repeat(256)], ['fill-in', '繁體中文', 'x'.repeat(256)],
  ];
  formats.forEach(([kind, valid, invalid], i) => {
    const prefix = 'cmi.interactions.' + i + '.';
    api.LMSSetValue(prefix + 'id', 'test-' + i);
    api.LMSSetValue(prefix + 'type', kind);
    for (const target of ['student_response', 'correct_responses.0.pattern']) {
      assert.equal(api.LMSSetValue(prefix + target, valid), 'true', kind);
      assert.equal(api.LMSSetValue(prefix + target, invalid), 'false', kind);
      assert.equal(api.LMSGetLastError(), '405');
    }
  });
});

test('SCORM 2004 validates nested response grammar, reserved delimiters and pattern limits', () => {
  const { modern: api } = launch();
  api.Initialize('');
  const formats = [
    ['true-false', 'false', 't', 'true', '1'],
    ['choice', 'a[,]b', 'a[,]a', '', 'a[,]'],
    ['matching', '1[.]a[,]2[.]b', 'a[.]', '1[.]a', ''],
    ['sequencing', 'a[,]b[,]b', 'a[,][,]b', 'b[,]a', 'two words'],
    ['likert', 'neutral', 'two words', '5', ''],
    ['numeric', '-1.5', '1[:]3', '[:]3', '10[:]2'],
    ['performance', '[.]click here[,]step2[.]', 'step2', '{order_matters=false}step[.]2[:]3', '[.]'],
    ['fill-in', '{lang=zh-TW}訓練[,]course', '{lang=}text', '{order_matters=true}{case_matters=false}{lang=en}yes', '{case_matters=maybe}x'],
    ['long-fill-in', '{lang=es}texto', '{lang=es_ES}x', '{case_matters=true}text', '{order_matters=true}x'],
  ];
  formats.forEach(([kind, response, badResponse, pattern, badPattern], i) => {
    const prefix = 'cmi.interactions.' + i + '.';
    api.SetValue(prefix + 'id', 'test-' + i);
    api.SetValue(prefix + 'type', kind);
    for (const [target, valid, invalid] of [
      ['learner_response', response, badResponse], ['correct_responses.0.pattern', pattern, badPattern],
    ]) {
      assert.equal(api.SetValue(prefix + target, valid), 'true', kind + ' ' + target);
      assert.equal(api.SetValue(prefix + target, invalid), 'false', kind + ' ' + target);
      assert.equal(api.GetLastError(), '406');
      assert.equal(api.GetValue(prefix + target), valid);
    }
    if (['true-false', 'numeric', 'likert'].includes(kind)) {
      assert.equal(api.SetValue(prefix + 'correct_responses.1.pattern', pattern), 'false', kind);
      assert.equal(api.GetLastError(), '351');
    }
  });
  const other = 'cmi.interactions.' + formats.length + '.';
  api.SetValue(other + 'id', 'other');
  api.SetValue(other + 'type', 'other');
  assert.equal(api.SetValue(other + 'learner_response', 'text[,]literal'), 'true');
  assert.equal(api.SetValue(other + 'correct_responses.0.pattern', 'exact'), 'true');
  assert.equal(api.SetValue(other + 'correct_responses.1.pattern', 'other'), 'false');
  assert.equal(api.GetLastError(), '351');
});

test('attempt deadlines honor both message modes, request close and stop callbacks after termination', () => {
  for (const action of ['exit,message', 'exit,no message', 'continue,message', 'continue,no message']) {
    const runtime = launch({ 'cmi.time_limit_action': action }, 1500);
    const { modern, messages } = runtime;
    modern.Initialize('');
    modern.SetValue('cmi.location', 'final');
    runtime.advance(1499);
    assert.equal(messages.length, 0);
    runtime.advance(1);
    const exited = action.startsWith('exit,');
    const notify = action.endsWith(',message');
    assert.equal(runtime.removed(), exited);
    assert.equal(modern.SetValue('cmi.location', 'late'), exited ? 'false' : 'true');
    const expired = messages.find(m => m.type === 'scorm.timeout');
    if (exited || notify) {
      assert.equal(expired?.notify, notify);
      assert.equal(expired?.exited, exited);
    } else assert.equal(messages.length, 0);
    if (exited) {
      assert.equal(messages[0].cmi['cmi.location'], 'final');
      assert.equal(messages[0].cmi['cmi.exit'], 'time-out');
      runtime.events.message({ source: runtime.parent, origin: 'https://example.test',
        data: { nonce: 'test', type: 'scorm.flush', close_request: 'close' } });
      assert.equal(messages.at(-1)?.close_request, 'close');
    }
  }
  const legacy = launch({ 'cmi.student_data.time_limit_action': 'exit,no message' }, 2147483648);
  legacy.legacy.LMSInitialize('');
  legacy.advance(2147483647);
  assert.equal(legacy.messages.length, 0);
  legacy.advance(1);
  assert.equal(legacy.messages[0].cmi['cmi.core.exit'], 'time-out');
  const early = launch({ 'cmi.time_limit_action': 'exit,message' }, 1000);
  early.modern.Initialize('');
  early.modern.Terminate('');
  early.advance(1001);
  assert.equal(early.removed(), false);
  assert.equal(early.messages.length, 1);
});

test('2004 navigation reports authenticated choices and defers transitions until termination', () => {
  const navigation = {current: 'a', next: null, previous: null,
    items: [{id: 'a', available: true}, {id: 'b', available: false}]};
  const { modern: api, messages, events, parent } = launch({}, undefined, navigation);
  api.Initialize('');
  assert.equal(api.GetValue('adl.nav.request'), '_none_');
  assert.equal(api.GetValue('adl.nav.request_valid.continue'), 'false');
  assert.equal(api.GetValue('adl.nav.request_valid.choice.{target=b}'), 'false');
  assert.equal(api.SetValue('adl.nav.request_valid.previous', 'true'), 'false');
  assert.equal(api.GetLastError(), '404');
  assert.equal(api.SetValue('adl.nav.request', '{target=other}choice'), 'false');
  assert.equal(api.GetLastError(), '406');
  api.SetValue('cmi.completion_status', 'completed');
  api.Commit('');
  const ack = {nonce: 'test', type: 'scorm.ack', sequence: 1, ok: true,
    navigation: {...navigation, next: 'b', items: [{id: 'b', available: true}]}};
  events.message({source: parent, origin: 'https://other.test', data: ack});
  assert.equal(api.GetValue('adl.nav.request_valid.continue'), 'false');
  events.message({source: parent, origin: 'https://example.test', data: ack});
  assert.equal(api.GetValue('adl.nav.request_valid.continue'), 'true');
  assert.equal(api.GetValue('adl.nav.request_valid.choice.{target=b}'), 'true');
  assert.equal(api.SetValue('adl.nav.request', '{target=b}choice'), 'true');
  api.Commit('');
  assert.equal(messages.at(-1)?.navigation_request, undefined);
  api.Terminate('');
  assert.equal(messages.at(-1)?.navigation_request, '{target=b}choice');
  assert.equal(messages.at(-1)?.cmi['adl.nav.request'], undefined);
});

test('post-conditions can distinguish an actual termination from intermediate commits', () => {
  const {modern: api, messages} = launch();
  api.Initialize('');
  api.Commit('');
  assert.equal(messages.at(-1)?.terminated, false);
  api.Terminate('');
  assert.equal(messages.at(-1)?.terminated, true);
  assert.equal(messages.at(-1)?.navigation_request, undefined);
});

test('jump reports current access and delivers a named request only on termination', () => {
  const { modern: api, messages } = launch({}, undefined, {items: [
    {id: 'lab', available: true}, {id: 'locked', available: false},
  ]});
  api.Initialize('');
  assert.equal(api.GetValue('adl.nav.request_valid.jump.{target=lab}'), 'true');
  assert.equal(api.GetValue('adl.nav.request_valid.jump.{target=locked}'), 'false');
  assert.equal(api.SetValue('adl.nav.request', '{target=missing}jump'), 'false');
  assert.equal(api.GetLastError(), '406');
  assert.equal(api.SetValue('adl.nav.request', '{target=lab}jump'), 'true');
  api.Commit('');
  assert.equal(messages.at(-1)?.navigation_request, undefined);
  api.Terminate('');
  assert.equal(messages.at(-1)?.navigation_request, '{target=lab}jump');
});

test('abandon and abandonAll discard buffered values even on a close retry', () => {
  for (const action of ['abandon', 'abandonAll']) {
    const {modern: api, messages, events, parent} = launch({}, undefined, {items: []});
    api.Initialize('');
    api.SetValue('cmi.location', 'saved');
    api.Commit('');
    api.SetValue('cmi.location', 'discard me');
    assert.equal(api.SetValue('adl.nav.request', action), 'true');
    api.Terminate('');
    events.message({source: parent, origin: 'https://example.test',
      data: {nonce: 'test', type: 'scorm.flush', close_request: 'retry'}});
    assert.equal(messages.length, 3);
    assert.equal(messages[0].cmi['cmi.location'], 'saved');
    for (const message of messages.slice(1)) {
      assert.equal(message.navigation_request, action);
      assert.equal(message.terminated, true);
      assert.deepEqual(Object.keys(message.cmi), []);
    }
    assert.equal(messages[2].close_request, 'retry');
  }
});

test('a close retry carries the terminal request and final snapshot', () => {
  const {modern: api, messages, events, parent} = launch({}, undefined, {items: []});
  api.Initialize('');
  api.SetValue('cmi.location', 'final');
  api.SetValue('adl.nav.request', 'exitAll');
  api.Terminate('');
  events.message({source: parent, origin: 'https://example.test',
    data: {nonce: 'test', type: 'scorm.flush', close_request: 'save-again'}});
  assert.equal(messages.at(-1)?.navigation_request, 'exitAll');
  assert.equal(messages.at(-1)?.terminated, true);
  assert.equal(messages.at(-1)?.cmi['cmi.location'], 'final');
});
