import './catalogue';
import ReactDOM from 'react-dom/client';
import { flushSync } from 'react-dom';
import { lazy, Suspense } from 'react';
import { Spinner } from '../src/ui';
import { setLocale, showLanguageError, t } from '../src/i18n';
import { startApplication } from '../src/bootstrap';
import { appPath, routePath } from '../src/paths';
import '../src/style.css';
import Showcase from './Showcase';
import DemoBar from './DemoBar';
import { installApi } from './api';
import { createState } from './state';
import { restoredRoute } from './deepLink';

const App = lazy(() => import('../src/App'));
let storage: Storage | undefined;
try { storage = sessionStorage; } catch { /* The demo still works in memory. */ }
const state = createState(storage);
window.demoLaunchContext = state.launchContext;
installApi(state, { appPath, t });
const route = restoredRoute(window.location.search, import.meta.env.BASE_URL, window.location.origin);
if (route) history.replaceState({}, '', route);
async function start() {
  const url = new URL(location.href);
  let preferred = url.searchParams.get('lang');
  if (preferred) {
    url.searchParams.delete('lang');
    history.replaceState({}, '', url);
  } else {
    try {
      if (!localStorage.getItem('training-language'))
        preferred = localStorage.getItem('tedh-project-lang') || navigator.language;
    } catch { /* Language selection also works without persistent storage. */ }
  }
  if (preferred) {
    const language = preferred.split('-')[0].toLowerCase();
    if (['zh', 'en', 'es'].includes(language))
      await setLocale(language === 'zh' ? 'zh-TW' : language === 'es' ? 'es' : 'en').catch(showLanguageError);
  }
  await startApplication(session => {
    const gallery = !!session.user && ['/', '/index.html'].includes(routePath());
    flushSync(() => ReactDOM.createRoot(document.getElementById('demo-bar')!).render(<DemoBar state={state} gallery={gallery} />));
    return gallery ? <Showcase state={state} /> : <Suspense fallback={<Spinner />}><App session={session} /></Suspense>;
  });
}
void start();
