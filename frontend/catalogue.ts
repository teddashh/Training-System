import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';
import { allLocales, type Locale } from './src/localeResolution.ts';

type Catalogue = Record<string, Record<Locale, string>>;
const prefix = 'virtual:training-language/';
// Recovery must remain readable even when the first language download fails.
const failureKeys = ['This page could not be loaded. Please try again.', 'Reload page'];

export function catalogue(demo = false): Plugin {
  const files = [new URL('../shared/locales/messages.json', import.meta.url),
    ...(demo ? [new URL('./demo/messages.json', import.meta.url)] : [])].map(file => fileURLToPath(file));
  function read(): Catalogue {
    return Object.assign({}, ...files.map(file => JSON.parse(readFileSync(file, 'utf8'))));
  }
  return {
    name: 'language-catalogue',
    resolveId(id) {
      if (id.startsWith(prefix)) return '\0' + id;
    },
    load(id) {
      if (!id.startsWith('\0' + prefix)) return;
      files.forEach(file => this.addWatchFile(file));
      const messages = read();
      const language = id.slice(prefix.length + 1);
      if (language === 'loader') {
        const failures = Object.fromEntries(allLocales.map(locale => [locale,
          Object.fromEntries(failureKeys.map(key => [key, messages[key][locale]]))]));
        return `export const failures = ${JSON.stringify(failures)};
          export const loaders = {${allLocales.map(locale => `${JSON.stringify(locale)}: () => import(${JSON.stringify(prefix + locale)}).then(module => module.default)`).join(',')}};`;
      }
      const locale = allLocales.find(value => value === language);
      if (!locale) return;
      return `export default ${JSON.stringify(Object.fromEntries(Object.entries(messages)
        .filter(([key, entry]) => locale !== 'en' || entry.en !== key)
        .map(([key, entry]) => [key, entry[locale]])))};`;
    },
    handleHotUpdate({ file, server }) {
      if (!files.includes(file)) return;
      for (const module of server.moduleGraph.idToModuleMap.values()) {
        if (module.id?.startsWith('\0' + prefix)) server.moduleGraph.invalidateModule(module);
      }
      server.ws.send({ type: 'full-reload' });
      return [];
    },
  };
}
