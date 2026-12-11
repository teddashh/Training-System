import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import ts from 'typescript';
import {readBody} from './responseBody.ts';

// Load the actual API module without its browser/i18n dependencies; this helper uses none of them.
const exports = {} as typeof import('./api.ts');
runInNewContext(ts.transpileModule(readFileSync(new URL('./api.ts', import.meta.url), 'utf8'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
}).outputText, {exports, require: () => ({})});
const {apiErrorMessage} = exports;

test('API errors read a string detail, arrays and field entries in their existing order', () => {
  assert.equal(apiErrorMessage({detail: 'Permission denied.', code: 'denied'}), 'Permission denied.');
  assert.equal(apiErrorMessage(['Upload an MP4 file up to 2 GB.', 'There is not enough storage for this file.']), 'Upload an MP4 file up to 2 GB.; There is not enough storage for this file.');
  assert.equal(apiErrorMessage({title: ['Required.', 'Too long.'], count: 7, reason: {code: 'invalid'}, label: 'Invalid.'}), 'title: Required.; Too long.; count: 7; reason: {"code":"invalid"}; label: "Invalid."');
});
test('an unreadable or empty error body has no message', async () => {
  const body = await readBody(new Response('<html>Bad gateway</html>'), () => new Error('Lost'));
  for (const value of [body, undefined, null, '', '<html>Bad gateway</html>', 42, true, {}, [], {detail: ''}]) {
    assert.equal(apiErrorMessage(value), '');
  }
});
