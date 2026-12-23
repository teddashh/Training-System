import {pdfjsAssets} from './pdfjsAssets';
import { finalBundle } from './demo/showcase/finalBundle';
import finals from './demo/showcase/finals.json';
import messages from './demo/messages.json';
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { cases } from './demo/showcase/cases';
import { defineConfig, transformWithEsbuild } from 'vite';
import react from '@vitejs/plugin-react';
import { catalogue } from './catalogue';

export default defineConfig(async () => {
  // Set before loading the shared resolver, regardless of the caller's brand selection.
  process.env.BRAND = 'default';
  const { brandAlias, brandHtml } = await import('../shared/brand/build');
  const base = process.env.DEMO_BASE || '/Training-System/demo/';
  if (!base.startsWith('/') || !base.endsWith('/') || base.startsWith('//')) throw new Error('DEMO_BASE must be an absolute path ending in /.');
  return {
    root: fileURLToPath(new URL('./demo/', import.meta.url)),
    envDir: fileURLToPath(new URL('./demo/', import.meta.url)),
    publicDir: fileURLToPath(new URL('./public/', import.meta.url)),
    base,
    define: { 'import.meta.env.STATIC_DEMO': 'true' },
    resolve: { alias: brandAlias },
    plugins: [brandHtml, catalogue(true), react(), pdfjsAssets(), {
      name: 'demo-sco-packages',
      async writeBundle({dir}: {dir?: string}) {
        if (!dir) throw new Error('Missing demo output directory');
        const path = fileURLToPath(new URL('./demo/showcase/player.ts', import.meta.url));
        const player = await transformWithEsbuild(readFileSync(path, 'utf8'), path, {
          format: 'iife', globalName: 'Scenario', target: 'es2020', sourcemap: false,
        });
        const script = fileURLToPath(new URL('../scripts/build_showcase.py', import.meta.url));
        execFileSync('python3', [script, join(dir, 'courses')], { input: JSON.stringify({ player: player.code, cases }) });
        // Instructor samples are public, but never included in the learner's SCO.
        for (const {slug} of cases) {
          const paper = finals[('demo-' + slug) as keyof typeof finals];
          for (const locale of ['en','zh-TW','es'] as const) {
            const bundle = finalBundle(paper, key => {
              const text = messages[key as keyof typeof messages]?.[locale];
              if (!text) throw new Error('Missing exam translation for ' + slug + ' / ' + locale);
              return text;
            });
            writeFileSync(join(dir, 'courses', slug + '-' + locale + '.exam.json'), JSON.stringify(bundle, null, 2) + '\n');
          }
        }
      },
    }, {
      name: 'demo-redirect',
      generateBundle() { this.emitFile({ type: 'asset', fileName: 'redirect.js', source: readFileSync(new URL('./demo/redirect.js', import.meta.url), 'utf8') }); },
    }],
    build: {
      outDir: fileURLToPath(new URL('./dist-demo/', import.meta.url)), emptyOutDir: true,
      rollupOptions: { input: { index: fileURLToPath(new URL('./demo/index.html', import.meta.url)), scorm: fileURLToPath(new URL('./demo/scorm.html', import.meta.url)) } },
    },
  };
});
