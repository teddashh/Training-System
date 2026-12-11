import { examDuration } from "./examDuration";
import TimeDisplay from "./TimeDisplay";
import type { Exam } from "./types";
import { countLabel, t, useLocale } from "./i18n";
import { Badge, Empty } from "./ui";
import { ExamLearnerActions } from "./AssessmentBlock";
import { orderMyExams } from "./myExamsOrder";
import { RetryCountdown, RetryMessage } from "./RetryAvailability";
import RetryPolicy from "./RetryPolicy";

export default function MyExams({exams}: {exams: Exam[]}) {
  const locale = useLocale();
  const available = orderMyExams(exams.filter(e => e.available_to_me), Date.now());
  return <>
    <div className="page-heading"><h1>{t("My Exams")}</h1></div>
    {!available.length && <Empty title={t("No exams available")} />}
    {available.length > 0 && <div className="personal-section exam-list">
        {available.map(exam => <RetryCountdown value={exam} key={exam.id}>{status => <article className="exam-card">
          <div className="exam-main">
            <h3>{exam.title}</h3>
            {exam.course_links.length > 0 && <p>{exam.course_links.map(c => c.title).join(" · ")}</p>}
            <p className="muted">{countLabel(exam.question_count, '{count} question', '{count} questions')} · {examDuration(exam.duration_minutes, t)} · {t('Passing score')}: {exam.pass_score} · {countLabel(exam.attempts_remaining, "{count} attempt remaining", "{count} attempts remaining")}</p>
            {exam.assignment_due_at && <p>{t("Due")}<TimeDisplay start={exam.assignment_due_at}/></p>}
            {exam.last_result?.status === 'pending_review' && <p><Badge tone="purple">{t('Awaiting grading')}</Badge></p>}
            {exam.last_result?.score !== null && exam.last_result?.score !== undefined && <p>{t("Last score: {score}", {score: exam.last_result.score})} {exam.last_result.passed !== null && <Badge tone={exam.last_result.passed ? "teal" : "amber"}>{t(exam.last_result.passed ? "Passed" : "Not passed")}</Badge>}</p>}
            <RetryPolicy value={exam} compact/>
            <RetryMessage value={exam} status={status}/>
          </div>
          <div className="exam-actions">
            <ExamLearnerActions exam={exam} status={status} personal/>
          </div>
        </article>}</RetryCountdown>)}
      </div>}
  </>;
}
