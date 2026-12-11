/// <reference types="vite/client" />

declare module 'virtual:training-language/loader' {
  export const loaders: Record<import('./localeResolution').Locale, () => Promise<Record<string, string>>>;
  export const failures: Record<import('./localeResolution').Locale, Record<string, string>>;
}
