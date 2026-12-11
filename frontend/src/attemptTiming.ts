/** Anchor server timing to the monotonic clock, including a later reopened deadline. */
export function attemptDeadline(deadline: string | null, serverTime: string, requestedAt: number): number {
  return deadline === null ? Infinity : requestedAt + Date.parse(deadline) - Date.parse(serverTime);
}

/** Monotonic time that also counts time the device slept: performance.now() may stand still while the system is
 *  suspended, the server's clock does not. Each server answer can only move it forward; the wall clock is never read. */
export function awakeClock(monotonic: () => number = () => performance.now()) {
  let first: {server: number; at: number} | null = null, slept = 0;
  return {
    anchor(serverTime: string, requestedAt: number) {
      const server = Date.parse(serverTime);
      if (!Number.isFinite(server)) return;
      if (!first) first = {server, at: requestedAt};
      else slept = Math.max(slept, server - first.server - (requestedAt - first.at));
    },
    now: () => monotonic() + slept,
  };
}

export function remainingSeconds(deadline: number, now: number): number {
  return Number.isFinite(deadline) ? Math.max(0, Math.ceil((deadline - now) / 1000)) : 0;
}

/** The player counts down from 24 hours on (a timed exam allows at most 1,440 minutes); a later deadline reads as a date. */
export function isCountdownVisible(deadline: string | null, remaining: number): boolean {
  return deadline !== null && remaining <= 86400;
}
