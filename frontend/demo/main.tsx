import './catalogue';
import ReactDOM from 'react-dom/client';
import { flushSync } from 'react-dom';
import App from '../src/App';
import { t } from '../src/i18n';
import { startApplication } from '../src/bootstrap';
import { appPath } from '../src/paths';
import '../src/style.css';
import DemoBar from './DemoBar';
import { installApi } from './api';
import { createState } from './state';
import { restoredRoute } from './deepLink';

let storage: Storage | undefined;
try { storage = sessionStorage; } catch { /* The demo still works in memory. */ }
const state = createState(storage);
installApi(state, { appPath, t });
const route = restoredRoute(window.location.search, import.meta.env.BASE_URL, window.location.origin);
if (route) history.replaceState({}, '', route);
void startApplication(session => {
  flushSync(() => ReactDOM.createRoot(document.getElementById('demo-bar')!).render(<DemoBar state={state} />));
  return <App session={session} />;
});
