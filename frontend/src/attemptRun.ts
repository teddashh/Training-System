// A capability for this sitting only. Never persist this map or put runs in links.
const runs = new Map<string, string>();
export const runEndedEvent = 'training-run-ended';
export function setAttemptRun(id: string, run: string) { runs.clear(); runs.set(id, run); }
export function attemptRunHeaders(id: string): Record<string, string> {
  const run = runs.get(id);
  return run ? {'X-Attempt-Run': run} : {};
}
export function clearAttemptRun(id?: string) { if (id) runs.delete(id); else runs.clear(); }
export function leaveAttemptAddress(path: string) {
  const id = /^\/attempt\/([^/?#]+)/.exec(path)?.[1];
  for (const key of runs.keys()) if (key !== id) runs.delete(key);
}
// Deferred release distinguishes a real unmount from StrictMode's setup/cleanup/setup.
const leases = new Map<string, object>();
export function retainAttemptRun(id: string) {
  const lease = {};
  leases.set(id, lease);
  return () => queueMicrotask(() => {
    if (leases.get(id) === lease) { leases.delete(id); clearAttemptRun(id); }
  });
}
export function installRunPageLifecycle(target: Window) {
  const end = () => { clearAttemptRun(); target.dispatchEvent(new Event(runEndedEvent)); };
  const show = (event: PageTransitionEvent) => { if (event.persisted) end(); };
  target.addEventListener('pagehide', end);
  target.addEventListener('pageshow', show);
  return () => { target.removeEventListener('pagehide', end); target.removeEventListener('pageshow', show); };
}
