import { useSyncExternalStore } from "react";
import { Languages } from "lucide-react";

import { brand } from "./brand";
import { allowedLocales, resolveLocale, allLocales, type Locale } from "./localeResolution";
export type { Locale } from "./localeResolution";
let allowed = allLocales;
type Messages = Record<string, string>;
let loaders: Record<Locale, () => Promise<Messages>>;
let failures: Record<Locale, Messages>;
let messages: Messages | null = null;
let requestId = 0;
let pendingLoads = 0;
let languageError = false;
export class LanguageDownloadError extends Error {}
export const isLanguageLoading = () => pendingLoads > 0;
export function showLanguageError() {
  languageError = true;
  listeners.forEach(listener => listener());
}
export function configureCatalogue(nextLoaders: typeof loaders, nextFailures: typeof failures) {
  loaders = nextLoaders;
  failures = nextFailures;
}
export const locales: { value: Locale; label: string }[] = [
  { value: "en", label: "English" },
  { value: "zh-TW", label: "繁體中文" },
  { value: "es", label: "Español" },
];
const valid = (value: string | null): value is Locale =>
  locales.some((l) => l.value === value);
const storageKey = "training-language";
let locale: Locale = "en";
try {
  const saved = localStorage.getItem(storageKey);
  if (valid(saved)) locale = saved;
} catch {
  /* Private browsers can restrict persistent storage. */
}
const listeners = new Set<() => void>();
let requestedLocale = locale;
export const getLocale = () => locale;
export const startupFailure = (key: string) => failures[requestedLocale][key];
export const clearLanguageError = () => {
  languageError = false;
  listeners.forEach(listener => listener());
};
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};
export const useLocale = () =>
  useSyncExternalStore(subscribe, getLocale, getLocale);
export const useLanguageError = () => useSyncExternalStore(subscribe, () => languageError, () => false);
export function t(key: string, values: Record<string, string | number> = {}) {
  if (messages === null) return "";
  const template = messages[key] ?? key;
  return template.replace(/\{(\w+)\}/g, (match, name) =>
    Object.hasOwn(values, name) ? String(values[name]) : match,
  );
}
export function countLabel(count: number, oneKey: string, otherKey: string) {
  return t(count === 1 ? oneKey : otherKey, {count});
}
export function attemptCount(count: number) {
  return t(count === 1 ? "{count} attempt" : "{count} attempts", { count });
}

function applyDocumentLocale() {
  document.documentElement.lang = locale;
  document.title = brand.customized ? brand.title : t("{organization} · Enterprise learning platform", { organization: brand.organization });
  document.cookie = `django_language=${locale === "zh-TW" ? "zh-hant" : locale}; Path=/; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
}
async function loadLocale(next: Locale, nextAllowed: Locale[]) {
  const request = ++requestId;
  const resolved = resolveLocale(next, nextAllowed);
  requestedLocale = resolved;
  let loaded: Messages;
  pendingLoads++;
  try {
    loaded = await loaders[resolved]();
  } catch (error) {
    if (request !== requestId) return;
    throw new LanguageDownloadError(error instanceof Error ? error.message : String(error), { cause: error });
  } finally {
    pendingLoads--;
  }
  if (request !== requestId) return;
  messages = loaded;
  allowed = nextAllowed;
  locale = resolved;
  languageError = false;
  try {
    localStorage.setItem(storageKey, locale);
  } catch {
    /* Keep the in-memory preference. */
  }
  applyDocumentLocale();
  listeners.forEach((listener) => listener());
}
export const setLocale = (next: Locale) => loadLocale(next, allowed);
function changeLocale(next: Locale) {
  void setLocale(next).catch(showLanguageError);
}
window.addEventListener("storage", (event) => {
  if (event.key === storageKey && valid(event.newValue))
    changeLocale(event.newValue);
});
export function setInterfaceLanguages(value: unknown) {
  return loadLocale(locale, allowedLocales(value));
}
export function LanguagePicker() {
  const language = useLocale();
  if (allowed.length < 2) return null;
  return (
    <label className="language-picker">
      <Languages size={17} aria-hidden="true" />
      <select
        aria-label={t("Interface language")}
        value={language}
        onChange={(e) => { if (valid(e.target.value)) changeLocale(e.target.value); }}
      >
        {allowed.map(code => locales.find(l => l.value === code)!).map((l) => (
          <option key={l.value} value={l.value}>
            {l.label}
          </option>
        ))}
      </select>
    </label>
  );
}
