// `now` must be monotonic and keep counting in a background tab and while the device sleeps (the player passes
// awakeClock().now): changing the computer's clock never signs anybody out. Polling never counts as input.
export function quizInactivity(countdown: (seconds: number | null) => void, expire: () => void, now: () => number = () => performance.now()) {
  let last = now(), ended = false;
  const tick = () => {
    if (ended) return;
    const elapsed = now() - last;
    if (elapsed >= 300_000) { ended = true; countdown(null); expire(); }
    else countdown(elapsed >= 240_000 ? Math.ceil((300_000 - elapsed) / 1000) : null);
  };
  const timer = setInterval(tick, 1000);
  return {
    input() { if (!ended) { last = now(); countdown(null); } },
    stop() { ended = true; clearInterval(timer); },
  };
}
