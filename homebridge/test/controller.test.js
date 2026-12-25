import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createAircon, createApi, createLight } from '../plugins/homebridge-smarthome-api/controller.js';

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
function recorder() {
  const calls = [];
  const api = async (path, value) => { calls.push(value === undefined ? path : `${path}=${value}`); };
  return { calls, api };
}
const fast = { debounceMs: 5, offRepeatMs: 15 };

test('light: on/off and brightness are merged into ordered calls', async () => {
  const { calls, api } = recorder(); const state = {};
  const set = createLight({ api, state, ...fast });
  await Promise.all([set({ on: true }), set({ brightness: 20 }), set({ brightness: 40 })]);
  await set({ on: false });
  assert.deepEqual(calls, ['/light/on', '/light/brightness=40', '/light/off']);
  assert.deepEqual(state, { on: false, brightness: 40 });
});

test('aircon: cool, heat, and off sent twice', async () => {
  const { calls, api } = recorder();
  const set = createAircon({ api, state: {}, ...fast });
  await set({ active: true });
  await Promise.all([set({ mode: 'heat' }), set({ active: true })]);
  await set({ active: false });
  await wait(40);
  assert.deepEqual(calls, ['/aircon/on', '/aircon/heat24', '/aircon/off', '/aircon/off']);
});

test('aircon: a repeat off is cancelled by a newer command', async () => {
  const { calls, api } = recorder();
  const set = createAircon({ api, state: { active: true, mode: 'cool' }, ...fast });
  await set({ active: false });
  await set({ active: true });
  await wait(40);
  assert.deepEqual(calls, ['/aircon/off', '/aircon/on']);
});

test('aircon: choosing a mode while off sends nothing', async () => {
  const { calls, api } = recorder(); const state = {};
  const set = createAircon({ api, state, ...fast });
  await set({ mode: 'heat' });
  await set({ mode: 'heat' });
  await wait(30);
  assert.deepEqual(calls, []);
  assert.equal(state.mode, 'heat');
});

test('a failure rejects and keeps the previous state', async () => {
  const state = { on: false };
  const set = createLight({ api: async () => { throw new Error('x'); }, state, ...fast });
  await assert.rejects(set({ on: true }));
  assert.equal(state.on, false);
});

test('api: sends one request at a time, treats 202 as failure, recovers', async () => {
  let running = 0; let max = 0; const seen = []; const statuses = [200, 202, 200];
  const api = createApi({ baseUrl: 'http://x', token: 't', fetchImpl: async (url, init) => {
    max = Math.max(max, ++running); seen.push([url, init.headers['X-Secret-Token'], init.body]);
    await wait(5); running--;
    return new Response('body', { status: statuses.shift() });
  } });
  const results = await Promise.allSettled([api('/a'), api('/b', 3), api('/c')]);
  assert.deepEqual(results.map((r) => r.status), ['fulfilled', 'rejected', 'fulfilled']);
  assert.equal(max, 1);
  assert.deepEqual(seen[1], ['http://x/b', 't', '{"value":3}']);
});
