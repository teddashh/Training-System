import {request} from './api';
import {getLocale, t} from './i18n';
import {MATERIAL_VIEW_CHECK_INTERVAL_MS, MATERIAL_VIEW_CHECK_TIMEOUT_MS, materialViewDecision, type ViewCheckAnswer} from './materialViewStatus';

export const materialViewerHeaders = () => ({'X-Material-Viewer': '1', 'Accept-Language': getLocale() === 'zh-TW' ? 'zh-hant' : getLocale()});

/** Shared PDF/video lifecycle. A refusal clears content before reading its error body. */
export function materialViewChecks(url: string | undefined, callbacks: {
  remove: (message: string) => void; message: (message: string) => void; unavailable: () => void;
}) {
  let active = true, removed = false, failures = 0;
  let checking: AbortController | undefined, timeout: ReturnType<typeof setTimeout> | undefined;
  let interval: ReturnType<typeof setInterval> | undefined;
  function stop() {
    clearInterval(interval);
    window.removeEventListener('focus', recheck);
    window.removeEventListener('online', recheck);
    document.removeEventListener('visibilitychange', visible);
  }
  function remove(message: string) {
    removed = true;
    stop();
    callbacks.remove(message);
    callbacks.unavailable();
  }
  async function check(initial = false): Promise<ViewCheckAnswer> {
    if (!active || removed || checking) return 'unanswered';
    checking = new AbortController();
    timeout = setTimeout(() => checking?.abort(), MATERIAL_VIEW_CHECK_TIMEOUT_MS);
    let answer: ViewCheckAnswer = 'unanswered';
    try {
      if (url) {
        const response = await request(url, {credentials: 'same-origin', cache: 'no-store', signal: checking.signal, headers: materialViewerHeaders()});
        if (response.status === 204) answer = 'confirmed';
        else if ([401, 403, 404].includes(response.status)) {
          answer = 'refused';
          if (active) remove(t(materialViewDecision('refused', failures).message));
          try {
            const body = await response.json();
            if (active && typeof body.detail === 'string' && body.detail) callbacks.message(body.detail);
          } catch { /* The refusal still applies without a readable body. */ }
          return answer;
        }
      }
    } catch { /* Timeouts and interrupted responses are unanswered checks. */ }
    finally { clearTimeout(timeout); checking = undefined; }
    if (!active || removed) return answer;
    const decision = materialViewDecision(answer, initial ? 1 : failures);
    failures = decision.failures;
    if (decision.remove) remove(t(decision.message));
    return answer;
  }
  function recheck() { if (url) void check(); }
  function visible() { if (document.visibilityState === 'visible') recheck(); }
  return {
    check,
    start() {
      if (!active || removed || !url || interval) return;
      interval = setInterval(recheck, MATERIAL_VIEW_CHECK_INTERVAL_MS);
      window.addEventListener('focus', recheck);
      window.addEventListener('online', recheck);
      document.addEventListener('visibilitychange', visible);
    },
    dispose() { active = false; checking?.abort(); clearTimeout(timeout); stop(); },
  };
}
