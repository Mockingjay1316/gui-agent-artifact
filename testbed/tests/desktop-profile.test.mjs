// Run with Node in rtc-harness, mounted beside config/desktop.mjs.
import assert from 'node:assert/strict';
import test from 'node:test';
import { desktopDefinition, desktopTools } from './desktop.mjs';

const spec = name => desktopTools.find(tool => tool.rawName === name);
function original(execute) {
  return { name: 'unused', parameters: { properties: { scope: {}, delivery_mode: {} } }, execute };
}

test('desktop actions reject window targeting before dispatch and forward cancellation identity', async () => {
  const calls = [];
  const exec = { signal: new AbortController().signal };
  const tool = desktopDefinition(original(async (args, context) => { calls.push({ args, context }); return { content: [] }; }), spec('click'));
  for (const args of [{ x: 10, y: 20, pid: 100 }, { x: 10, y: 20, scope: 'window' }, { x: 1920, y: 20 }, { x: 10 }]) {
    await assert.rejects(tool.execute(args, exec));
  }
  assert.equal(calls.length, 0);
  await tool.execute({ x: 10, y: 20 }, exec);
  assert.deepEqual(calls[0].args, { x: 10, y: 20, session: 'rtc-desktop', scope: 'desktop', delivery_mode: 'foreground' });
  assert.equal(calls[0].context, exec);
});

test('screenshot presentation preserves image references and canonical evidence, but removes driver routing advice', async () => {
  const image = { type: 'image', source: { type: 'file', file_id: 'image-fixture' } };
  const result = { isError: false, value: { content: [{ type: 'text', text: 'get_window_state(pid=123)' }] },
    content: [{ type: 'text', text: 'Visible windows; use get_window_state' }, image] };
  let called;
  const upstream = { parameters: { properties: {} }, execute: async args => { called = args; return result.value; } };
  const tool = desktopDefinition(upstream, spec('get_desktop_state'));
  assert.equal(await tool.execute({}, {}), result.value);
  assert.deepEqual(called, { session: 'rtc-desktop', max_image_dimension: 0 });
  const shown = tool.finalizeContent({}, result);
  assert.equal(shown[1], image);
  assert.doesNotMatch(JSON.stringify(shown), /get_window_state|pid=/);
  assert.match(JSON.stringify(result.value), /get_window_state/);
  assert.equal(tool.finalizeContent({}, { isError: true, content: [] }), undefined);
  assert.equal(tool.finalizeContent({}, { isError: false, content: [{ type: 'text', text: 'image rejected' }] }), undefined);
});

test('driver failures propagate without retry or fabricated success', async () => {
  let count = 0;
  const failure = new Error('driver disconnected');
  const tool = desktopDefinition(original(async () => { count++; throw failure; }), spec('type_text'));
  await assert.rejects(tool.execute({ text: 'hello' }, {}), error => error === failure);
  assert.equal(count, 1);
});
