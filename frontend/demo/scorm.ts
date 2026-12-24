import './catalogue';
import { getLocale, setLocale, startupFailure } from '../src/i18n';
import { appPath } from '../src/paths';
import runtime from '../../backend/training/scorm_runtime.js?url';
import { cases } from './showcase/cases';
import { play, type Scorm } from './showcase/player';
import './showcase/player.css';
import type { DemoState } from './state';

declare global { interface Window { API_1484_11: Scorm; demoLaunchContext: DemoState['launchContext'] } }

async function launch() {
  await setLocale(getLocale());
  const params = new URLSearchParams(location.hash.slice(1));
  const packageId = params.get('package');
  const nonce = params.get('nonce');
  if (!packageId || !nonce || parent === window) throw new Error('Invalid player session');
  // Use the exact runtime shipped by the content server, including its flush and acknowledgement protocol.
  const cmi = parent.demoLaunchContext(packageId, nonce);
  const course = cases.find(c => 'demo-' + c.slug === cmi?.['cmi.launch_data']);
  if (!cmi || !course) throw new Error('Expired player session');
  Object.assign(window, { CONFIG: { nonce, origin: location.origin, version: '2004', cmi } });
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement('script');
    script.src = runtime;
    script.onload = () => resolve();
    script.onerror = reject;
    document.head.append(script);
  });
  play(window.API_1484_11, course, getLocale(), appPath('/covers/' + course.cover + '.svg'), Number(params.get('lesson')));
}

void launch().catch(() => {
  const root = document.getElementById('lesson')!;
  const error = document.createElement('div');
  error.className = 'warning';
  error.setAttribute('role', 'alert');
  error.textContent = startupFailure('This page could not be loaded. Please try again.');
  const reload = document.createElement('button');
  reload.type = 'button';
  reload.textContent = startupFailure('Reload page');
  reload.onclick = () => window.location.reload();
  root.replaceChildren(error, reload);
});
