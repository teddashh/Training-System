import ExamSchedule from './ExamSchedule';
import RetryPolicy from './RetryPolicy';
import GuestVerification from './GuestVerification';
import MaterialList from './MaterialList';
import { attemptPlayerPolicy, examStyle } from "./examStyle";
import QuizRules from "./QuizRules";
import { setAttemptRun, clearAttemptRun, runEndedEvent } from "./attemptRun";
import { inactivityMessage } from "./attemptExit";
import { quizInactivity } from "./quizInactivity";
import { examDuration } from "./examDuration";
import { QuestionContent } from "./QuestionFigure";
import { formatDateTime } from "./datetime";
import Brand from "./Brand";
import EnvironmentLabel from "./EnvironmentLabel";
import { attemptCount, countLabel, t, useLocale, getLocale, LanguagePicker } from "./i18n";
import { useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Clock3,
  CheckCircle2,
  Send,
  ShieldCheck,
  Trophy,
  FileCheck2,
} from "lucide-react";
import { api, ApiError } from "./api";
import { useAttemptSession } from "./useAttemptSession";
import { isCountdownVisible } from "./attemptTiming";
import type { Attempt as Data, Exam, Guest } from "./types";
import { Spinner, ErrorBox, Modal, Badge } from "./ui";
import { questionTypes, answerText, answerProvided } from "./questionTypes";
import ExamPolicyNotice from "./ExamPolicyNotice";
import { options } from "./options";
import OrderingAnswer from "./OrderingAnswer";
import { ReviewModal } from "./ReviewModal";
import { RetryNotice, useRetryStatus } from "./RetryAvailability";
import { examLearnerState, guestLearnerExam, isRetake } from "./examLearnerState";
import { AssessmentWindow } from "./AssessmentBlock";
import { appPath } from "./paths";
import { isVerifiedGuest, type GuestEntry } from "./guestEntry";

