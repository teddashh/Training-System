import test from 'node:test';
import assert from 'node:assert/strict';
import { createState } from './state.ts';
import { createRouter } from './router.ts';

test('system administrators record, export and void costs once, separately by currency', async () => {
  const state = createState();
  state.switchView('admin');
  const route = createRouter(state, {now: () => state.data.createdAt, appPath: path => path});
  const path = 'dashboard/costs/';
  const query = new URLSearchParams('year=2026&currency=TWD');
  const data = {key:crypto.randomUUID(), kind:'expense', amount:'109.30', currency:'TWD',
    course:'1', description:'=Test', date:'2026-01-19'};
  const sale = route('POST', path, query, data);
  assert.equal(sale.status, 201);
  const id = (await sale.json()).id;
  assert.equal(route('POST', path, query, data).status, 200);
  assert.equal(route('POST', path, query, {...data, amount:'20'}).status, 409);
  assert.deepEqual((await route('GET', path, query).json()).months, [{month:1, expense:10930, income:0}]);
  query.set('currency', 'USD');
  assert.equal((await route('GET', path, query).json()).total, 0);
  query.set('currency', 'TWD');
  query.set('export', 'csv');
  assert.match(await route('GET', path, query).text(), /'=Test/);
  state.switchView('learner');
  assert.equal(route('GET', path, query).status, 403);
  assert.equal(route('DELETE', path + id + '/').status, 403);
  state.switchView('admin');
  assert.equal(route('DELETE', path + id + '/').status, 204);
  assert.equal(route('POST', path, query, data).status, 409);
});
