import ChoiceOptions from "./ChoiceOptions";
import QuestionAnswer from "./QuestionAnswer";
import { acceptedAnswerText, answerProvided } from "./questionTypes";
import { GradingGuide, GradingGuideEditor } from "./GradingGuide";
import QuestionFigureEditor from "./QuestionFigureEditor";
import QuestionFigure, { QuestionContent, questionPayload } from "./QuestionFigure";
import { useEffect, useRef, useState } from "react";
import { Plus, Search, Pencil, LibraryBig } from "lucide-react";
import { api } from "./api";
import { countLabel, t, useLocale } from "./i18n";
import type { Question } from "./types";
import { Badge, Empty, ErrorBox, Modal } from "./ui";
import { questionTypes, questionTypeDefaults } from "./questionTypes";
import StructuredQuestionFields from "./StructuredQuestionFields";
import TextAnswerFields from "./TextAnswerFields";
export type BankQuestion = Question & {
  id: number;
  category: string;
  topic?: string;
  tags?: string[];
  language?: string;
  archived: boolean;
};

function labels(q: BankQuestion) {
  return [q.topic, q.language, ...(q.tags || [])].filter(Boolean).join(" · ");
}

function matches(q: BankQuestion, search: string) {
  return [q.description, q.category, labels(q)].join(" ").toLowerCase().includes(search.trim().toLowerCase());
}

