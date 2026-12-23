import RetryPolicy from './RetryPolicy';
import { examStyle } from "./examStyle";
import TimeDisplay from "./TimeDisplay";
import { countLabel, t, useLocale } from "./i18n";
import type { Exam } from "./types";
import { RetryNotice } from "./RetryAvailability";
import { BrowserNotice } from "./SafeExamBrowser";
import ExamPolicyNotice from "./ExamPolicyNotice";

export default function ExamBudget({ exam }: { exam: Exam }) {
  useLocale();
  return (
    <div className="exam-budget-info">
      <strong>
        {countLabel(exam.attempts_remaining, "{count} new attempt remaining", "{count} new attempts remaining")}
      </strong>
      <span>
        {t(exam.effective_attempt_limit === 1 ? "{used} of {limit} attempt used" : "{used} of {limit} attempts used", {
          used: exam.round_attempts_used ?? exam.attempts_used,
          limit: exam.effective_attempt_limit,
        })}
      </span>
      {examStyle(exam.style) === "standard" && exam.active_attempt_id && <p>{t("Resuming uses no extra attempt.")}</p>}
      {exam.extra_expires_at && !exam.active_attempt_id &&
        <small>{t("Start the extra attempt before")} <TimeDisplay start={exam.extra_expires_at}/></small>}
      <RetryPolicy value={exam} compact />
      <RetryNotice value={exam} />
      {exam.seb_required && <BrowserNotice id={exam.id} />}
      <ExamPolicyNotice value={exam} />
      {exam.starts_at && (
        <small>
          {t("Exam opens at")}: <TimeDisplay start={exam.starts_at}/>
        </small>
      )}
      {exam.ends_at && (
        <small>
          {t("Exam closes at")}: <TimeDisplay start={exam.ends_at}/>
        </small>
      )}
    </div>
  );
}
