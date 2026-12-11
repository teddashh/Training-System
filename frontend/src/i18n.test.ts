import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import ts from 'typescript';
import * as resolution from './localeResolution.ts';

function setup(saved = 'en') {
  const storage = new Map([['training-language', saved]]);
  const document = { documentElement: { lang: '' }, title: '', cookie: '' };
  const compiled = ts.transpileModule(readFileSync(new URL('./i18n.tsx', import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const i18n: typeof import('./i18n') = runInNewContext(`(() => { const exports = {}; ${compiled}; return exports; })()`, {
    document, location: { protocol: 'https:' }, window: { addEventListener() {} },
    localStorage: { getItem: (key: string) => storage.get(key), setItem: (key: string, value: string) => storage.set(key, value) },
    require(name: string) {
      if (name === './localeResolution') return resolution;
      if (name === './brand') return { brand: { customized: false, organization: 'Training' } };
      if (['react', 'react/jsx-runtime', 'lucide-react'].includes(name)) return {};
      throw new Error('Unexpected dependency: ' + name);
    },
  });
  return { i18n, document, storage };
}

test('a fixed session language loads before changing persisted preference and document language', async () => {
  const { i18n, document, storage } = setup('zh-TW');
  let resolveSpanish!: (value: Record<string, string>) => void;
  const spanish = new Promise<Record<string, string>>(resolve => { resolveSpanish = resolve; });
  i18n.configureCatalogue({ en: async () => ({}), 'zh-TW': async () => ({}), es: () => spanish }, { en: {}, es: {}, 'zh-TW': {} });
  const loading = i18n.setInterfaceLanguages(['es']);
  assert.equal(storage.get('training-language'), 'zh-TW');
  assert.equal(document.documentElement.lang, '');
  resolveSpanish({ 'Hello {name}': 'Hola {name}' });
  await loading;
  assert.equal(i18n.t('Hello {name}', { name: 'Sam' }), 'Hola Sam');
  assert.equal(i18n.getLocale(), 'es');
  assert.equal(storage.get('training-language'), 'es');
  assert.equal(document.documentElement.lang, 'es');
  assert.match(document.cookie, /django_language=es/);
});

test('failed language downloads preserve the current text, preference and document language', async () => {
  const { i18n, document, storage } = setup();
  i18n.configureCatalogue({ en: async () => ({ Earlier: 'Current wording' }), 'zh-TW': async () => ({}), es: async () => { throw new Error('Offline'); } }, { en: {}, es: {}, 'zh-TW': {} });
  await i18n.setLocale('en');
  await assert.rejects(i18n.setLocale('es'), /Offline/);
  assert.equal(i18n.t('Earlier'), 'Current wording');
  assert.equal(i18n.t('Unchanged'), 'Unchanged');
  assert.equal(i18n.getLocale(), 'en');
  assert.equal(storage.get('training-language'), 'en');
  assert.equal(document.documentElement.lang, 'en');
});

test('a slower earlier language download cannot replace the latest selection', async () => {
  const { i18n, document } = setup();
  let resolveSpanish!: (value: Record<string, string>) => void;
  const spanish = new Promise<Record<string, string>>(resolve => { resolveSpanish = resolve; });
  i18n.configureCatalogue({ en: async () => ({}), es: () => spanish, 'zh-TW': async () => ({ Hello: '您好' }) }, { en: {}, es: {}, 'zh-TW': {} });
  const earlier = i18n.setLocale('es');
  await i18n.setLocale('zh-TW');
  resolveSpanish({ Hello: 'Hola' });
  await earlier;
  assert.equal(i18n.t('Hello'), '您好');
  assert.equal(document.documentElement.lang, 'zh-TW');
});

test('translations remain silent until the first catalogue arrives', async () => {
  const { i18n } = setup('es');
  i18n.configureCatalogue({ en: async () => ({}), es: async () => ({ 'Loading data…': 'Cargando datos…' }), 'zh-TW': async () => ({}) }, { en: {}, es: {}, 'zh-TW': {} });
  assert.equal(i18n.t('Loading data…'), '');
  const loading = i18n.setLocale('es');
  assert.equal(i18n.t('Loading data…'), '');
  await loading;
  assert.equal(i18n.t('Loading data…'), 'Cargando datos…');
});

test('overlapping catalogue requests remain protected from reload until every download settles', async () => {
  const { i18n } = setup();
  let rejectSpanish!: (reason: Error) => void;
  const spanish = new Promise<Record<string, string>>((_resolve, reject) => { rejectSpanish = reject; });
  i18n.configureCatalogue({ en: async () => ({}), es: () => spanish, 'zh-TW': async () => ({ Hello: '您好' }) }, { en: {}, es: {}, 'zh-TW': {} });
  assert.equal(i18n.isLanguageLoading(), false);
  const earlier = i18n.setLocale('es');
  assert.equal(i18n.isLanguageLoading(), true);
  await i18n.setLocale('zh-TW');
  assert.equal(i18n.isLanguageLoading(), true);
  rejectSpanish(new Error('Offline'));
  await earlier;
  assert.equal(i18n.isLanguageLoading(), false);
  assert.equal(i18n.t('Hello'), '您好');
});

test('a required-language failure is distinguishable from a session error and keeps the current translations', async () => {
  const { i18n, document, storage } = setup('es');
  i18n.configureCatalogue({ en: async () => { throw new Error('Failed to fetch dynamically imported module'); }, es: async () => ({ Hello: 'Hola' }), 'zh-TW': async () => ({}) }, { en: {}, es: {}, 'zh-TW': {} });
  await i18n.setLocale('es');
  await assert.rejects(i18n.setInterfaceLanguages(['en']), error => error instanceof i18n.LanguageDownloadError);
  assert.equal(i18n.isLanguageLoading(), false);
  assert.equal(i18n.t('Hello'), 'Hola');
  assert.equal(document.documentElement.lang, 'es');
  assert.equal(storage.get('training-language'), 'es');
});
