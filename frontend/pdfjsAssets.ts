import {cpSync, createReadStream, existsSync, mkdirSync} from 'node:fs';
import {resolve, dirname} from 'node:path';
import {fileURLToPath} from 'node:url';
import type {Plugin} from 'vite';

/** The viewer uses the same asset paths in development, production and the demo. */
export function pdfjsAssets(): Plugin {
  const source = fileURLToPath(new URL('./node_modules/pdfjs-dist/', import.meta.url));
  const folders = ['cmaps', 'standard_fonts', 'wasm'];
  let outDir = '', base = '/';
  return {
    name: 'pdfjs-assets',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
      base = config.base;
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const pathname = decodeURIComponent((req.url || '').split('?')[0]);
        const prefix = base + 'pdfjs/';
        if (!pathname.startsWith(prefix)) return next();
        const relative = pathname.slice(prefix.length), file = resolve(source, relative);
        if (!folders.includes(relative.split('/')[0]) || !file.startsWith(source) || !existsSync(file)) return next();
        const mime = file.endsWith('.wasm') ? 'application/wasm'
          : /\.m?js$/.test(file) ? 'text/javascript' : 'application/octet-stream';
        res.setHeader('Content-Type', mime);
        const stream = createReadStream(file);
        stream.on('error', next);
        stream.pipe(res);
      });
    },
    closeBundle() {
      for (const folder of folders) {
        const dest = resolve(outDir, 'pdfjs', folder);
        mkdirSync(dirname(dest), {recursive: true});
        cpSync(resolve(source, folder), dest, {recursive: true});
      }
    },
  };
}