function ResultActions({examId, refreshKey, guest, passed, go}: {examId: number; refreshKey: string; guest: boolean; passed: boolean | null; go: (path: string) => void}) {
  const [value, setValue] = useState<Exam | Guest | null>(null), [error, setError] = useState('');
  const exam = value && ('remaining' in value ? guestLearnerExam(value) : value.available_to_me ? value : null);
  const {now} = useRetryStatus(exam);
  useEffect(() => {
    let active = true;
    setError('');
    if (passed && !guest) return;
    api<Exam | GuestEntry>(guest ? 'guest/exam/' : `exams/${examId}/`).then(value => {
      if (!active) return;
      if ('email_required' in value || ('verification_required' in value && value.verification_required) || ('exam_id' in value && value.exam_id !== examId)) { setValue(null); return; }
      setValue(value); setError('');
    })
      .catch(e => { if (active) { setValue(null); if (!(e instanceof ApiError && [403, 404].includes(e.status))) setError(e.message); } });
    return () => { active = false; };
  }, [examId, refreshKey, guest, passed]);
  const state = exam && examLearnerState(exam, now).state;
  const retake = !passed && exam && isRetake(exam, now);
  const trainingGuest = value && 'training' in value && value.training;
  return <>
    <button className="btn primary" onClick={() => go(guest ? trainingGuest ? '/join' : '/invite' : '/my-training')}>
      {t(guest && !trainingGuest ? 'Back to invitation' : 'Back to training')}
      <ArrowRight size={16}/>
    </button>
    {!passed && <div className="result-retry-slot">
      {exam && <RetryNotice value={exam}/>}
      {retake && (state === 'waiting'
        ? <button className="btn" disabled>{t('Retake')}</button>
        : <a className="btn" href={appPath(guest ? '/invite' : `/exams?exam=${examId}&action=start`)}>{t('Retake')}</a>)}
      <ErrorBox message={error}/>
    </div>}
  </>;
}
export function GuestExam({ go, idleNotice = false, onStarted }: { go: (p: string) => void; idleNotice?: boolean; onStarted?: () => void }) {
  useLocale();
  const [guest, setGuest] = useState<GuestEntry | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const pending = useRef<Promise<GuestEntry> | null>(null);
  const guestExam = guest && isVerifiedGuest(guest) ? guestLearnerExam(guest) : null;
  const {waiting, now} = useRetryStatus(guestExam);
  const guestState = guestExam && examLearnerState(guestExam, now).state;
  const nextRound = guestExam?.next_round_at;
  const guestServerTime = guestExam?.server_time;
  useEffect(() => {
    if (!nextRound) return;
    const delay = Date.parse(nextRound) - now;
    if (delay <= 0) {
      if (guestExam?.attempts_remaining === 0) void refreshAvailability(true);
      return;
    }
    const timer = window.setTimeout(() => void refreshAvailability(true), Math.min(delay + 100, 2147483647));
    return () => window.clearTimeout(timer);
  }, [nextRound, guestServerTime]);
  async function refreshAvailability(preserveError = false) {
    setBusy(true);
    if (!preserveError) setError("");
    try {
      setGuest(await api<GuestEntry>("guest/exam/"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    const token = window.location.hash.slice(1);
    history.replaceState({}, "", window.location.pathname);
    if (!pending.current)
      pending.current = token
        ? api<GuestEntry>("guest/exchange/", "POST", { token })
        : api<GuestEntry>("guest/exam/");
    pending.current
      .then((v) => {
        setGuest(v);
      })
      .catch((e) => setError(e.message));
  }, []);
  async function start() {
    setBusy(true);
    setError("");
    try {
      const result = await api<Data>("guest/exam/", "POST", {});
      setAttemptRun(result.id, result.run || "");
      onStarted?.();
      go("/attempt/" + result.id + "?guest=1");
    } catch (e) {
      setError((e as Error).message);
      await refreshAvailability(true);
    } finally {
      setBusy(false);
    }
  }
  if (guest && !isVerifiedGuest(guest))
    return <GuestVerification challenge={guest} onVerified={setGuest} />;
  return (
    <div className="guest-page">
      <LanguagePicker />
      <div className="guest-brand">
        <Brand horizontal />
        <EnvironmentLabel />
      </div>
      <div className="guest-card">

        <h1>{t("Welcome to your assessment")}</h1>
        {idleNotice && <p className="notice" role="status">{t(inactivityMessage)}</p>}
        <ErrorBox message={error} />
        {guest ? (
          <>
            {!guest.training && <Badge tone="teal">
              {t(guest.general ? "General invitation · No account required" : "Personal invitation \u00B7 No account required")}
            </Badge>}
            <h2>{guest.title}</h2>
            {guest.description && <p className="preserve-lines">{guest.description}</p>}
            <div className="guest-details">
              <div>
                <span>{t("Participant")}</span>
                <strong>{guest.recipient}</strong>
              </div>
              <div>
                <span>{t("Time allowed")}</span>
                <strong>
                  {examDuration(guest.duration_minutes, t)}
                </strong>
              </div>
              <div>
                <span>{t("New attempts remaining")}</span>
                <strong>
                  {attemptCount(guest.remaining)}
                </strong>
              </div>
              {guest.expires_at && !guest.general && <div>
                <span>{t("Link expires")}</span>
                <strong>
                  {formatDateTime(guest.expires_at, getLocale())}
                </strong>
              </div>}
            </div>
            {!guest.general && !guest.training && <p className="muted">{t("This link belongs to the named participant. Do not forward it.")}</p>}
            <ExamSchedule exam={guest}/>
            <QuizRules style={guest.style} timed={guest.duration_minutes > 0 || !!guest.ends_at} />
            <RetryPolicy value={guest} />
            <RetryNotice value={guestExam!} showOpening />
            <ExamPolicyNotice value={guest} />
            {guest.retry_interval_minutes > 0 && (
              <button
                className="text-btn"
                onClick={() => refreshAvailability()}
                disabled={busy}
              >
                {t("Refresh availability")}
              </button>
            )}
            {guestState === 'completed' && guest.last_result ? <button className="btn primary full" onClick={() => go(`/attempt/${guest.last_result!.id}?guest=1`)}>
              {t("View results")}
            </button> : <button
              className="btn primary full"
              onClick={start}
              disabled={busy || waiting || guestState === 'grading' || guestState === 'closed' || guestState === 'upcoming' || (guest.remaining === 0 && !guest.active_attempt_id)}
            >
              {busy ? t("Preparing\u2026") : t(guestState === 'active' ? 'Resume' : guestState === 'grading' ? 'Awaiting grading' : guestState === 'upcoming' ? 'Start' : guestState === 'closed' ? 'Closed' : guestExam && isRetake(guestExam, now) ? 'Retake' : 'Start exam')}
              <ArrowRight size={17} />
            </button>}
            {guest.last_result && guestState !== 'completed' && <button className="text-btn" onClick={() => go(`/attempt/${guest.last_result!.id}?guest=1`)}>{t("View results")}</button>}
            {guestState === 'closed' && <AssessmentWindow exam={guest} now={now} />}
            {!!guest.materials?.length&&<section className="form-section"><h2>{t('Materials')}</h2><MaterialList items={guest.materials} showTraining={!guest.training}/></section>}
            {guest.training&&<div className="guest-footer"><a className="btn" href={appPath('/join')}>{t('Back to training')}</a></div>}
          </>
        ) : (
          !error && <Spinner />
        )}
      </div>
    </div>
  );
}

export default function Attempt({
  id,
  go,
  guest = false,
  preview = false,
  onInactive,
}: {
  id: string;
  go: (p: string) => void;
  guest?: boolean;
  preview?: boolean;
  onInactive?: (guest: boolean) => Promise<void>;
}) {
  const locale = useLocale();
  const {
    attempt,
    left,
    restart,
    answers,
    remaining,
    error,
    saveState,
    busy,
    conflict,
    change,
    submit,
    retry,
    reload,
    awakeNow,
  } = useAttemptSession(id, preview);
  const [index, setIndex] = useState(0),
    [confirm, setConfirm] = useState(false),
    [reviewing, setReviewing] = useState(false);
  useEffect(() => {
    setIndex(0);
    setConfirm(false);
  }, [id]);
  const [leaveTo, setLeaveTo] = useState<string | null>(null);
  const [idleSeconds, setIdleSeconds] = useState<number | null>(null);
  const [startError, setStartError] = useState("");
  const [starting, setStarting] = useState(false);
  const reloadResult = useRef(reload);
  reloadResult.current = reload;
  useEffect(() => {
    if (attempt?.status !== 'pending_review') return;
    const refresh = () => { if (!document.hidden) reloadResult.current(); };
    const timer = window.setInterval(refresh, 15000);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
  }, [id, attempt?.status]);
  const open = !preview && !left && attempt?.status === "in_progress";
  const policy = attemptPlayerPolicy(attempt?.style, preview, !!open);
  const inactiveCallback = useRef(onInactive);
  inactiveCallback.current = onInactive;
  useEffect(() => {
    if (!policy.interceptBack) return;
    const pop = (event: Event) => {
      event.preventDefault();
      setLeaveTo((event as CustomEvent<string>).detail);
    };
    window.addEventListener("training-before-pop", pop);
    return () => window.removeEventListener("training-before-pop", pop);
  }, [policy.interceptBack]);
  useEffect(() => {
    if (!policy.inactivity) { setIdleSeconds(null); return; }
    const timer = quizInactivity(setIdleSeconds, () => {
      setLeaveTo(null); setConfirm(false);
      void inactiveCallback.current?.(guest).catch(reason => setStartError((reason as Error).message));
    }, awakeNow);
    const element = document;
    const events = ["keydown", "pointerdown", "pointermove", "wheel", "touchstart", "touchmove"];
    for (const name of events) element?.addEventListener(name, timer.input, {passive: true});
    return () => { timer.stop(); for (const name of events) element?.removeEventListener(name, timer.input); };
  }, [policy.inactivity, guest, awakeNow]);
  function leave(path: string) {
    clearAttemptRun(id);
    window.dispatchEvent(new Event(runEndedEvent));
    go(path);
  }
  async function startAgain() {
    if (!left || starting) return;
    setStarting(true); setStartError("");
    try {
      const result = await api<Data>(guest ? "guest/exam/" : `exams/${left.exam_id}/start/`, "POST", {});
      setAttemptRun(result.id, result.run || "");
      setIndex(0); setConfirm(false); setLeaveTo(null);
      if (result.id === id) restart();
      else go(`/attempt/${result.id}${guest ? "?guest=1" : ""}`);
    } catch (reason) { setStartError((reason as Error).message); }
    finally { setStarting(false); }
  }
  if (left) return <div className="attempt-shell"><section className="panel attempt-left">
    <h1>{t(left.code === "run_expired" ? "Time is up" : "You left this quiz")}</h1>
    <p>{t(left.message)}</p>
    <ErrorBox message={startError} />
    <div className="attempt-left-actions">
      <button className="btn" onClick={() => go(guest ? "/invite" : "/exams")}>{t(guest ? "Back to invitation" : "Back to exams")}</button>
      <button className="btn primary" onClick={startAgain} disabled={starting}>{t("Start again")}</button>
    </div>
  </section></div>;
  const examsPath = preview && attempt ? `/exams?exam=${attempt.exam_id}` : "/exams";
  if (!attempt)
    return (
      <div className="attempt-shell">
        <ErrorBox message={error} />
        {preview && (
          <button className="btn" onClick={() => go(examsPath)}>
            {t("Back to exams")}
          </button>
        )}
        {error ? (
          <button className="btn" onClick={reload} disabled={busy}>
            {t("Reload saved answers")}
          </button>
        ) : (
          <Spinner />
        )}
      </div>
    );
  const previewNotice = preview && (
    <aside className="preview-banner" aria-label={t("Instructor preview")}>
      <strong>
        {attempt.preview_mode === "learner"
          ? t("Learner simulation")
          : t("Untimed test")}
      </strong>
      <p>
        {t(
          "Private test. No participant attempts, results or training completion are recorded.",
        )}
      </p>
      <small>{t("Saved previews are deleted after seven days.")}</small>
      {attempt.status === "in_progress" && (
        <button
          className="btn"
          disabled={
            busy ||
            conflict ||
            !["Answers saved automatically", "Saved answers loaded"].includes(
              saveState,
            )
          }
          onClick={() => go(examsPath)}
        >
          {t("Back to exams")}
        </button>
      )}
    </aside>
  );
  const reviewHeading = t(options.review_all_questions ? "Your responses and feedback (all questions)" : "Your responses and feedback");
  if (attempt.status !== "in_progress")
    return (
      <div className={"result-celebration" + (!preview && !attempt.passed ? " result-celebration--retry" : "")}>
        <LanguagePicker />
        {previewNotice}
        <div className={"result-emblem " + (attempt.passed ? "passed" : "")}>
          <Trophy size={44} />
        </div>

        <h1>
          {attempt.status === "pending_review"
            ? t("Submitted, awaiting instructor review")
            : attempt.passed
              ? t("Congratulations, you passed")
              : t("Assessment completed")}
        </h1>
        <p>
          {attempt.title}
          {" · " + t("Attempt {number}", { number: attempt.number })}
        </p>
        {attempt.score !== null && (
          <div className="result-score">
            {attempt.score}
            <span> / 100</span>
          </div>
        )}
        <p className="muted">
          {attempt.status === "pending_review"
            ? t(
                "Your final score will appear after the written responses are reviewed.",
              )
            : t("Passing score: {v0} points \u00B7 {v1}", {
                v0: attempt.pass_score,
                v1: attempt.passed
                  ? t("Keep learning and growing.")
                  : t("Review the course and prepare for your next attempt."),
              })}
        </p>
        {options.review_notice && !attempt.review_available && (
          <p className="notice exam-policy-notice">
            {t("You can see your score, but not your answers.")}
          </p>
        )}
        {attempt.review_available && attempt.questions.length > 0 && (
          <section
            className="response-review"
            aria-label={reviewHeading}
          >
            <h2>{reviewHeading}</h2>
            {attempt.questions.map((question, i) => {
              const answer = attempt.answers[String(question.id)];
              const grade = attempt.manual_grades[String(question.id)];
              const response = answerText(question, answer);
              const result = attempt.question_results?.[String(question.id)];
              return (
                <article className="response-item" key={question.id}>
                  <QuestionContent question={question} prefix={`${question.position ?? i + 1}. `} />
                  {result && <Badge tone={result === 'correct' ? 'teal' : result === 'incorrect' ? 'red' : 'amber'}>
                    {t({correct: 'Correct', incorrect: 'Incorrect', partial: 'Partially correct', pending: 'Awaiting grading'}[result])}
                  </Badge>}
                  <p className="review-answer">
                    {response.trim() || t("No answer provided")}
                  </p>
                  {grade && (
                    <div className="instructor-feedback">
                      <strong>
                        {t("Instructor review")}
                        {grade.points !== null &&
                          ` · ${grade.points} / ${question.points} ${t("points")}`}
                      </strong>
                      {grade.feedback && (
                        <p className="review-answer">{grade.feedback}</p>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </section>
        )}
        {preview && (
          <button className="btn" onClick={() => setReviewing(true)}>
            {t("Inspect test result")}
          </button>
        )}
        {reviewing && (
          <ReviewModal
            id={id}
            preview
            onClose={() => setReviewing(false)}
            onSaved={reload}
          />
        )}
        {preview ? <button className="btn primary" onClick={() => go(examsPath)}>
          {t("Back to exams")}
          <ArrowRight size={16} />
        </button> : <ResultActions examId={attempt.exam_id} refreshKey={attempt.server_time} guest={guest} passed={attempt.passed} go={go}/>}
        <ErrorBox message={error} />
      </div>
    );
  const q = attempt.questions[index],
    total = attempt.question_count,
    answered = attempt.questions.filter((question) =>
      answerProvided(answers[String(question.id)]),
    ).length,
    incompleteRequired = !attempt.allow_skip && answered < total,
    timedOut = attempt.deadline !== null && remaining === 0,
    countdownVisible = isCountdownVisible(attempt.deadline, remaining);
  const setAnswer = (value: string | number | number[]) => {
    change(String(q.id), value);
  };
  return (
    <div className={"attempt-shell" + (error ? " attempt-shell--has-error" : "")}>
      {/* Leave shares the row of the language picker, so the question keeps its place on a phone. */}
      <div className="attempt-topbar">
        {!preview && <button className="btn" onClick={() => policy.interceptBack ? setLeaveTo(guest ? "/invite" : "/exams") : go(guest ? "/invite" : "/exams")}>{t("Leave")}</button>}
        <LanguagePicker />
      </div>
      {previewNotice}
      {idleSeconds !== null && <p className="notice" role="status">{t("No activity. You are signed out in {seconds} seconds.", {seconds: idleSeconds})}</p>}
      <div className="attempt-header">
        <div>
          <Badge tone="blue">
            {t("Attempt {number}", { number: attempt.number })}
          </Badge>
          <h1>{attempt.title}</h1>
          <p role="status" aria-live="polite">
            {t(saveState)}
          </p>
        </div>
        <div
          className={
            "exam-timer " +
            (countdownVisible
              ? remaining < 60 ? "danger-text" : ""
              : attempt.deadline ? "exam-timer--date" : "")
          }
        >
          <Clock3 size={21} />
          <strong>
            {countdownVisible
              ? `${String(Math.floor(remaining / 60)).padStart(2, "0")}:${String(remaining % 60).padStart(2, "0")}`
              : attempt.deadline
                ? t("Deadline")
                : t(preview && attempt.preview_mode === "unrestricted" ? "Untimed" : "No time limit")}
          </strong>
          {(attempt.deadline || (preview && attempt.preview_mode === "unrestricted")) && <span>
            {attempt.deadline
              ? countdownVisible
                ? attempt.extra_time_minutes > 0
                  ? t("Time remaining · +{minutes} min", { minutes: attempt.extra_time_minutes })
                  : t("Time remaining")
                : formatDateTime(attempt.deadline, locale)
              : t("Instructor preview")}
          </span>}
        </div>
      </div>
      {!attempt.allow_skip && (
        <p className="notice exam-policy-notice" id="sequential-rules">
          {(preview || examStyle(attempt.style) === "standard") && countdownVisible
            ? t(
                "Save each answer to unlock the next question. You can revisit unlocked questions. Answer all before submitting; the timer keeps running.",
              )
            : t(
                "Save each answer to unlock the next question. You can revisit unlocked questions. Answer all before submitting.",
              )}
        </p>
      )}
      <div className="attempt-status" aria-live="polite">
        <ErrorBox message={startError} />
        <ErrorBox message={error} />
        {error && (
          <div className="save-recovery">
            {conflict && (
              <p>
                {t(
                  "Reloading replaces your unsaved changes with the answers stored on the server.",
                )}
              </p>
            )}
            <button
              className="btn"
              onClick={conflict ? reload : retry}
              disabled={busy}
            >
              {conflict ? t("Reload saved answers") : t("Retry saving")}
            </button>
          </div>
        )}
      </div>
      <div className="attempt-layout">
        <aside className="question-navigation">
          <h3>
            {t("Your progress")}{" "}
            <span>
              {answered}/{total}
            </span>
          </h3>
          <div className="progress">
            <i
              style={{
                width: (answered / total) * 100 + "%",
              }}
            />
          </div>
          <div className="question-dots">
            {Array.from({ length: total }, (_, i) => (
              <button
                key={i}
                className={
                  (i === index ? "current " : "") +
                  (answerProvided(answers[String(attempt.questions[i]?.id)])
                    ? "answered"
                    : "")
                }
                disabled={i >= attempt.questions.length}
                aria-describedby={
                  !attempt.allow_skip ? "sequential-rules" : undefined
                }
                onClick={() => setIndex(i)}
                aria-label={t("Go to question {v0}", { v0: i + 1 })}
              >
                {i + 1}
              </button>
            ))}
          </div>
          {options.answer_legend && (
            <p><span className="tiny-dot blue" />{t("Answered") + " "}<span className="tiny-dot neutral" />{t("Unanswered") + " "}</p>
          )}
          <div className="attempt-note">
            <ShieldCheck size={19} />
            <span>
              {t(
                countdownVisible
                  ? "Answers save automatically. Watch the timer and submit when you are finished."
                  : "Answers save automatically. Submit when you are finished.",
              )}
            </span>
          </div>
        </aside>
        <section className="question-paper">
          <div className="question-paper-meta">
            <span>
              {t("Question")} {String(index + 1).padStart(2, "0")}
              {options.question_points && " · " + countLabel(q.points, "{count} point", "{count} points")}
            </span>
            <Badge tone="neutral">
              {questionTypes().find(([value]) => value === q.type)?.[1]}
            </Badge>
          </div>
          <QuestionContent question={q} heading="h2" />
          {q.type === "single" || q.type === "multiple" ? (
            <div className="answer-options">
              {q.options.map((option, i) => {
                const current = answers[String(q.id)],
                  checked = Array.isArray(current)
                    ? current.includes(i)
                    : current === i;
                return (
                  <label key={i} className={checked ? "selected" : ""}>
                    <input
                      type={q.type === "single" ? "radio" : "checkbox"}
                      name={"q" + q.id}
                      checked={checked}
                      disabled={busy || conflict || timedOut}
                      onChange={() =>
                        setAnswer(
                          q.type === "single"
                            ? i
                            : checked
                              ? (Array.isArray(current) ? current : []).filter(
                                  (v) => v !== i,
                                )
                              : [...(Array.isArray(current) ? current : []), i],
                        )
                      }
                    />
                    <span className="option-letter">
                      {String.fromCharCode(65 + i)}
                    </span>
                    <span>{option}</span>
                    {checked && <CheckCircle2 size={18} />}
                  </label>
                );
              })}
            </div>
          ) : q.type === "ordering" ? (
            <OrderingAnswer
              options={q.options}
              answer={answers[String(q.id)]}
              disabled={busy || conflict || timedOut}
              onChange={setAnswer}
            />
          ) : q.type === "integer" || q.type === "numeric" ? (
            <div className="numeric-answer">
              <p className="field-hint">
                {q.type === "integer"
                  ? t("Enter a whole number.")
                  : t(
                      "Use decimals (12.5) or scientific notation.",
                    )}
              </p>
              <input
                type="text"
                aria-label={t("Your answer")}
                maxLength={128}
                readOnly={conflict}
                disabled={busy || timedOut}
                value={String(answers[String(q.id)] ?? "")}
                onChange={(event) => setAnswer(event.target.value)}
              />
            </div>
          ) : (
            <div>
              {q.type === "short" && (
                <p className="field-hint" id="text-answer-format">
                  {t(
                    "Match the requested capitalization, spacing and line breaks.",
                  )}
                </p>
              )}
              <textarea
                className="essay-answer"
                readOnly={conflict}
                disabled={busy || timedOut}
                aria-label={t("Your answer")}
                aria-describedby={
                  q.type === "short" ? "text-answer-format" : undefined
                }
                autoCapitalize={q.type === "short" ? "none" : undefined}
                autoCorrect={q.type === "short" ? "off" : undefined}
                spellCheck={q.type === "short" ? false : undefined}
                placeholder={t("Enter your answer here\u2026")}
                rows={q.type === "essay" ? 10 : 4}
                value={String(answers[String(q.id)] || "")}
                onChange={(e) => setAnswer(e.target.value)}
                maxLength={20000}
              />
            </div>
          )}
          <div className="question-paper-footer">
            <button
              className="btn"
              onClick={() => setIndex(index - 1)}
              disabled={index === 0}
            >
              <ArrowLeft size={16} />
              {t("Previous question") + " "}
            </button>
            {index < total - 1 ? (
              <button
                className="btn primary"
                onClick={() => setIndex(index + 1)}
                disabled={
                  index + 1 >= attempt.questions.length || busy || conflict
                }
              >
                {t("Next question") + " "}
                <ArrowRight size={16} />
              </button>
            ) : (
              <button
                className="btn primary"
                onClick={() => setConfirm(true)}
                disabled={busy || conflict || incompleteRequired}
              >
                <Send size={16} />
                {t("Finish and submit") + " "}
              </button>
            )}
          </div>
        </section>
      </div>
      <button
        className="btn submit-fixed"
        onClick={() => setConfirm(true)}
        disabled={busy || conflict || incompleteRequired}
      >
        <FileCheck2 size={17} />
        {t("Submit") + " "}
      </button>
      {leaveTo !== null && policy.interceptBack && <Modal title={t("Leave the quiz?")} onClose={() => setLeaveTo(null)}>
        <div className="modal-form">
          <p>{t("If you leave before submitting, you start over from the beginning. No attempt is used.")}</p>
          <div className="modal-footer">
            <button className="btn primary" onClick={() => setLeaveTo(null)}>{t("Stay")}</button>
            <button className="btn" onClick={() => leave(leaveTo)}>{t("Leave")}</button>
          </div>
        </div>
      </Modal>}
      {confirm && (
        <Modal
          title={t("Confirm submission")}
          onClose={() => setConfirm(false)}
        >
          <div className="modal-form">
            <p>
              {t("Answered") + " "}
              {answered} / {total}{" "}
              {t("questions. Answers cannot be changed after submission.") +
                " "}
            </p>
            {answered < total && (
              <p className="notice">
                {t(
                  "Some questions are unanswered. You can return to complete them.",
                )}
              </p>
            )}
            <ErrorBox message={error} />
            <div className="modal-footer">
              <button className="btn" onClick={() => setConfirm(false)}>
                {t("Continue answering") + " "}
              </button>
              <button
                className="btn primary"
                onClick={submit}
                disabled={busy || conflict || incompleteRequired}
              >
                {busy ? t("Submitting\u2026") : t("Confirm submission")}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
