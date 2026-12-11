import {apiErrorMessage, request} from './api';
import {getLocale} from './i18n';
import type {Material} from './types';
import type {VideoFile, VideoUploadRequests} from './materialVideoUpload';

export async function checkVideoPlayable(file: VideoFile, signal: AbortSignal): Promise<boolean> {
  if (signal.aborted) throw new Error('Aborted');
  const header = new Uint8Array(await file.slice(4, 8).arrayBuffer());
  if (signal.aborted) throw new Error('Aborted');
  if (header.length !== 4 || header[0] !== 102 || header[1] !== 116 || header[2] !== 121 || header[3] !== 112) return false;
  return new Promise((resolve, reject) => {
    const video = document.createElement('video'), url = URL.createObjectURL(file as File);
    const done = (playable: boolean) => { cleanup(); resolve(playable); };
    const abort = () => { cleanup(); reject(new Error('Aborted')); };
    const timeout = setTimeout(() => done(true), 15_000);
    function cleanup() {
      clearTimeout(timeout); signal.removeEventListener('abort', abort);
      video.onloadedmetadata = video.onerror = null;
      video.removeAttribute('src'); video.load(); URL.revokeObjectURL(url);
    }
    signal.addEventListener('abort', abort, {once: true});
    video.onloadedmetadata = () => done(video.videoWidth > 0);
    video.onerror = () => done(false);
    video.preload = 'metadata'; video.src = url;
    if (signal.aborted) abort();
  });
}

export function materialVideoRequests(base: string): VideoUploadRequests<Material> {
  async function send(path: string, method: string, data?: unknown, signal?: AbortSignal, keepalive = false, timeoutMs = 60_000) {
    const controller = new AbortController();
    const abort = () => controller.abort();
    const timeout = setTimeout(abort, timeoutMs);
    signal?.addEventListener('abort', abort, {once: true});
    if (signal?.aborted) abort();
    try {
      const csrf = document.cookie.split('; ').find(value => /^(?:__Host-)?training_csrf=/.test(value))?.split('=')[1] || '';
      const form = data instanceof FormData;
      const response = await request(base + path, {
        method, credentials: 'same-origin', keepalive,
        signal: controller.signal,
        headers: {'Accept-Language': getLocale() === 'zh-TW' ? 'zh-hant' : getLocale(),
          ...(method !== 'GET' ? {'X-CSRFToken': decodeURIComponent(csrf)} : {}),
          ...(!form && data !== undefined ? {'Content-Type': 'application/json'} : {})},
        body: data === undefined ? undefined : form ? data : JSON.stringify(data),
      });
      // A truncated body is an unanswered request, never a successful empty one.
      const body = response.status === 204 ? {} : await response.json().catch(error => { if (response.ok) throw error; return {}; });
      // A 409 carries the offset to continue from, not a sentence.
      return {status: response.status, body, ...(!response.ok && response.status !== 409 ? {message: apiErrorMessage(body)} : {}), retryAfter: response.headers.get('Retry-After')};
    } finally {
      clearTimeout(timeout);
      signal?.removeEventListener('abort', abort);
    }
  }
  return {
    playable: checkVideoPlayable,
    async list(signal) {
      const reply = await send('', 'GET', undefined, signal);
      if (reply.status !== 200 || !Array.isArray(reply.body)) throw new Error('List unavailable');
      return reply.body;
    },
    start: (file, signal) => send('uploads/', 'POST', {filename: file.name, size: file.size}, signal),
    part(upload, offset, part, signal) {
      const data = new FormData(); data.append('upload', upload); data.append('offset', String(offset)); data.append('part', part, 'part');
      return send('uploads/part/', 'POST', data, signal, false, 600_000);
    },
    finish: (upload, fields, signal) => send('', 'POST', {...fields, upload}, signal),
    cancel: upload => send('uploads/', 'DELETE', {upload}, undefined, true, 15_000),
    wait: (milliseconds, signal) => new Promise((resolve, reject) => {
      const abort = () => { clearTimeout(timer); reject(new Error('Aborted')); };
      const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, milliseconds);
      signal.addEventListener('abort', abort, {once: true});
      if (signal.aborted) abort();
    }),
  };
}
