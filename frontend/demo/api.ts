import type Curriculum from '../../shared/curriculum/TW.json';
import { catalogue } from './showcase/library.ts';
import { chapterTemplate } from '../src/nativeLessons.ts';
import { createRouter, notAvailable } from './router.ts';
import type { DemoState } from './state.ts';
import { fileNameFrom } from '../src/fileName.ts';

export const unavailableEvent = 'training-demo-unavailable';
/** Kept independent of React so Request objects, bodies and pass-through can be tested without a server. */
export function demoFetch(original: typeof fetch, route: ReturnType<typeof createRouter>, location: string, prefix: string, curriculum?: Partial<Record<'TW'|'US',typeof Curriculum>>): typeof fetch {
  return async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), location);
    if (url.origin !== new URL(location).origin || !url.pathname.startsWith(prefix)) return original(input, init);
    const request = new Request(input instanceof Request ? input : url, init);
    if (request.signal.aborted) throw new DOMException('Aborted', 'AbortError');
    let body: Record<string, unknown> = {};
    if (!['GET', 'HEAD'].includes(request.method)) {
      if (request.headers.get('Content-Type')?.includes('application/json')) body = await request.json();
      else if (request.headers.get('Content-Type')?.includes('multipart/form-data')) body = Object.fromEntries(await request.formData());
    }
    const path = url.pathname.slice(prefix.length);
    // Keep the two full instructor packs off the learner's initial download.
    // Check cancellation again before a delayed POST can install anything.
    if (curriculum && path === 'settings/curriculum/') {
      const country = request.method === 'GET' ? url.searchParams.get('country') : body.country;
      if (country === 'TW') curriculum.TW ??= (await import('../../shared/curriculum/TW.json', {with:{type:'json'}})).default;
      if (country === 'US') curriculum.US ??= (await import('../../shared/curriculum/US.json', {with:{type:'json'}})).default;
    }
    request.signal.throwIfAborted();
    // downloadFile receives a localized normal API error, never a fake successful download.
    return route(request.method, path, url.searchParams, body, request.headers);
  };
}
export function blockedLink(link: Pick<HTMLAnchorElement, 'href' | 'hasAttribute'>, location: string, apiPrefix: string, studioPrefix: string) {
  if (link.href === chapterTemplate) return false;
  const url = new URL(link.href, location);
  if (link.hasAttribute('download')) {
    const base = new URL('../courses/', new URL(apiPrefix, location));
    return !catalogue.some(item => Object.keys(item.title).some(lang =>
      url.href === base.href + item.slug + '-' + lang + '.exam.json'));
  }
  return url.origin === new URL(location).origin && (url.pathname.startsWith(apiPrefix) || url.pathname.startsWith(studioPrefix));
}
export function installApi(state: DemoState, { appPath, t }: { appPath: (path: string) => string; t: (key: string) => string }) {
  const curriculum = {};
  const route = createRouter(state, { curriculum, appPath, t, origin: window.location.origin });
  const prefix = appPath('/api/');
  window.fetch = demoFetch(window.fetch.bind(window), route, window.location.href, prefix, curriculum);
  const unavailable = () => window.dispatchEvent(new CustomEvent(unavailableEvent, { detail: t(notAvailable) }));
  const blocked = (link: HTMLAnchorElement) => blockedLink(link, window.location.href, prefix, appPath('/studio/'));
  const nativeClick=HTMLAnchorElement.prototype.click;
  async function downloadAttachment(href:string) {
    try {
      const response=await window.fetch(href);if(!response.ok)throw new Error('unavailable');
      const blobUrl=URL.createObjectURL(await response.blob()),anchor=document.createElement('a');
      anchor.href=blobUrl;anchor.download=fileNameFrom(response.headers.get('Content-Disposition'),'material.pdf');nativeClick.call(anchor);
      setTimeout(()=>URL.revokeObjectURL(blobUrl),60000);
    }catch{unavailable();}
  }
  const intercept = (event: MouseEvent) => {
    const link = event.target instanceof Element ? event.target.closest('a') : null;
    if(link){const target=new URL(link.href,window.location.href);
      if(target.origin===window.location.origin&&target.pathname.startsWith(prefix)&&
          (/\/materials\/\d+\/download\/$/.test(target.pathname) ||
           (/\/courses\/\d+\/(?:grades|lessons\/\d+\/statistics)\/$/.test(target.pathname) && target.searchParams.get('csv') === '1'))){
        event.preventDefault();event.stopImmediatePropagation();void downloadAttachment(link.href);return;
      }
    }
    if (link && blocked(link)) { event.preventDefault(); event.stopImmediatePropagation(); unavailable(); }
  };
  document.addEventListener('click', intercept, true);
  document.addEventListener('auxclick', intercept, true);
  // Calendar downloads use a detached anchor; capture listeners cannot see its click.
  const click = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () { if (blocked(this)) unavailable(); else click.call(this); };
}
