import test from 'node:test';
import assert from 'node:assert/strict';
import {materialVideoUpload, retryDelay, UPLOAD_FAILED, VIDEO_UNPLAYABLE, MATERIAL_VIDEO_MAX_BYTES, UploadCancelled, type VideoFile, type VideoUploadRequests, type UploadReply} from './materialVideoUpload.ts';

type Row = {id: number; filename: string; size: number};
function setup(size = 10) {
  const file: VideoFile = Object.assign(new Blob([new Uint8Array(size)]), {name: 'synthetic.mp4'});
  const row: Row = {id: 2, filename: file.name, size};
  const parts: {offset: number; size: number}[] = [], waits: number[] = [], cancels: string[] = [], progress: number[] = [];
  let starts = 0, finishes = 0, probes = 0;
  const requests: VideoUploadRequests<Row> = {
    playable: async () => { probes++; return true; },
    list: async () => [{...row, id: 1}],
    start: async () => { starts++; return {status: 201, body: {upload: 'synthetic-token', offset: 0, part_size: 4}}; },
    part: async (_token, offset, part) => { parts.push({offset, size: part.size}); return {status: 200, body: {offset: offset + part.size}}; },
    finish: async () => { finishes++; return {status: 201, body: row}; },
    cancel: async token => { cancels.push(token); },
    wait: async ms => { waits.push(ms); },
  };
  const upload = materialVideoUpload(requests);
  return {file, row, parts, waits, cancels, progress, requests, upload,
    run: () => upload.run(file, {title: 'Synthetic reference', access: 'view', timing: 'outside'}, p => progress.push(p)),
    get starts() {return starts;}, get finishes() {return finishes;}, get probes() {return probes;}};
}
test('sequential offsets and final part size for divisible and nondivisible files', async () => {
  for (const size of [8, 10]) {
    const s = setup(size);
    assert.deepEqual(await s.run(), s.row);
    assert.deepEqual(s.parts, size === 8 ? [{offset: 0, size: 4}, {offset: 4, size: 4}] : [{offset: 0, size: 4}, {offset: 4, size: 4}, {offset: 8, size: 2}]);
    assert.equal(s.starts, 1); assert.equal(s.finishes, 1); assert.equal(s.probes, 1);
    assert.ok(s.progress.every(Number.isInteger)); assert.equal(s.progress.at(-1), 100);
  }
});
test('network, 5xx and 429 failures retry the same part with growing waits and Retry-After', async () => {
  const s = setup(4), original = s.requests.part;
  let calls = 0;
  s.requests.part = async (...args) => {
    calls++;
    if (calls === 1) throw new Error('Network');
    if (calls === 2) return {status: 503, body: {}};
    if (calls === 3) return {status: 429, body: {}, retryAfter: '3'};
    return original(...args);
  };
  await s.run(); assert.equal(calls, 4); assert.deepEqual(s.waits, [1000, 2000, 4000]);
  assert.equal(retryDelay(1, 'Mon, 07 Dec 2026 12:00:05 GMT', Date.parse('2026-12-07T12:00:00Z')), 5000);
  assert.equal(retryDelay(3, '7'), 7000);
});
test('409 offsets move forward and backward and determine the next slice', async () => {
  const s = setup(10), original = s.requests.part;
  const offsets: number[] = [];
  s.requests.part = async (...args) => {
    offsets.push(args[1]);
    if (offsets.length === 1) return {status: 409, body: {offset: 8}};
    if (offsets.length === 2) return {status: 409, body: {offset: 4}};
    return original(...args);
  };
  await s.run(); assert.deepEqual(offsets, [0, 8, 4, 8]);
});
test('five consecutive failures stop; the same file continues the token and offset', async () => {
  const s = setup(), original = s.requests.part;
  let failures = 0;
  s.requests.part = async (...args) => {
    if (args[1] === 4 && failures < 5) { failures++; return {status: 503, body: {}}; }
    return original(...args);
  };
  await assert.rejects(s.run(), {message: UPLOAD_FAILED});
  assert.equal(failures, 5); assert.equal(s.waits.length, 4); assert.equal(s.finishes, 0);
  assert.deepEqual(s.waits, [1000, 2000, 4000, 8000]);
  await s.run();
  assert.equal(s.starts, 1); assert.equal(s.probes, 1);
  assert.deepEqual(s.parts.map(p => p.offset), [0, 4, 8]);
});
test('a successful part resets consecutive failures', async () => {
  const s = setup(8), original = s.requests.part, attempts = new Map<number, number>();
  s.requests.part = async (...args) => {
    const count = (attempts.get(args[1]) || 0) + 1; attempts.set(args[1], count);
    return count < 5 ? {status: 500, body: {}} : original(...args);
  };
  await s.run(); assert.deepEqual([...attempts.values()], [5, 5]);
});
test('cancel aborts the part in flight, sends DELETE and next press starts again', async () => {
  const s = setup(), original = s.requests.part;
  let entered!: () => void;
  const waiting = new Promise<void>(resolve => {entered = resolve;});
  s.requests.part = async (_token, _offset, _part, signal) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new Error('Aborted')), {once: true}); entered();
  });
  const running = assert.rejects(s.run(), UploadCancelled); await waiting;
  await s.upload.cancel(); await running;
  assert.deepEqual(s.cancels, ['synthetic-token']); assert.equal(s.finishes, 0);
  s.requests.part = original; await s.run(); assert.equal(s.starts, 2);
});
test('cancel during a retry wait stops all subsequent parts', async () => {
  const s = setup();
  let entered!: () => void;
  const waiting = new Promise<void>(resolve => {entered = resolve;});
  s.requests.part = async () => ({status: 500, body: {}});
  s.requests.wait = async (_ms, signal) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new Error('Aborted')), {once: true}); entered();
  });
  const running = assert.rejects(s.run(), UploadCancelled); await waiting; await s.upload.cancel(); await running;
  assert.deepEqual(s.cancels, ['synthetic-token']); assert.equal(s.finishes, 0);
});
test('a different file cancels the previous token and probes and starts afresh', async () => {
  const s = setup(), original = s.requests.part;
  s.requests.part = async () => ({status: 503, body: {}});
  await assert.rejects(s.run(), {message: UPLOAD_FAILED});
  s.requests.part = original;
  const other = {...s.file, name: 'other.mp4', size: 4, slice: s.file.slice.bind(s.file)};
  await s.upload.run(other, {}, () => {});
  assert.deepEqual(s.cancels, ['synthetic-token']); assert.equal(s.starts, 2); assert.equal(s.probes, 2);
});
test('a rejected playability check sends no list or upload requests', async () => {
  const s = setup(); let lists = 0;
  s.requests.playable = async () => false;
  s.requests.list = async () => {lists++; return [];};
  await assert.rejects(s.run(), {message: VIDEO_UNPLAYABLE});
  assert.equal(lists, 0); assert.equal(s.starts, 0); assert.equal(s.parts.length, 0);
});
test('lost finish answer reconciles only a new row with the file name and size', async () => {
  const s = setup(); let lists = 0, finishes = 0;
  s.requests.list = async () => ++lists === 1 ? [{...s.row, id: 1}] : [{...s.row, id: 1}, {...s.row, id: 3, size: 99}, {...s.row, id: 4, filename: 'other.mp4'}, s.row];
  s.requests.finish = async () => {finishes++; throw new Error('Lost response');};
  assert.deepEqual(await s.run(), s.row); assert.equal(finishes, 1); assert.equal(lists, 2);
});
test('uncertain finish is never resent automatically; next press resends without parts', async () => {
  const s = setup(), original = s.requests.finish; let calls = 0;
  s.requests.finish = async (...args) => { if (++calls === 1) throw new Error('Lost'); return original(...args); };
  await assert.rejects(s.run(), {message: UPLOAD_FAILED}); assert.equal(calls, 1);
  await s.run(); assert.equal(calls, 2); assert.equal(s.starts, 1); assert.equal(s.parts.length, 3);
});
test('a resumed finish 409 sends missing bytes, and a 400 restarts a vanished upload', async () => {
  for (const status of [409, 400]) {
    const s = setup(), original = s.requests.finish; let calls = 0;
    s.requests.finish = async (...args): Promise<UploadReply<Row & {offset?: number}>> => {
      if (++calls === 1) throw new Error('Lost');
      if (calls === 2) return {status, body: {...s.row, offset: 4}, message: 'The upload has expired.'};
      return original(...args);
    };
    await assert.rejects(s.run(), {message: UPLOAD_FAILED});
    if (status === 400) {
      await assert.rejects(s.run(), {message: 'The upload has expired.'});
      assert.equal(s.starts, 1); assert.equal(s.parts.length, 3);
    }
    await s.run();
    assert.equal(s.starts, status === 400 ? 2 : 1);
    assert.deepEqual(s.parts.slice(3).map(p => p.offset), status === 400 ? [0, 4, 8] : [4, 8]);
  }
});
test('a refused start shows its sentence and sends no part', async () => {
  for (const status of [400, 429, 503]) {
    const s = setup(); let starts = 0;
    s.requests.start = async () => { starts++; return {status, body: {}, message: 'There is not enough storage for this file.'}; };
    await assert.rejects(s.run(), {message: 'There is not enough storage for this file.'});
    assert.equal(starts, 1); assert.equal(s.parts.length, 0); assert.equal(s.finishes, 0); assert.deepEqual(s.cancels, []);
  }
});
test('a part refusal cancels and forgets the upload; the same file starts from zero on the next press', async () => {
  for (const status of [400, 401, 403, 404, 413, 422]) {
    const s = setup(), original = s.requests.part;
    s.requests.part = async (...args) => args[1] === 4 ? {status, body: {}, message: 'This upload is invalid or has expired. Start the upload again.'} : original(...args);
    await assert.rejects(s.run(), {message: 'This upload is invalid or has expired. Start the upload again.'});
    assert.deepEqual(s.cancels, ['synthetic-token']); assert.equal(s.starts, 1); assert.equal(s.finishes, 0);
    s.requests.part = original; await s.run();
    assert.equal(s.starts, 2); assert.deepEqual(s.parts.map(part => part.offset), [0, 0, 4, 8]);
  }
});
test('a finish refusal shows its sentence with no automatic restart; the next press starts from zero', async () => {
  for (const status of [400, 401, 403, 404, 413, 422]) {
    const s = setup(), original = s.requests.finish; let finishes = 0;
    s.requests.finish = async () => { finishes++; return {status, body: s.row, message: 'The file contents do not match the file type.'}; };
    await assert.rejects(s.run(), {message: 'The file contents do not match the file type.'});
    assert.equal(s.starts, 1); assert.equal(finishes, 1); assert.deepEqual(s.cancels, ['synthetic-token']);
    s.requests.finish = original; await s.run();
    assert.equal(s.starts, 2); assert.deepEqual(s.parts.map(part => part.offset), [0, 4, 8, 0, 4, 8]);
  }
});
test('failed or unanswered cancellation cannot hide a part or finish refusal', async () => {
  for (const stage of ['part', 'finish'] as const) for (const lost of [false, true]) {
    const s = setup();
    s.requests[stage] = async () => ({status: 400, body: s.row, message: 'The file contents do not match the file type.'});
    s.requests.cancel = async () => { if (lost) return new Promise(() => {}); throw new Error('Cancel failed'); };
    await assert.rejects(s.run(), {message: 'The file contents do not match the file type.'});
  }
});
test('empty and oversized files get the limit sentence without a request or playability probe', async () => {
  for (const size of [0, MATERIAL_VIDEO_MAX_BYTES + 1]) {
    const s = setup(), calls: string[] = [];
    s.requests.playable = async () => { calls.push('probe'); return true; };
    s.requests.list = async () => { calls.push('list'); return []; };
    const file: VideoFile = {name: 'synthetic.mp4', size, slice: () => { throw new Error('File read'); }};
    await assert.rejects(s.upload.run(file, {}, () => {}), {message: 'Upload an MP4 file up to 2 GB.'});
    assert.deepEqual(calls, []); assert.equal(s.starts, 0); assert.equal(s.parts.length, 0); assert.equal(s.finishes, 0); assert.deepEqual(s.cancels, []);
  }
  assert.equal(MATERIAL_VIDEO_MAX_BYTES, 2000 * 1024 * 1024);
});
test('invalid server offsets fail instead of sending bytes from an invalid position', async () => {
  for (const offset of [-1, 11, 1.5, undefined]) {
    const s = setup(); s.requests.part = async () => ({status: 409, body: {offset}});
    await assert.rejects(s.run(), {message: UPLOAD_FAILED}); assert.equal(s.finishes, 0);
  }
});
