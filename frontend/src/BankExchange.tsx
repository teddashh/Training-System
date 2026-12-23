import { useState } from "react";
import { ArrowLeftRight } from "lucide-react";
import { api, downloadFile } from "./api";
import { countLabel, t, useLocale } from "./i18n";
import type { BankPage, BankQuestion } from "./QuestionBank";
import { acceptedAnswerText, questionTypes } from "./questionTypes";
import { ErrorBox, Modal } from "./ui";

type Preview = { token: string; items: (Omit<BankQuestion, "id"> & { thumbnail?: string })[] };

function FileDialog({ page, close, saved }: {
  page: BankPage;
  close: () => void;
  saved: (count: number) => void;
}) {
  const [exporting, setExporting] = useState(false);
  const [kind, setKind] = useState("zip");
  const [schema, setSchema] = useState("bank");
  const [selected, setSelected] = useState<number[]>([]);
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const questions = page.rows;
  const pageSelection = [...new Set([...selected, ...questions.map(q => q.id)])];

  function switchMode(next: boolean) {
    setExporting(next);
    setFile(undefined);
    setPreview(undefined);
    setError("");
  }
  async function run(mode: "template" | "export" | "preview" | "apply") {
    setBusy(true);
    setError("");
    try {
      if (mode === "template" || mode === "export") {
        const query = new URLSearchParams({mode, kind, schema});
        if (mode === "export") query.set("ids", selected.join(","));
        await downloadFile(`question-bank/exchange/?${query}`, `${schema}-${mode}.${kind}`);
      } else if (file) {
        const body = new FormData();
        body.set("file", file);
        body.set("mode", mode);
        if (mode === "preview") {
          setPreview(await api<Preview>("question-bank/exchange/", "POST", body, 45000));
        } else if (preview) {
          body.set("token", preview.token);
          const result = await api<{count: number}>("question-bank/exchange/", "POST", body, 45000);
          saved(result.count);
        }
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={t("Question files")} onClose={close} closeDisabled={busy} wide>
    <div className="modal-form" aria-busy={busy}>
      <div className="tabs">
        <button className={exporting ? "" : "active"} aria-pressed={!exporting} disabled={busy || !exporting}
          onClick={() => switchMode(false)}>{t("Import questions")}</button>
        <button className={exporting ? "active" : ""} aria-pressed={exporting} disabled={busy || exporting}
          onClick={() => switchMode(true)}>{t("Export questions")}</button>
      </div>
      <div className="form-grid">
        <label>{t("Question format")}
          <select value={schema} onChange={e => setSchema(e.target.value)} disabled={busy}>
            <option value="bank">{t("Question bank")}</option>
            <option value="yaksh">Yaksh</option>
          </select>
        </label>
        <label>{t("File type")}
          <select value={kind} onChange={e => setKind(e.target.value)} disabled={busy}>
            <option value="zip">ZIP</option>
            <option value="yaml">YAML</option>
          </select>
        </label>
      </div>
      <p>{t("Use Question bank ZIP to keep figures and all grading rules. Yaksh exports only compatible choice, number and text questions.")}</p>
      {exporting ? <>
        <div className="heading-actions">
          <input type="search" aria-label={t("Search question bank")} placeholder={t("Search question bank")}
            value={page.search} onChange={e => page.filter(e.target.value)} disabled={busy} />
          <button className="btn" disabled={busy || !questions.length || pageSelection.length > 200}
            onClick={() => setSelected(pageSelection)}>{t("Select this page")}</button>
          <button className="btn" disabled={busy || !selected.length} onClick={() => setSelected([])}>{t("Clear selection")}</button>
          <span role="status">{t("{count} of 200 selected", {count: selected.length})}</span>
        </div>
        <div className="bank-picker-list">
          {questions.map(q => <label className="checkbox" key={q.id}>
            <input type="checkbox" checked={selected.includes(q.id)}
              disabled={busy || (selected.length >= 200 && !selected.includes(q.id))}
              onChange={e => setSelected(e.target.checked ? [...selected, q.id] : selected.filter(id => id !== q.id))} />
            <span className="preserve-lines">{q.description}
              <small className="cell-note">{[q.category, q.topic, q.language, ...(q.tags || [])].filter(Boolean).join(" · ")}</small>
            </span>
          </label>)}
          {!page.loading && !page.error && !questions.length && <p>{t("No matching questions.")}</p>}
        </div>
        <ErrorBox message={page.error} />
        {page.pager}
      </> : <>
        <button className="btn" disabled={busy} onClick={() => run("template")}>{t("Download template")}</button>
        <label>{t("Upload YAML or ZIP (up to 200 questions, 12 MiB)")}
          <input type="file" accept=".yaml,.yml,.zip" disabled={busy}
            onChange={e => { setFile(e.target.files?.[0]); setPreview(undefined); setError(""); }} />
        </label>
        {preview && <>
          <strong role="status">{t("Review {count} questions. Import creates new copies.", {count: preview.items.length})}</strong>
          <div className="bank-picker-list">
            {preview.items.map((q, index) => <section key={index} className="preserve-lines">
              <strong>{q.description}</strong>
              <small className="cell-note">{[questionTypes().find(([kind]) => kind === q.type)?.[1],
                countLabel(q.points, "{count} point", "{count} points"), q.archived && t("Archived"),
                q.category, q.topic, q.language, ...(q.tags || [])].filter(Boolean).join(" · ")}</small>
              {q.allow_file_upload && <p>{t("Accept a file as an answer")}</p>}
              {q.attachments?.map(item => <p key={item.key}>{item.name} · {item.hidden ? t("Hidden fixture") : t("Learner attachment")}</p>)}
              {q.thumbnail && <figure><img src={q.thumbnail} alt={q.figure_alt} /><figcaption>{q.figure_caption}</figcaption></figure>}
              {q.options?.length > 0 && <p>{q.options.join(" · ")}</p>}
              <small>{q.type === "essay" ? t("Grading guide") : t("Accepted answers")}</small>
              <p>{q.type === "essay" ? q.grading_guide : acceptedAnswerText(q)}</p>
              {q.explanation && <p>{q.explanation}</p>}
            </section>)}
          </div>
        </>}
      </>}
      <ErrorBox message={error} />
      <div className="modal-footer">
        <button className="btn" onClick={close} disabled={busy}>{t("Close")}</button>
        {exporting ?
          <button className="btn primary" disabled={busy || !selected.length} onClick={() => run("export")}>{t("Export selection")}</button>
          : <button className="btn primary" disabled={busy || !file}
              onClick={() => run(preview ? "apply" : "preview")}>{preview ? t("Confirm import") : t("Preview import")}</button>}
      </div>
    </div>
  </Modal>;
}

export default function BankExchange({ page }: { page: BankPage }) {
  useLocale();
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(0);
  return <>
    {!!count && <span role="status">{t("Imported {count} questions.", {count})}</span>}
    <button className="btn" onClick={() => { setOpen(true); setCount(0); }}>
      <ArrowLeftRight size={16} />{t("Import or export questions")}
    </button>
    {open && <FileDialog page={page} close={() => setOpen(false)}
      saved={total => { setCount(total); setOpen(false); page.reload(); }} />}
  </>;
}
