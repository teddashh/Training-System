import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {getEventListeners} from 'node:events';
import ts from 'typescript';

const compiled = ts.transpileModule(readFileSync(new URL('./materialVideoRequests.ts', import.meta.url), 'utf8'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
}).outputText;
type Reply = Pick<Response, 'status' | 'ok' | 'headers' | 'json'>;
function setup() {
  const exports = {} as typeof import('./materialVideoRequests.ts');
  const timers = new Map<number, {callback: () => void; milliseconds: number}>();
  const messages: unknown[] = [], calls: RequestInit[] = [], revoked: string[] = [];
  const videos: {videoWidth: number; onloadedmetadata: null | (() => void); onerror: null | (() => void)}[] = [];
  let nextTimer = 0;
  const transport = {answer: async (_init: RequestInit): Promise<Reply> => new Response('{}')};
  runInNewContext(compiled, {
    exports, AbortController, FormData, Uint8Array,
    setTimeout(callback: () => void, milliseconds: number) { const id = ++nextTimer; timers.set(id, {callback, milliseconds}); return id; },
    clearTimeout(id: number) { timers.delete(id); },
    document: {cookie: '', createElement() {
      const video = {videoWidth: 320, onloadedmetadata: null, onerror: null, load() {}, removeAttribute() {}};
      videos.push(video); return video;
    }},
    URL: {createObjectURL: () => 'blob:synthetic', revokeObjectURL: (url: string) => revoked.push(url)},
    require(name: string) {
      if (name === './i18n') return {getLocale: () => 'en'};
      if (name === './api') return {
        request: async (_path: string, init: RequestInit) => {calls.push(init); return transport.answer(init);},
        apiErrorMessage: (body: unknown) => {messages.push(body); return 'Server sentence.';},
      };
      throw new Error('Unexpected dependency: ' + name);
    },
  });
  return {...exports, requests: exports.materialVideoRequests('/api/courses/1/materials/'), timers, calls, messages, videos, revoked, transport};
}
test('request limits are 10 minutes for a part, 60 seconds for list/start/finish, and 15 seconds for cancel', async () => {
  for (const stage of ['list', 'start', 'part', 'finish', 'cancel'] as const) {
    const s = setup(), caller = new AbortController();
    s.transport.answer = async () => new Response(stage === 'list' ? '[]' : '{}');
    const file = Object.assign(new Blob(['synthetic']), {name: 'synthetic.mp4'});
    const pending = stage === 'list' ? s.requests.list(caller.signal)
      : stage === 'start' ? s.requests.start(file, caller.signal)
      : stage === 'part' ? s.requests.part('synthetic', 0, file, caller.signal)
      : stage === 'finish' ? s.requests.finish('synthetic', {}, caller.signal)
      : s.requests.cancel('synthetic');
    assert.deepEqual([...s.timers.values()].map(timer => timer.milliseconds), [stage === 'part' ? 600_000 : stage === 'cancel' ? 15_000 : 60_000]);
    assert.notEqual(s.calls[0].signal, caller.signal);
    if (stage !== 'cancel') assert.equal(getEventListeners(caller.signal, 'abort').length, 1);
    await pending;
    assert.equal(s.timers.size, 0); assert.equal(getEventListeners(caller.signal, 'abort').length, 0);
  }
});
test('the request timer remains active while reading the answer body and aborts a stalled body', async () => {
  const s = setup(), caller = new AbortController();
  let entered!: () => void;
  const reading = new Promise<void>(resolve => {entered = resolve;});
  s.transport.answer = async init => ({status: 201, ok: true, headers: new Headers(), json: () => new Promise((_resolve, reject) => {
    init.signal!.addEventListener('abort', () => reject(new Error('Body timed out')), {once: true}); entered();
  })});
  const pending = s.requests.start(Object.assign(new Blob(['synthetic']), {name: 'synthetic.mp4'}), caller.signal);
  const rejected = assert.rejects(pending, {message: 'Body timed out'});
  await reading;
  assert.equal(s.timers.size, 1);
  [...s.timers.values()][0].callback(); await rejected;
  assert.equal(s.calls[0].signal!.aborted, true); assert.equal(s.timers.size, 0);
  assert.equal(getEventListeners(caller.signal, 'abort').length, 0);
});
test('caller cancellation and failed requests clear the timer and remove the abort listener', async () => {
  for (const abort of [true, false]) {
    const s = setup(), caller = new AbortController();
    s.transport.answer = async init => {
      if (!abort) throw new Error('Lost request');
      return new Promise((_resolve, reject) => init.signal!.addEventListener('abort', () => reject(new Error('Aborted')), {once: true}));
    };
    const pending = s.requests.part('synthetic', 0, new Blob(['synthetic']), caller.signal);
    const rejected = assert.rejects(pending, {message: abort ? 'Aborted' : 'Lost request'});
    if (abort) caller.abort();
    await rejected;
    assert.equal(s.timers.size, 0); assert.equal(getEventListeners(caller.signal, 'abort').length, 0);
  }
});
test('each non-2xx upload answer obtains its message from the shared API body reader', async () => {
  for (const stage of ['start', 'part', 'finish', 'cancel'] as const) {
    const s = setup(), body = ['There is not enough storage for this file.'], signal = new AbortController().signal;
    s.transport.answer = async () => new Response(JSON.stringify(body), {status: 400});
    const file = Object.assign(new Blob(['synthetic']), {name: 'synthetic.mp4'});
    const reply = await (stage === 'start' ? s.requests.start(file, signal)
      : stage === 'part' ? s.requests.part('synthetic', 0, file, signal)
      : stage === 'finish' ? s.requests.finish('synthetic', {}, signal)
      : s.requests.cancel('synthetic')) as {message: string};
    assert.equal(reply.message, 'Server sentence.'); assert.deepEqual(s.messages, [body]);
  }
});
test('a missing ftyp signature refuses without creating a video element', async () => {
  const s = setup();
  for (const bytes of ['not an mp4', 'ftyp', '1234ftypx'.slice(0, 7)]) {
    assert.equal(await s.checkVideoPlayable(Object.assign(new Blob([bytes]), {name: 'synthetic.mp4'}), new AbortController().signal), false);
  }
  assert.equal(s.videos.length, 0); assert.equal(s.timers.size, 0); assert.deepEqual(s.revoked, []);
});
test('an ftyp signature reaches the detached video probe and releases its URL afterwards', async () => {
  const s = setup(), file = Object.assign(new Blob(['1234ftyp synthetic']), {name: 'synthetic.mp4'});
  const pending = s.checkVideoPlayable(file, new AbortController().signal);
  await new Promise<void>(resolve => setImmediate(resolve));
  assert.equal(s.videos.length, 1); assert.equal([...s.timers.values()][0].milliseconds, 15_000);
  s.videos[0].onloadedmetadata!(); assert.equal(await pending, true);
  assert.deepEqual(s.revoked, ['blob:synthetic']); assert.equal(s.timers.size, 0);
});
