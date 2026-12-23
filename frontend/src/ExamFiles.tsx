import "./examFiles.css";
import { useEffect, useRef, useState } from "react";
import { api, downloadFile } from "./api";
import { attemptRunHeaders } from "./attemptRun";
import { LanguagePicker, t, useLocale } from "./i18n";
import { ErrorBox } from "./ui";
import type { Attempt, Attachment, Question } from "./types";

const accept = ".pdf,.txt,.csv,.jpg,.jpeg,.png,.webp";
const limits = "PDF, UTF-8 TXT or CSV, PNG, JPEG or WebP. Up to 5 MiB.";

export function FileButton({path, name, headers}: {path: string; name: string; headers?: Record<string,string>}) {
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  if (import.meta.env.STATIC_DEMO) return null;
  return <span>
    <button type="button" className="btn" disabled={busy} onClick={async () => {
      setBusy(true); setError("");
      try { await downloadFile(path, name, headers); }
      catch (reason) { setError((reason as Error).message); }
      finally { setBusy(false); }
    }}>{name}</button>
    <ErrorBox message={error} />
  </span>;
}

export function AttachmentEditor({question, onChange, onBusyChange}: {
  question: Question; onChange: (data: Partial<Question>) => void; onBusyChange: (delta: number) => void;
}) {
  useLocale();
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [hidden, setHidden] = useState(false);
  const change = useRef(onChange);
  change.current = onChange;
  const files = question.attachments || [];
  async function add(file: File) {
    setError(""); setBusy(true); onBusyChange(1);
    const form = new FormData();
    form.append("file", file);
    form.append("hidden", String(hidden));
    try {
      const added = await api<Attachment[]>("question-attachments/", "POST", form, 60000);
      const next = [...files, ...added];
      if (next.length > 10 || new Set(next.map(f => f.name.toLowerCase())).size !== next.length)
        throw new Error(t("Choose up to 10 distinct attachments from your own files."));
      change.current({attachments: next});
      setHidden(false);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); onBusyChange(-1); }
  }
  if (import.meta.env.STATIC_DEMO)
    return <p className="muted">{t("Private attachments and phone uploads require a training server.")}</p>;
  return <section className="exam-files">
    {question.type === "essay" && <label className="checkbox">
      <input type="checkbox" checked={!!question.allow_file_upload}
        onChange={e => onChange({allow_file_upload: e.target.checked})} />
      {t("Accept a file as an answer")}
    </label>}
    <label className="checkbox"><input type="checkbox" checked={hidden} disabled={busy}
      onChange={e => setHidden(e.target.checked)} />{t("Hide the next upload from learners")}</label>
    <label>{t("Upload question attachment")}
      <input type="file" accept={accept + ",.zip"} disabled={busy || files.length >= 10}
        onChange={e => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void add(file); }} />
    </label>
    <p className="muted">{t(limits)} {t("Flat ZIPs expand automatically. Up to 10 files per question.")}</p>
    {files.map(file => <div className="file-actions" key={file.key}>
      <FileButton path={"question-attachments/" + file.key + "/"} name={file.name} />
      <span>{file.hidden ? t("Hidden fixture") : t("Learner attachment")}</span>
      <button className="text-btn" type="button" disabled={busy}
        onClick={() => onChange({attachments: files.filter(row => row.key !== file.key)})}>{t("Remove")}</button>
    </div>)}
    <ErrorBox message={error} />
  </section>;
}

type Grant = {url: string; code: string; expires_at: string};
type UploadStatus = { pending: boolean; file: {name: string; uploaded_at: string} | null };

