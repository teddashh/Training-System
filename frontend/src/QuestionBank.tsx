import BankExchange from "./BankExchange";
import ChoiceOptions from "./ChoiceOptions";
import QuestionAnswer from "./QuestionAnswer";
import { acceptedAnswerText, answerProvided } from "./questionTypes";
import { GradingGuide, GradingGuideEditor } from "./GradingGuide";
import QuestionFigureEditor from "./QuestionFigureEditor";
import QuestionFigure, { QuestionContent, questionPayload } from "./QuestionFigure";
import { useState } from "react";
import { useDirectoryPage } from "./useDirectoryPage";
import { Plus, Search, Pencil, LibraryBig } from "lucide-react";
import { api } from "./api";
import { countLabel, t, useLocale } from "./i18n";
import type { Question } from "./types";
import { Badge, Empty, ErrorBox, Modal, Pagination } from "./ui";
import {languages, programSource, type CodeRun} from './programming';
import {pendingCode, PollProgram} from './ProgramResult';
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

function useBankPage(open: boolean) {
  const [archived, setArchived] = useState(false);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const { data, loading, error, reload } = useDirectoryPage<BankQuestion>('question-bank/', {
    search, archived: String(archived), page, page_size: pageSize,
  }, open);
  return {
    rows: data.results, loading, error, reload, search, archived,
    filter: (term: string) => { setSearch(term); setPage(1); },
    showArchived: (value: boolean) => { setArchived(value); setPage(1); },
    pager: <Pagination page={data.page} pageSize={pageSize} total={data.total} loading={loading} onPage={setPage}
      onPageSize={size => { setPageSize(size); setPage(1); }} label={t('Question pages')}
      countText={countLabel(data.total, 'Page {page} of {pages} · {count} question', 'Page {page} of {pages} · {count} questions')} />,
  };
}

export type BankPage = ReturnType<typeof useBankPage>;
type Trial = {points:number | null; maximum:number; code?:CodeRun};

function TryQuestion({ q, close }: { q: BankQuestion; close: () => void }) {
  const [answer, setAnswer] = useState<string | number | number[]>();
  const [result, setResult] = useState<Trial>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const endpoint = "question-bank/" + q.id + "/check/";
  async function check() {
    setBusy(true);
    setResult(undefined);
    setError("");
    try {
      setResult(await api<Trial>(endpoint, "POST", {answer}, 15000));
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
        {result?.code ? <>
          <PollProgram code={result.code} read={()=>api<Trial>(endpoint+'?id='+encodeURIComponent(result.code!.id),'GET',undefined,15000)}
            apply={setResult}/>
          {result.points !== null && <strong>{result.points} / {result.maximum}</strong>}
          {result.code.status === 'done' && q.explanation && <p className="preserve-lines">{q.explanation}</p>}
        </> : result && <>
          {result.points === null ? <GradingGuide question={q} /> :
            <p className="preserve-lines">{t("Accepted answers")} · {acceptedAnswerText(q)}</p>}
          <strong>{result.points === null ? t("Requires manual grading") : result.points + " / " + result.maximum}</strong>
          {q.explanation && <p className="preserve-lines">{q.explanation}</p>}
        </>}
      </div>
      <div className="modal-footer">
        <button className="btn" onClick={close}>{t("Close")}</button>
        <button className="btn primary" disabled={busy || pendingCode(result?.code) ||
          (q.type==='code' ? !programSource(answer) : !answerProvided(answer))} onClick={check}>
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
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<BankQuestion[]>([]);
  const { rows, loading, error, search, filter, pager, reload } = useBankPage(open);
  function close() { setOpen(false); setSelected([]); filter(''); }
  return (
    <section className="bank-picker">
      <button type="button" className="btn" onClick={() => setOpen(true)} disabled={disabled}>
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
              onChange={(e) => filter(e.target.value)}
            />
            <div className="bank-picker-list" aria-busy={loading}>
              {loading && <p role="status">{t("Loading…")}</p>}
              {rows.map((q) => (
                  <div className="bank-picker-question" key={q.id}>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={selected.some(item => item.id === q.id)}
                      onChange={(e) =>
                        setSelected(
                          e.target.checked
                            ? [...selected, q]
                            : selected.filter(item => item.id !== q.id),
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
              {!loading && !error && !rows.length && (
                <p>
                  {t(search ? "No questions to show" : "Create reusable questions in the question bank first.")}
                </p>
              )}
            </div>
            {pager}
            {error && <div><ErrorBox message={error} /><button type="button" className="btn" onClick={reload}>{t("Try again")}</button></div>}
            <button
              type="button"
              className="btn primary"
              disabled={!selected.length}
              onClick={() => {
                onPractice?.(selected);
                onAdd?.(
                  selected.map((q) => ({
                      description: q.description,
                      type: q.type,
                      options: [...q.options],
                      solution: [...(q.solution || [])],
                      answer_tolerances: [...(q.answer_tolerances || [])],
                      answer_matching: [...(q.answer_matching || [])],
                      points: q.points,
                      partial_grading: q.partial_grading,
                      grading_guide: q.grading_guide,
                      explanation: q.explanation,
                      attachments: q.attachments,
                      allow_file_upload: q.allow_file_upload,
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
  const page = useBankPage(true);
  const { rows, loading, error, search, filter, pager, reload, archived, showArchived } = page;
  const [trial, setTrial] = useState<BankQuestion>();
  const [editing, setEditing] = useState<BankQuestion | null>();
  return (
    <>
      <div className="page-heading">
        <div>

          <h1>{t("Question bank")}</h1>

        </div>
        <div className="heading-actions">
          <BankExchange page={page} />
          <button className="btn primary" onClick={() => setEditing(null)}>
            <Plus size={17} />
            {t("Create question")}
          </button>
        </div>
      </div>
      <div className="toolbar">
        <div className="tabs">
          <button
            className={!archived ? "active" : ""}
            onClick={() => showArchived(false)}
          >
            {t("Active questions")}
          </button>
          <button
            className={archived ? "active" : ""}
            onClick={() => showArchived(true)}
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
            onChange={(e) => filter(e.target.value)}
          />
        </div>
      </div>
      <ErrorBox message={error} />
      {error && <button type="button" className="btn" onClick={reload}>{t("Try again")}</button>}
      {loading && <p role="status">{t("Loading…")}</p>}
      <div className="panel table-panel question-bank-table" aria-busy={loading}>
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
              {rows.map((q) => (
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
        {!loading && !error && !rows.length && (
          <Empty
            title={t("No questions to show")}

          />
        )}
      </div>
      {pager}
      {trial && <TryQuestion q={trial} close={() => setTrial(undefined)} />}
      {editing !== undefined && (
        <BankEditor
          question={editing}
          onClose={() => setEditing(undefined)}
          onSaved={reload}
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
                <option key={value} value={value} disabled={value === 'code' && !languages.length}>
                  {value === 'code' && !languages.length ? t('Programming requires a grading service') : label}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t("Points")}
            <input
              required
              type="number"
              min={0.01}
              step={0.01}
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
