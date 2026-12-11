import { StrictMode, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { api } from './api';
import { applySessionSettings, type SessionSettings } from './brand';
import { clearLanguageError, setInterfaceLanguages, startupFailure, t, useLanguageError, useLocale } from './i18n';
import { ErrorBox, Modal } from './ui';
import { routePath } from './paths';
import type { User } from './types';

export type Session = SessionSettings & {
  user: User | null;
  entra_enabled: boolean;
  demo_mode?: boolean;
  languages: string[];
};

export async function loadSession() {
  const session = await api<Session>('auth/session/');
  applySessionSettings(session);
  await setInterfaceLanguages(session.languages);
  return session;
}

function LanguageLoadError() {
  useLocale();
  const failed = useLanguageError();
  return failed && <Modal title={t('Interface language')} onClose={clearLanguageError}>
    <div className="modal-form"><ErrorBox message={t('This page could not be loaded. Please try again.')} />
      <button type="button" className="btn" onClick={() => window.location.reload()}>{t('Reload page')}</button>
    </div>
  </Modal>;
}

// A tab opened before an update asks for files that no longer exist: reload once, never during an exam.
window.addEventListener('vite:preloadError', event => {
  if (routePath().startsWith('/attempt/')) return;
  try {
    const key = 'training-chunk-reload', now = Date.now();
    const previous = Number(sessionStorage.getItem(key));
    if (previous && now - previous < 5 * 60 * 1000) return;
    sessionStorage.setItem(key, String(now));
  } catch { return; } // Without persistent throttling, surface the error instead of risking a loop.
  event.preventDefault();
  window.location.reload();
});

export async function startApplication(render: (session: Session) => ReactNode) {
  const root = createRoot(document.getElementById('root')!);
  try {
    const session = await loadSession();
    root.render(<StrictMode>{render(session)}<LanguageLoadError /></StrictMode>);
  } catch {
    root.render(<div className="connection-error">
      <ErrorBox message={startupFailure('This page could not be loaded. Please try again.')} />
      <button type="button" className="btn" onClick={() => window.location.reload()}>{startupFailure('Reload page')}</button>
    </div>);
  }
}