function TryQuestion({ q, close }: { q: BankQuestion; close: () => void }) {
  const [answer, setAnswer] = useState<string | number | number[]>();
  const [result, setResult] = useState<{ points: number | null; maximum: number }>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function check() {
    setBusy(true);
    setError("");
    try {
      setResult(await api("question-bank/" + q.id + "/check/", "POST", { answer }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <Modal title={t("Try question")} onClose={close} wide>
    <div className="modal-form">
      <QuestionContent question={q} heading="h2" />
      <QuestionAnswer q={q} answer={answer} busy={busy}
        setAnswer={value => { setAnswer(value); setResult(undefined); setError(""); }} />
      <ErrorBox message={error} />
      <div role="status">
        {result && <>
          {result.points === null ? <GradingGuide question={q} /> :
            <p className="preserve-lines">{t("Accepted answers")} · {acceptedAnswerText(q)}</p>}
          <strong>{result.points === null ? t("Requires manual grading") : result.points + " / " + result.maximum}</strong>
          {q.explanation && <p className="preserve-lines">{q.explanation}</p>}
        </>}
      </div>
      <div className="modal-footer">
        <button className="btn" onClick={close}>{t("Close")}</button>
        <button className="btn primary" disabled={busy || !answerProvided(answer)} onClick={check}>
          {t("Check answer")}
        </button>
      </div>
    </div>
  </Modal>;
}

export function BankPicker({
  onAdd,
  onPractice,
  disabled = false,
}: {
  onAdd?: (questions: Question[]) => void;
  onPractice?: (questions: BankQuestion[]) => void;
  disabled?: boolean;
}) {
  useLocale();
  const [rows, setRows] = useState<BankQuestion[]>([]),
    [selected, setSelected] = useState<number[]>([]),
    [search, setSearch] = useState("");
  const [open, setOpen] = useState(false),
    [error, setError] = useState("");
  const request = useRef(0);
  const [loading, setLoading] = useState(false);
  function close() { request.current++; setOpen(false); setSelected([]); setRows([]); setLoading(false); }
  async function load() {
    if (open) { close(); return; }
    const current = ++request.current;
    setOpen(true); setRows([]); setSelected([]); setError(""); setLoading(true);
    try {
      const result = await api<BankQuestion[]>("question-bank/");
      if (request.current === current) setRows(result.filter(q => !q.archived));
    } catch (e) { if (request.current === current) setError((e as Error).message); }
    finally { if (request.current === current) setLoading(false); }
  }
  return (
    <section className="bank-picker">
      <button type="button" className="btn" onClick={load} disabled={disabled}>
        <LibraryBig size={16} />
        {t(onPractice ? "Select practice questions" : "Add from question bank")}
      </button>
      {open && (
        <Modal
          title={t(onPractice ? "Select practice questions" : "Add from question bank")}
          onClose={close}
          wide
        >
          <div className="bank-picker-body">
            <input
              aria-label={t("Search question bank")}
              placeholder={t("Search question bank")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <div className="bank-picker-list">
              {rows
                .filter(q => matches(q, search))
                .map((q) => (
                  <div className="bank-picker-question" key={q.id}>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={selected.includes(q.id)}
                      onChange={(e) =>
                        setSelected(
                          e.target.checked
                            ? [...selected, q.id]
                            : selected.filter((id) => id !== q.id),
                        )
                      }
                    />
                    <span>
                      <span className="preserve-lines">{q.description}</span>
                      <small className="cell-note">
                        {[q.category, labels(q)].filter(Boolean).join(" · ")} · {countLabel(q.points, "{count} point", "{count} points")}
                      </small>
                    </span>
                  </label>
                  <QuestionFigure question={q} />
                  </div>
                ))}
              {!loading && !rows.length && (
                <p>
                  {t("Create reusable questions in the question bank first.")}
                </p>
              )}
            </div>
            <div className="bank-picker-error"><ErrorBox message={error} /></div>
            <button
              type="button"
              className="btn primary"
              disabled={!selected.length}
              onClick={() => {
                if (onPractice) onPractice(rows.filter(q => selected.includes(q.id)));
                onAdd?.(
                  rows
                    .filter((q) => selected.includes(q.id))
                    .map((q) => ({
                      description: q.description,
                      type: q.type,
                      options: [...q.options],
                      solution: [...(q.solution || [])],
                      answer_tolerances: [...(q.answer_tolerances || [])],
                      answer_matching: [...(q.answer_matching || [])],
                      points: q.points,
                      grading_guide: q.grading_guide,
                      explanation: q.explanation,
                      figure: q.figure,
                      figure_alt: q.figure_alt,
                      figure_caption: q.figure_caption,
                    })),
                );
                close();
              }}
            >
              {t("Add selected questions")} ({selected.length})
            </button>
            <p className="notice">
              {t(
                onPractice ? "Practice answers are revealed after each check. Select questions separate from the exam." :
                "Questions are copied into this exam. Later bank edits do not change existing exams or attempts.",
              )}
            </p>
          </div>
        </Modal>
      )}
    </section>
  );
}

export default function QuestionBank() {
  useLocale();
  const [rows, setRows] = useState<BankQuestion[]>([]),
    [search, setSearch] = useState(""),
    [archived, setArchived] = useState(false);
  const [trial, setTrial] = useState<BankQuestion>();
  const [editing, setEditing] = useState<BankQuestion | null | undefined>(),
    [error, setError] = useState("");
  const load = () =>
    api<BankQuestion[]>("question-bank/")
      .then(setRows)
      .catch((e) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);
  const visible = rows.filter(
    (q) =>
      q.archived === archived &&
      matches(q, search),
  );
  return (
    <>
      <div className="page-heading">
        <div>

          <h1>{t("Question bank")}</h1>

        </div>
        <button className="btn primary" onClick={() => setEditing(null)}>
          <Plus size={17} />
          {t("Create question")}
        </button>
      </div>
      <div className="toolbar">
        <div className="tabs">
          <button
            className={!archived ? "active" : ""}
            onClick={() => setArchived(false)}
          >
            {t("Active questions")}
          </button>
          <button
            className={archived ? "active" : ""}
            onClick={() => setArchived(true)}
          >
            {t("Archived")}
          </button>
        </div>
        <div className="search-field">
          <Search size={16} />
          <input
            aria-label={t("Search question bank")}
            placeholder={t("Search question bank")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>
      <ErrorBox message={error} />
      <div className="panel table-panel question-bank-table">
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>{t("Question")}</th>
                <th>{t("Category")}</th>
                <th>{t("Question type")}</th>
                <th>{t("Points")}</th>
                <th>{t("Actions")}</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((q) => (
                <tr key={q.id}>
                  <td data-label={t("Question")} className="bank-description"><QuestionContent question={q} heading="span" /></td>
                  <td data-label={t("Category")}>
                    <Badge tone="blue">{q.category}</Badge>
                    <small className="cell-note">{labels(q)}</small>
                  </td>
                  <td data-label={t("Question type")}>
                    {questionTypes().find(([key]) => key === q.type)?.[1]}
                  </td>
                  <td data-label={t("Points")}>{q.points}</td>
                  <td data-label={t("Actions")}>
                    <button className="text-btn" onClick={() => setTrial(q)}>{t("Try question")}</button>
                    <button className="text-btn" onClick={() => setEditing(q)}>
                      <Pencil size={14} />
                      {t("Edit")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!visible.length && (
          <Empty
            title={t("No questions to show")}

          />
        )}
      </div>
      {trial && <TryQuestion q={trial} close={() => setTrial(undefined)} />}
      {editing !== undefined && (
        <BankEditor
          question={editing}
          onClose={() => setEditing(undefined)}
          onSaved={load}
        />
      )}
    </>
  );
}

function BankEditor({
  question,
  onClose,
  onSaved,
}: {
  question: BankQuestion | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  useLocale();
  const [uploads, setUploads] = useState(0);
  const [tags, setTags] = useState(question?.tags?.join(", ") || "");
  const [draft, setDraft] = useState<Omit<BankQuestion, "id">>(
    question || {
      description: "",
      type: "single",
      options: ["", ""],
      solution: [0],
      points: 10,
      category: t("General training"),
      archived: false,
    },
  );
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  function patch(values: Partial<typeof draft>) {
    setDraft((d) => ({ ...d, ...values }));
  }
  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (uploads) return;
    setBusy(true);
    setError("");
    try {
      await api(
        question ? `question-bank/${question.id}/` : "question-bank/",
        question ? "PATCH" : "POST",
        { ...questionPayload(draft), tags: tags.split(/[,，]/).map(tag => tag.trim()).filter(Boolean) },
      );
      onSaved();
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={question ? t("Edit question") : t("Create question")}
      onClose={onClose}
      wide
    >
      <form className="modal-form" onSubmit={save}>
        <div className="form-grid">
          <label>
            {t("Category")}
            <input
              required
              maxLength={100}
              value={draft.category}
              onChange={(e) => patch({ category: e.target.value })}
            />
          </label>
          <label>
            {t("Question type")}
            <select
              value={draft.type}
              onChange={(e) => {
                const type = e.target.value as Question["type"];
                patch(questionTypeDefaults(type));
              }}
            >
              {questionTypes().map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t("Points")}
            <input
              required
              type="number"
              min={1}
              max={10000}
              value={draft.points}
              onChange={(e) => patch({ points: Number(e.target.value) })}
            />
          </label>
          <label>{t("Topic")}
            <input maxLength={100} value={draft.topic || ""} onChange={e => patch({ topic: e.target.value })} />
          </label>
          <label>{t("Question language")}
            <select value={draft.language || ""} onChange={e => patch({ language: e.target.value })}>
              <option value="">{t("Unspecified")}</option>
              <option value="en">English</option>
              <option value="zh-TW">繁體中文</option>
              <option value="es">Español</option>
            </select>
          </label>
          <label>{t("Tags separated by commas")}
            <input value={tags} onChange={e => setTags(e.target.value)} />
          </label>
        </div>
        <label>
          {t("Question text")}
          <textarea
            required
            rows={4}
            value={draft.description}
            onChange={(e) => patch({ description: e.target.value })}
          />
        </label>
        <QuestionFigureEditor question={draft} onChange={patch}
          onBusyChange={delta => setUploads(current => current + delta)} />
        {(draft.type === "single" || draft.type === "multiple") && (
          <ChoiceOptions question={draft} onChange={patch} />
        )}
        {draft.type === "short" && (
          <TextAnswerFields question={draft} onChange={patch} />
        )}
        <StructuredQuestionFields question={draft} onChange={patch} />
        <GradingGuideEditor question={draft} onChange={patch} />
        {question && (
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={draft.archived}
              onChange={(e) => patch({ archived: e.target.checked })}
            />
            {t("Archive this question")}
          </label>
        )}
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button type="button" className="btn" onClick={onClose}>
            {t("Cancel")}
          </button>
          <button className="btn primary" disabled={busy || uploads > 0}>
            {busy ? t("Saving…") : t("Save question")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
