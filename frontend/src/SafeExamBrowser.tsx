import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { LanguagePicker, t, useLocale } from "./i18n";
import { appPath } from "./paths";
import { ErrorBox, Modal, Spinner } from "./ui";
import type { Exam } from "./types";

type Policy = {mode: "off" | "generated" | "custom"; revision: number; launch_url: string};

function DownloadSettings({id}: {id: number}) {
  return <a className="btn" href={appPath("/api/exams/" + id + "/seb/download/")} download>
    {t("Download exam settings (.seb)")}
  </a>;
}

export function BrowserNotice({id}: {id: number}) {
  return <section className="form-section">
    <strong>{t("Safe Exam Browser required")}</strong>
    <p>{t("Open the downloaded settings in Safe Exam Browser. Sign in there or enter your original invitation link.")}</p>
    <DownloadSettings id={id} />
  </section>;
}

export function BrowserPolicy({exam, demo, close, saved}: {
  exam: Exam; demo: boolean; close: () => void; saved: () => void;
}) {
  useLocale();
  const path = "exams/" + exam.id + "/seb/";
  const [policy, setPolicy] = useState<Policy>();
  const [mode, setMode] = useState<Policy["mode"]>("off");
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  useEffect(() => {
    if (demo) return;
    let active = true;
    api<Policy>(path, "GET", undefined, 15000).then(value => {
      if (active) { setPolicy(value); setMode(value.mode); }
    }).catch(reason => { if (active) setError(reason.message); });
    return () => { active = false; };
  }, [path, demo]);
  async function publish(form: HTMLFormElement) {
    if (!policy || busy || demo) return;
    setBusy(true); setError("");
    const data = new FormData(form);
    data.set("revision", String(policy.revision));
    const secret = form.elements.namedItem("config_key");
    if (secret instanceof HTMLInputElement) secret.value = "";
    try {
      await api(path, "POST", data, 30000);
      saved(); close();
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title={t("Safe Exam Browser")} onClose={close} closeDisabled={busy}>
    {demo ? <p className="notice">{t("Safe Exam Browser is disabled in the demo. Never enter a Config Key here.")}</p> :
      <form className="modal-form" autoComplete="off" onSubmit={event => {
        event.preventDefault(); event.stopPropagation(); void publish(event.currentTarget);
      }}>
        <h3>{exam.title}</h3>
        {!policy && !error && <Spinner />}
        {policy && <>
          <label>{t("Browser policy")}
            <select value={mode} name="mode" disabled={busy} onChange={e => setMode(e.target.value as Policy["mode"])}>
              <option value="off">{t("No browser restriction")}</option>
              <option value="generated">{t("Generate exam settings")}</option>
              <option value="custom">{t("Publish a password-protected .seb file")}</option>
            </select>
          </label>
          {mode !== "off" && <>
            <p>{t("Only valid SEB requests can open or update this exam. Direct file answers are supported. Phone uploads are disabled.")}</p>
            <p className="muted">{t("Test the settings on each device before the exam. This check does not provide proctoring.")}</p>
          </>}
          {mode === "custom" && <>
            <label>{t("Start URL for the SEB configuration tool")}
              <input readOnly value={policy.launch_url} onFocus={e => e.target.select()} />
            </label>
            <p className="muted">{t("Enable Browser & Config Keys in the exam settings. Share the password separately.")}</p>
            <label>{t("Password-protected exam file (up to 1 MiB)")}
              <input type="file" name="file" required disabled={busy} accept=".seb" />
            </label>
            <label>{t("Config Key")}
              <input type="password" name="config_key" autoComplete="new-password" required disabled={busy}
                minLength={64} maxLength={64} pattern="[a-fA-F0-9]{64}" />
            </label>
            <p className="muted">{t("Saving replaces both the file and the key. The server cannot inspect encrypted settings.")}</p>
          </>}
          {policy.mode !== "off" && <div>
            <p>{t("Currently published settings")}</p>
            <DownloadSettings id={exam.id} />
          </div>}
        </>}
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={close}>{t("Cancel")}</button>
          <button className="btn primary" type="submit" disabled={busy || !policy}>{t("Save browser policy")}</button>
        </div>
      </form>}
  </Modal>;
}

export function BrowserEntry({id, go}: {id: string; go: (path: string) => void}) {
  useLocale();
  const invite = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  function openInvitation() {
    try {
      const link = new URL(invite.current!.value.trim());
      if (link.origin !== location.origin || link.username || link.password || link.search ||
          ![appPath("/invite"), appPath("/join")].includes(link.pathname) || link.hash.length < 2)
        throw new Error();
      invite.current!.value = "";
      // Keep the invitation in the fragment. The standard flow still verifies the visitor.
      window.location.replace(link.href);
    } catch { setError(t("Enter an invitation link for this site.")); }
  }
  return <main className="guest-page">
    <LanguagePicker />
    <div className="guest-card">
      <h1>{t("Safe Exam Browser")}</h1>
      <button type="button" className="btn primary" onClick={() => go("/exams?exam=" + id + "&action=start")}>
        {t("Continue with an account")}
      </button>
      <form className="modal-form" autoComplete="off" onSubmit={event => { event.preventDefault(); openInvitation(); }}>
        <label>{t("Original invitation link")}
          <input ref={invite} type="password" autoComplete="off" required maxLength={4096} />
        </label>
        <button type="submit" className="btn">{t("Open invitation")}</button>
      </form>
      <ErrorBox message={error} />
    </div>
  </main>;
}
