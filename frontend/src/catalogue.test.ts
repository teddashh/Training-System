import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { build } from 'vite';
import { catalogue } from '../catalogue.ts';
import { allLocales, type Locale } from './localeResolution.ts';

const shared: Record<string, Record<Locale, string>> = JSON.parse(readFileSync(new URL('../../shared/locales/messages.json', import.meta.url), 'utf8'));
const demo: typeof shared = JSON.parse(readFileSync(new URL('../demo/messages.json', import.meta.url), 'utf8'));

for (const includeDemo of [false, true]) {
  for (const locale of allLocales) {
    test(`${includeDemo ? 'demo' : 'platform'} ${locale} download preserves every translation and omits English identities`, async () => {
      const result = await build({
        configFile: false, plugins: [catalogue(includeDemo)], logLevel: 'silent',
        build: { write: false, minify: false, rollupOptions: { input: `virtual:training-language/${locale}`,
          preserveEntrySignatures: 'strict' } },
      });
      assert.ok(!Array.isArray(result) && 'output' in result);
      const entry = result.output.find(chunk => chunk.type === 'chunk' && chunk.isEntry);
      assert.ok(entry?.type === 'chunk');
      const { default: messages } = await import('data:text/javascript;base64,' + Buffer.from(entry.code).toString('base64'));
      const source = includeDemo ? { ...shared, ...demo } : shared;
      assert.deepEqual(messages, Object.fromEntries(Object.entries(source)
        .filter(([key, value]) => locale !== 'en' || value.en !== key)
        .map(([key, value]) => [key, value[locale]])));
    });
  }
}
