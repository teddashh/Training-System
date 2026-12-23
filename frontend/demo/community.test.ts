import test from 'node:test';
import assert from 'node:assert/strict';
import { createState } from './state.ts';
import { createRouter } from './router.ts';

function setup() {
  const state = createState();
  const route = createRouter(state, {now: () => state.data.createdAt, appPath: path => path});
  function request(path: string, body?: Record<string, unknown>) {
    const [resource, query] = path.split('?');
    return route(body ? 'POST' : 'GET', resource, new URLSearchParams(query), body);
  }
  return {state, request};
}

test('only current course members see active threads, with anonymous replies and lesson filtering', async () => {
  const {state, request} = setup();
  const path = 'courses/1/discussion/';
  state.switchView('learner');
  assert.equal(request('courses/7/discussion/').status, 403);
  const module = (await request(path).json()).modules[0].id;
  const post = await request(path, {action:'post', subject:'Arrival', body:'Meet where?', module}).json();
  assert.equal((await request(path).json()).items.length, 0);
  assert.equal((await request(path + '?module=' + module).json()).items[0].id, post.id);
  const reply = await request(path, {action:'reply', parent:post.id, body:'Gate 2', anonymous:true}).json();
  assert.equal(reply.author, null);
  const hide = {action:'moderate', id:reply.id, hidden:true};
  assert.equal(request(path, hide).status, 403);
  state.switchView('admin');
  assert.equal(request(path, hide).status, 200);
  state.switchView('learner');
  assert.deepEqual((await request(path + '?thread=' + post.id).json()).items, []);
  assert.equal((await request(path + '?module=' + module).json()).items[0].replies, 0);
  assert.equal(request('courses/2/discussion/?thread=' + post.id).status, 404);
});

test('course notices deduplicate, revoke, and recheck both the original receipt and current enrollment', async () => {
  const {state, request} = setup();
  const path = 'courses/1/announcements/', inbox = 'courses/inbox/';
  const publish = {action:'publish', request_id:crypto.randomUUID(), subject:'Workshop', body:'Bring your badge'};
  assert.equal(request(path, {...publish, email:true}).status, 403);
  assert.equal((await request(path, publish).json()).count, 1);
  assert.equal((await request(path, publish).json()).count, 1);
  assert.equal(request(path, {...publish, body:'Changed'}).status, 409);
  assert.equal((await request(inbox).json()).unread, 0);
  state.switchView('learner');
  const notices = await request(inbox).json();
  assert.equal(notices.unread, 1);
  const id = notices.items[0].id;
  assert.deepEqual(await request(inbox + '?summary=1').json(), {unread:1, latest:id, total:1});
  assert.equal(request(inbox, {id,read:true}).status, 200);
  assert.deepEqual((await request(inbox + '?unread=1').json()).items, []);
  assert.equal((await request(path).json()).items[0].read, true);
  const row = state.data.enrollments.find(r => r.course === 1)!;
  row.status = 'pending';
  assert.equal(request(inbox, {id,read:false}).status, 404);
  row.status = 'approved';
  row.id++;
  assert.deepEqual((await request(inbox).json()).items, []);
  row.id--;
  state.switchView('admin');
  assert.equal(request(path, {action:'withdraw', id}).status, 200);
  state.switchView('learner');
  assert.deepEqual((await request(inbox).json()).items, []);
});
