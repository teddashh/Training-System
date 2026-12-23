import {ProgramResult} from './ProgramResult';
import { useEffect, useState } from "react";
import { gradePayload } from "./reportLogic";
import { GradingGuide } from "./GradingGuide";
import { FileButton } from "./ExamFiles";
import { QuestionContent } from "./QuestionFigure";
import { answerText, acceptedAnswerText } from "./questionTypes";
import { t, useLocale } from "./i18n";
import { api } from "./api";
import { Modal, Badge, ErrorBox, Spinner } from "./ui";
import type { Attempt } from "./types";

export function ReviewModal({
  id,
  preview = false,
  onClose,
  onSaved,
}: {
  id: string;
  preview?: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  useLocale();
  const [attempt, setAttempt] = useState<Attempt | null>(null),
    [marks, setMarks] = useState<Record<string, {points: string; feedback: string}>>({}),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    api<Attempt>(`${preview ? "previews" : "results"}/${id}/review/`)
      .then((a) => {
        if (!alive) return;
        setAttempt(a);
        setMarks(
          Object.fromEntries(
            a.questions
              .filter(
                (q) => q.type === "essay" && a.manual_grades[String(q.id)],
              )
              .map((q) => [String(q.id), {points: a.manual_grades[String(q.id)].points?.toString() ?? "", feedback: a.manual_grades[String(q.id)].feedback ?? ""}]),
          ),
        );
      })
      .catch((e) => {
        if (alive) setError(e.message);
      });
    return () => { alive = false; };
  }, [id, preview]);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(`${preview ? "previews" : "results"}/${id}/review/`, "POST", {
        grades: gradePayload(marks),
        answer_revision: attempt?.answer_revision,
        grading_revision: attempt?.grading_revision,
      });
      onSaved();
      onClose();
    } catch (e) {
      setError(t((e as Error).message));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={preview ? t("Inspect test result") : t("Review attempt")}
      closeDisabled={busy}
      onClose={onClose}
      wide
    >
      <form className="modal-form" onSubmit={save}>
        {preview && (
          <p className="notice exam-policy-notice">
            {t(
              "Test grading affects this preview only. Participant records remain unchanged.",
            )}
          </p>
        )}
        {attempt ? (
          <>
            <h3>
              {attempt.title} · {attempt.person}
            </h3>
            {attempt.questions.map((q, i) => (
              <div className="review-question" key={q.id}>
                <div>
                  <Badge tone="neutral">
                    {t("Question") + " "}
                    {i + 1} · {q.points}
                    {" " + t("points") + " "}
                  </Badge>
                  <QuestionContent question={q} />
                {q.type === 'code' && <ProgramResult code={attempt.code_results?.[String(q.id)]}/>}
                  <GradingGuide question={q} />
                  {q.explanation && <p className="preserve-lines">{t("Answer explanation")} · {q.explanation}</p>}
                  {attempt.answer_files?.[String(q.id)] && <FileButton path={"results/" + id + "/questions/" + q.id + "/answer/"}
                    name={attempt.answer_files[String(q.id)].name} />}
                  <p className="review-answer">
                    {answerText(q, attempt.answers[String(q.id)]) ||
                      (!attempt.answer_files?.[String(q.id)] && t("(Unanswered)"))}
                  </p>
                </div>
                {q.type === "essay" ? (
                  <div className="form-grid">
                    <label>
                      {t("Score") + " "}
                      <input
                        type="number"
                        min={0}
                        max={q.points}
                        step="any"
                        required
                        value={marks[String(q.id)]?.points ?? ""}
                        onChange={(e) =>
                          setMarks({
                            ...marks,
                            [String(q.id)]: {
                              ...marks[String(q.id)],
                              points: e.target.value,
                            },
                          })
                        }
                      />
                    </label>
                    <label>
                      {t("Feedback") + " "}
                      <input
                        value={marks[String(q.id)]?.feedback || ""}
                        onChange={(e) =>
                          setMarks({
                            ...marks,
                            [String(q.id)]: {
                              points: marks[String(q.id)]?.points ?? "",
                              feedback: e.target.value,
                            },
                          })
                        }
                      />
                    </label>
                  </div>
                ) : (
                  <div>
                    <small className="muted">
                      {t("Auto-graded \u00B7 Accepted answer:")}
                    </small>
                    <p className="review-answer accepted-answer">
                      {acceptedAnswerText(q)}
                    </p>
                    {attempt.manual_grades[String(q.id)] && (
                      <div className="instructor-feedback">
                        <strong>
                          {t(attempt.manual_grades[String(q.id)].source === "judge" ? "Program grading" : "Imported review")}
                          {attempt.manual_grades[String(q.id)].points !==
                            null &&
                            ` · ${attempt.manual_grades[String(q.id)].points} / ${q.points}`}
                        </strong>
                        <p className="review-answer">
                          {attempt.manual_grades[String(q.id)].feedback}
                        </p>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
            <div className="modal-footer">
              <button type="button" className="btn" disabled={busy} onClick={onClose}>
                {t("Close") + " "}
              </button>
              {attempt.questions.some((q) => q.type === "essay") && (
                <button className="btn primary" disabled={busy}>
                  {busy ? t("Saving\u2026") : t("Save grades & feedback")}
                </button>
              )}
            </div>
          </>
        ) : (
          !error && <Spinner />
        )}
        <ErrorBox message={error} />
      </form>
    </Modal>
  );
}
