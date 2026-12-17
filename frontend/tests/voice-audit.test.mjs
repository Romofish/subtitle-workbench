// node --experimental-strip-types --test tests/voice-audit.test.mjs
import assert from 'node:assert/strict';
import test from 'node:test';
import { auditPages } from '../src/voice-audit.ts';

const first = {
  document_revision: 7, library_revision: 'a', total: 2, next_offset: 1,
  rows: [{sid: 'first', status: 'conflict'}],
};
const last = {...first, next_offset: null, rows: [{sid: 'last', status: 'timing'}]};

test('uses a consistent project and library until the end, without sending same-media options', async () => {
  const requests = [];
  const pages = await Array.fromAsync(auditPages(7, new AbortController().signal, async cursor => {
    requests.push(cursor);
    return cursor.offset === 0 ? first : last;
  }));
  assert.deepEqual(requests, [{offset: 0}, {offset: 1, document_revision: 7, library_revision: 'a'}]);
  assert.deepEqual(pages, [first, last]);
});

test('rejects a stale initial document or newer library during the run', async () => {
  await assert.rejects(Array.fromAsync(auditPages(6, new AbortController().signal, async () => first)), /已更新/);
  const changed = async ({offset}) => offset ? {...last, library_revision: 'b'} : first;
  await assert.rejects(Array.fromAsync(auditPages(7, new AbortController().signal, changed)), /已更新/);
});

test('stopping during a request discards that response and prevents the next page', async () => {
  const control = new AbortController();
  const calls = [];
  const pages = await Array.fromAsync(auditPages(7, control.signal, async cursor => {
    calls.push(cursor);
    control.abort();
    return first;
  }));
  assert.deepEqual(calls, [{offset: 0}]);
  assert.deepEqual(pages, []);
});

test('accepts zero cues, rejects non-advancing, skipped or truncated pages', async () => {
  const signal = new AbortController().signal;
  const empty = {...first, total: 0, rows: [], next_offset: null};
  assert.deepEqual(await Array.fromAsync(auditPages(7, signal, async () => empty)), [empty]);
  for (const next_offset of [0, 2, null]) {
    const read = async () => ({...first, next_offset});
    await assert.rejects(Array.fromAsync(auditPages(7, signal, read)), /进度异常/);
  }
});
