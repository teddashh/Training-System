import { StrictMode, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { api } from './api';
import { setDisplayTimeZone } from './datetime';
import { applySessionSettings, type SessionSettings } from './brand';
import { clearLanguageError, isLanguageLoading, setInterfaceLanguages, startupFailure, t, useLanguageError, useLocale } from './i18n';
import { ErrorBox, Modal, Spinner } from './ui';
import { routePath } from './paths';
import { shouldReloadPage } from './pageReload';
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
  setDisplayTimeZone(session.user?.time_zone);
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

// A tab opened before an update asks for files that no longer exist. Vite reports that before the failed
// import rejects, so a reload here replaces the error; where no reload follows, the import's caller shows it.
window.addEventListener('vite:preloadError', event => {
  try {
    const key = 'training-chunk-reload', now = Date.now();
    const previous = Number(sessionStorage.getItem(key));
    if (!shouldReloadPage({ languageLoading: isLanguageLoading(), route: routePath(), lastReload: previous, now })) return;
    sessionStorage.setItem(key, String(now));
  } catch { return; } // Without persistent throttling, surface the error instead of risking a loop.
  event.preventDefault();
  window.location.reload();
});

export async function startApplication(render: (session: Session) => ReactNode) {
  const root = createRoot(document.getElementById('root')!);
  root.render(<Spinner />);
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