export function AnswerUpload({attempt, question, disabled, onBusy, changed}: {
  attempt: Attempt; question: Question; disabled: boolean; onBusy: (busy: boolean) => void; changed: () => void;
}) {
  useLocale();
  const [grant, setGrant] = useState<Grant>();
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const headers = {...attemptRunHeaders(attempt.id), "X-Attempt-Reopen": String(attempt.reopen_count || 0)};
  const base = "attempts/" + attempt.id + "/questions/" + question.id + "/";
  const file = attempt.answer_files?.[String(question.id)];
  const latest = useRef({changed, headers});
  latest.current = {changed, headers};
  useEffect(() => {
    onBusy(busy || !!grant);
    return () => onBusy(false);
  }, [busy, grant, onBusy]);
  useEffect(() => {
    if (!grant || disabled) return;
    let active = true;
    let timer: number;
    async function check() {
      try {
        const status = await api<UploadStatus>(base + "phone/", "GET", undefined, 10000, latest.current.headers);
        if (!active) return;
        setError("");
        if (!status.pending) {
          setGrant(undefined);
          if (!status.file || status.file.uploaded_at === file?.uploaded_at)
            setError(t("This code expired or was cancelled. Create a new code."));
          latest.current.changed();
          return;
        }
      } catch (reason) {
        if (!active) return;
        setError((reason as Error).message);
      }
      timer = window.setTimeout(check, 2500);
    }
    timer = window.setTimeout(check, 1500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [base, grant, disabled, file?.uploaded_at]);
  async function write(route: "phone/" | "answer/", method: "POST" | "DELETE", upload?: File) {
    setBusy(true); setError("");
    const form = new FormData();
    if (upload) form.append("file", upload);
    try {
      const data = await api<Grant>(base + route, method, upload ? form : undefined, 60000, headers);
      if (route === "phone/" && method === "POST") setGrant(data);
      else { setGrant(undefined); changed(); }
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <section className="exam-files">
    {question.attachments?.map(item => <FileButton key={item.key} name={item.name}
      path={attempt.preview_mode ? "question-attachments/" + item.key + "/" : base + "attachments/" + item.key + "/"}
      headers={headers} />)}
    {question.allow_file_upload && (attempt.preview_mode ? <p>{t("File answers are available during a real exam.")}</p> : <>
      <label>{t("Upload answer file")}
        <input type="file" accept={accept} disabled={disabled || busy || !!grant}
          onChange={e => { const next = e.target.files?.[0]; e.target.value = ""; if (next) void write("answer/", "POST", next); }} />
      </label>
      <p className="muted">{t(limits)} {t("A new upload replaces your current file.")}</p>
      {file && <div className="file-actions" role="status">
        <FileButton path={base + "answer/"} name={file.name} headers={headers} />
        <button className="text-btn" type="button" disabled={disabled || busy || !!grant}
          onClick={() => write("answer/", "DELETE")}>{t("Remove")}</button>
      </div>}
      {attempt.seb_required ? <p className="muted">{t("Phone uploads are unavailable in Safe Exam Browser.")}</p> : grant ? <>
        <img className="phone-qr" src={grant.code} alt={t("Single-use upload code")} />
        <p>{t("Scan with your phone. Keep this code private. Expires at {time}.",
          {time: new Date(grant.expires_at).toLocaleTimeString()})}</p>
        <div className="file-actions">
          <a target="_blank" rel="noopener noreferrer" href={grant.url}>{t("Open phone upload")}</a>
          <button className="btn" type="button" disabled={busy} onClick={() => write("phone/", "DELETE")}>{t("Cancel code")}</button>
        </div>
      </> : <button className="btn" type="button" disabled={disabled || busy} onClick={() => write("phone/", "POST")}>
        {t("Upload from phone")}
      </button>}
      <ErrorBox message={error} />
    </>)}
  </section>;
}

export function PhoneAnswer() {
  useLocale();
  const [token] = useState(() => location.hash.slice(1));
  const [file, setFile] = useState<File>();
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [sent, setSent] = useState(false);
  useEffect(() => { history.replaceState(null, "", location.pathname); }, []);
  async function upload() {
    if (!file || busy) return;
    const form = new FormData();
    form.append("token", token);
    form.append("file", file);
    setBusy(true); setError("");
    try {
      await api("answer-upload/", "POST", form, 60000);
      setSent(true);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  if (import.meta.env.STATIC_DEMO)
    return <main className="panel">{t("Private attachments and phone uploads require a training server.")}</main>;
  return <main className="panel exam-files phone-answer">
    <LanguagePicker />
    <h1>{t("Upload from phone")}</h1>
    {sent ? <p role="status">{t("File received. Return to the exam.")}</p> : !token ?
      <p>{t("Scan the code in your exam to upload a file.")}</p> : <>
      <p>{t(limits)} {t("A new upload replaces your current file.")}</p>
      <label>{t("Upload answer file")}<input type="file" disabled={busy} accept={accept}
        onChange={e => setFile(e.target.files?.[0])} /></label>
      <button className="btn primary" type="button" disabled={busy || !file} onClick={upload}>{t("Send file")}</button>
      <ErrorBox message={error} />
    </>}
  </main>;
}
