import { examStyle } from "./examStyle";
import { attemptDeadline, awakeClock, remainingSeconds } from "./attemptTiming";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { t } from "./i18n";
import { sameAnswers } from "./attemptAnswers";
import { attemptRunHeaders, clearAttemptRun, retainAttemptRun, runEndedEvent } from "./attemptRun";
import { attemptExit, leftMessage } from "./attemptExit";
import type { LeftAttempt } from "./types";
import type { Attempt } from "./types";

type Answers = Attempt["answers"];
type Actions = {
  fileChanged: () => void;
  change: (key: string, value: Answers[string]) => void;
  submit: () => Promise<void>;
  retry: () => void;
  reload: () => void;
};

// One writer per mounted attempt. New edits never compete with an older save;
// the server revision also detects writes made by another browser window.
export function useAttemptSession(id: string, preview = false) {
  const [browserExam, setBrowserExam] = useState<number>();
  const [generation, setGeneration] = useState(0);
  const [clock] = useState(() => awakeClock());
  const [left, setLeft] = useState<(LeftAttempt & {message: string}) | null>(null);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [answers, setAnswers] = useState<Answers>({});
  const [remaining, setRemaining] = useState(0);
  const [error, setError] = useState("");
  const [timingError, setTimingError] = useState("");
  const [saveState, setSaveState] = useState("Saved answers loaded");
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const actions = useRef<Actions | null>(null);

  useEffect(() => {
    const releaseRun = preview ? () => {} : retainAttemptRun(id);
    const headers = preview ? {} : attemptRunHeaders(id);
    const call = <T,>(path: string, method = "GET", data?: unknown, timeoutMs?: number) => api<T>(path, method, data, timeoutMs, current?.style === "standard" ? {} : headers);
    const endpoint = `${preview ? "previews" : "attempts"}/${id}/`;
    let alive = true,
      current: Attempt | null = null,
      latest: Answers = {};
    let dirty = false,
      blocked = false,
      submitting = false,
      loading = false;
    let leftSitting = false;
    let deadline = 0,
      retryAt = 0,
      failures = 0,
      nextHeartbeat = 0,
      heartbeatFailures = 0;
    let uncertain: { revision: number; answers: Answers } | null = null;
    let saving: Promise<void> | null = null,
      timer: ReturnType<typeof setTimeout> | undefined;
    setBrowserExam(undefined);
    setLeft(null);
    setAttempt(null);
    setAnswers({});
    setError("");
    setTimingError("");
    setConflict(false);
    setBusy(false);

    function endRun(data: Pick<Attempt, "id" | "exam_id" | "title">, message: string, code?: "run_expired") {
      leftSitting = true;
      blocked = true; dirty = false; uncertain = null;
      clearAttemptRun(id);
      latest = {}; setAnswers({});
      clearTimeout(timer);
      setLeft({id: data.id, exam_id: data.exam_id, title: data.title, status: "in_progress", left: true, message, code});
      setBusy(false);
    }
    function ended(reason: unknown) {
      if (!preview && reason instanceof ApiError && reason.code === "seb_required") {
        // Preserve server-saved answers. Stop all writers and hide the old sheet until verified again.
        blocked = true; dirty = false; uncertain = null;
        clearTimeout(timer);
        current = null; latest = {};
        setAttempt(null); setAnswers({}); setConflict(true);
        setError(reason.message); setTimingError("");
        setBrowserExam(Number(reason.fields?.exam_id));
        return true;
      }
      const message = reason instanceof ApiError && attemptExit(reason);
      if (!preview && message && current && examStyle(current.style) === "internal") { endRun(current, message, reason instanceof ApiError && reason.code === "run_expired" ? "run_expired" : undefined); return true; }
      return false;
    }
    function accept(data: Attempt | LeftAttempt, requestedAt: number) {
      if (data.left) { endRun(data, attemptExit(data)!, data.code); return; }
      if (leftSitting && data.status === "in_progress") { endRun(data, leftMessage); return; }
      // All reads and writes share one flight. A delayed heartbeat cannot
      // overwrite a newer save, and timing updates never replace local edits.
      deadline = attemptDeadline(data.deadline, data.server_time, requestedAt);
      clock.anchor(data.server_time, requestedAt);
      setRemaining(remainingSeconds(deadline, performance.now()));
      current = data;
      setAttempt(data);
      if (data.status !== "in_progress") {
        dirty = false;
        uncertain = null;
        failures = 0;
        heartbeatFailures = 0;
        retryAt = 0;
        setError("");
        setTimingError("");
        latest = data.answers;
        setAnswers(data.answers);
        clearTimeout(timer);
      }
    }
    async function syncTiming() {
      if (
        !alive ||
        !current ||
        current.status !== "in_progress" ||
        blocked ||
        loading ||
        submitting ||
        saving
      )
        return;
      // Use the same flight as autosaves so a pending response cannot restore
      // an obsolete deadline. Never POST a manual submission at the local
      // timer's zero: an instructor may have granted time since the last poll.
      saving = (async () => {
        try {
          const requestedAt = performance.now();
          if (preview) {
            const data = await call<Attempt>(endpoint, "GET", undefined, 15000);
            if (alive) {
              // A preview GET also contains answers/revision. A timing poll
              // must not silently acknowledge another tab's newer revision.
              accept(
                data.status === "in_progress"
                  ? {
                      ...current!,
                      deadline: data.deadline,
                      server_time: data.server_time,
                    }
                  : data,
                requestedAt,
              );
            }
          } else {
            const timing = await call<
              Pick<
                Attempt,
                "status" | "deadline" | "server_time" | "extra_time_minutes"
              >
            >(`${endpoint}heartbeat/`, "POST", {}, 15000);
            if (!alive) return;
            if (timing.status === "in_progress")
              accept({ ...current!, ...timing }, requestedAt);
            else {
              const completedAt = performance.now();
              const data = await call<Attempt>(
                endpoint,
                "GET",
                undefined,
                15000,
              );
              if (alive) accept(data, completedAt);
            }
          }
          if (alive) {
            heartbeatFailures = 0;
            setTimingError("");
            nextHeartbeat = performance.now() + 15000;
          }
        } catch (reason) {
          if (alive) {
            if (ended(reason)) return;
            setTimingError((reason as Error).message);
            heartbeatFailures++;
            nextHeartbeat =
              performance.now() +
              (reason instanceof ApiError && reason.retryAfter
                ? reason.retryAfter * 1000
                : Math.min(30000, 2000 * 2 ** Math.min(heartbeatFailures, 4)));
            if (
              reason instanceof ApiError &&
              [401, 403, 404].includes(reason.status)
            ) {
              blocked = true;
              setConflict(true);
            }
          }
        } finally {
          saving = null;
          // A save or a retry may have come due while the heartbeat held the
          // flight. schedule() keeps the delay of a pending retry.
          if (alive && !blocked && !submitting && (dirty || uncertain))
            schedule(0);
        }
      })();
      return saving;
    }
    function fail(reason: unknown) {
      if (ended(reason)) return;
      const failure = reason as Error;
      setError(failure.message);
      setSaveState("Save failed");
      blocked =
        reason instanceof ApiError &&
        [400, 401, 403, 404, 409].includes(reason.status);
      setConflict(blocked);
      failures++;
      const delay =
        reason instanceof ApiError && reason.retryAfter
          ? reason.retryAfter * 1000
          : Math.min(30000, 2000 * 2 ** Math.min(failures, 4));
      retryAt = performance.now() + delay;
      if (!blocked) schedule(delay);
    }
    function schedule(delay = 600) {
      clearTimeout(timer);
      if (alive && !blocked && current?.status === "in_progress")
        timer = setTimeout(
          () => {
            void save();
          },
          Math.max(delay, retryAt - performance.now()),
        );
    }
    async function reconcile() {
      if (!uncertain) return;
      const requestedAt = performance.now();
      const data = await call<Attempt | LeftAttempt>(endpoint, "GET", undefined, 15000);
      if (!alive) return;
      if (data.left) { accept(data, requestedAt); return; }
      if (data.status === "in_progress" && data.answer_revision !== uncertain.revision &&
          !sameAnswers(data.answers, uncertain.answers))
        throw new ApiError(t("This attempt was updated in another window. Reload saved answers before continuing."), 409, "answer_conflict");
      uncertain = null;
      accept(data, requestedAt);
    }
    async function save(): Promise<void> {
      if (
        !alive ||
        !current ||
        (!dirty && !uncertain) ||
        blocked ||
        submitting ||
        current.status !== "in_progress"
      )
        return;
      if (saving) return saving;
      setSaveState("Saving…");
      saving = (async () => {
        try {
          await reconcile();
          if (!alive || blocked || current!.status !== "in_progress") return;
          if (!dirty) {
            failures = 0;
            heartbeatFailures = 0;
            retryAt = 0;
            setError("");
            setTimingError("");
            setSaveState("Answers saved automatically");
            return;
          }
          const snapshot = latest;
          const requestedAt = performance.now();
          const write = { revision: current!.answer_revision, answers: snapshot };
          uncertain = write;
          let result: Attempt;
          try {
            result = await call<Attempt>(endpoint, "PATCH", {
              answers: snapshot,
              answer_revision: write.revision,
            }, 30000);
            uncertain = null;
          } catch (reason) {
            if (reason instanceof ApiError && reason.status < 500) uncertain = null;
            throw reason;
          }
          if (!alive) return;
          accept(result, requestedAt);
          dirty = result.status === "in_progress" && latest !== snapshot;
          failures = 0;
          retryAt = 0;
          setError("");
          setSaveState(
            dirty ? "Unsaved changes" : "Answers saved automatically",
          );
        } catch (reason) {
          if (alive) fail(reason);
        } finally {
          saving = null;
          if (alive && dirty && !blocked && !submitting && !failures)
            schedule(0);
        }
      })();
      return saving;
    }
    async function submit() {
      if (
        !alive ||
        !current ||
        submitting ||
        blocked ||
        current.status !== "in_progress"
      )
        return;
      submitting = true;
      setBusy(true);
      clearTimeout(timer);
      setError("");
      // A pending PATCH may already have reached the server. Wait for its
      // revision before sending the final snapshot, including newer edits.
      if (saving) await saving;
      try {
        if (!alive || blocked || current.status !== "in_progress") return;
        await reconcile();
        if (!alive || blocked || current.status !== "in_progress") return;
        const requestedAt = performance.now();
        const write = { revision: current.answer_revision, answers: latest };
        uncertain = write;
        let result: Attempt;
        try {
          result = await call<Attempt>(endpoint, "POST", {
            answers: write.answers,
            answer_revision: write.revision,
          }, 30000);
          uncertain = null;
        } catch (reason) {
          if (reason instanceof ApiError && reason.status < 500) uncertain = null;
          throw reason;
        }
        if (alive) {
          accept(result, requestedAt);
          setError("");
          failures = 0;
        }
      } catch (reason) {
        if (alive) {
          if (
            reason instanceof ApiError &&
            reason.code === "answers_required"
          ) {
            setError(reason.message);
            setSaveState(
              dirty ? "Unsaved changes" : "Answers saved automatically",
            );
          } else fail(reason);
        }
      } finally {
        submitting = false;
        if (alive) setBusy(false);
        if (alive && dirty && !blocked && !failures) schedule();
      }
    }
    async function reload() {
      if (loading || saving || submitting) return;
      loading = true;
      setBusy(true);
      clearTimeout(timer);
      try {
        const requestedAt = performance.now();
        const data = await call<Attempt | LeftAttempt>(endpoint);
        if (!alive) return;
        if (data.left) { accept(data, requestedAt); return; }
        setBrowserExam(undefined);
        latest = data.answers;
        uncertain = null;
        dirty = false;
        blocked = false;
        failures = 0;
        retryAt = 0;
        accept(data, requestedAt);
        nextHeartbeat = performance.now() + 15000;
        heartbeatFailures = 0;
        setTimingError("");
        setAnswers(latest);
        setError("");
        setConflict(false);
        setSaveState("Saved answers loaded");
        setRemaining(remainingSeconds(deadline, performance.now()));
      } catch (reason) {
        if (alive && !ended(reason)) {
          setError((reason as Error).message);
          setConflict(true);
        }
      } finally {
        loading = false;
        if (alive) setBusy(false);
      }
    }
    function retry() {
      retryAt = 0;
      nextHeartbeat = 0;
      if (performance.now() >= deadline && current) void syncTiming();
      else void save();
    }
    actions.current = {
      fileChanged() {
        if (!current || current.status !== "in_progress" || blocked || submitting || loading) return;
        // Keep unsaved text. A fresh snapshot queues our ordinary writer even during a prior save.
        latest = { ...latest };
        dirty = true;
        schedule();
      },
      change(key, value) {
        if (
          !current ||
          current.status !== "in_progress" ||
          blocked ||
          submitting ||
          loading ||
          performance.now() >= deadline
        )
          return;
        latest = { ...latest, [key]: value };
        dirty = true;
        setAnswers(latest);
        setSaveState("Unsaved changes");
        schedule();
      },
      submit,
      retry,
      reload: () => {
        void reload();
      },
    };
    const tick = setInterval(() => {
      if (!current || current.status !== "in_progress") return;
      const left = remainingSeconds(deadline, performance.now());
      setRemaining(left);
      const due = performance.now() >= nextHeartbeat;
      const expired = Number.isFinite(deadline) && !left;
      if (
        ((expired && !heartbeatFailures) || (due && !document.hidden)) &&
        !blocked
      )
        void syncTiming();
    }, 1000);
    const before = (event: BeforeUnloadEvent) => {
      if (!leftSitting && current?.status === "in_progress") {
        event.preventDefault();
        event.returnValue = "";
      }
    };
    const online = () => {
      if (!blocked) retry();
    };
    const visible = () => {
      if (!document.hidden) {
        nextHeartbeat = 0;
        void syncTiming();
      }
    };
    const leavePage = () => {
      if (preview || current?.style === "standard" || !headers["X-Attempt-Run"]) return;
      leftSitting = true;
      blocked = true;
      dirty = false;
      uncertain = null;
      clearTimeout(timer);
      // A page can be cached before its first GET finishes. accept() must also
      // reject that late in-progress payload, even though current is still null.
      if (current?.status === "in_progress") endRun(current, leftMessage);
    };
    window.addEventListener(runEndedEvent, leavePage);
    window.addEventListener("beforeunload", before);
    window.addEventListener("online", online);
    document.addEventListener("visibilitychange", visible);
    void reload();
    return () => {
      alive = false;
      releaseRun();
      window.removeEventListener(runEndedEvent, leavePage);
      clearTimeout(timer);
      clearInterval(tick);
      window.removeEventListener("beforeunload", before);
      window.removeEventListener("online", online);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [id, preview, generation]);
  return {
    left,
    restart: () => setGeneration(value => value + 1),
    awakeNow: clock.now,
    attempt,
    answers,
    remaining,
    error: error || timingError,
    saveState,
    busy,
    conflict,
    browserExam,
    fileChanged: () => actions.current?.fileChanged(),
    change: (key: string, value: Answers[string]) =>
      actions.current?.change(key, value),
    submit: () => actions.current?.submit(),
    retry: () => actions.current?.retry(),
    reload: () => actions.current?.reload(),
  };
}
