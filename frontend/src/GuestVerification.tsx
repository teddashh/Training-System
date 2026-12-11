import {useState} from 'react';
import {api} from './api';
import {t,useLocale,LanguagePicker} from './i18n';
import Brand from './Brand';
import EnvironmentLabel from './EnvironmentLabel';
import {ErrorBox} from './ui';
import type {Guest,GuestChallenge,GuestEmailEntry} from './types';

export default function GuestVerification<T = Guest>({
  challenge,
  onVerified,
}: {
  challenge: GuestChallenge | GuestEmailEntry;
  onVerified: (guest: T) => void;
}) {
  useLocale();
  const emailEntry = "email_required" in challenge;
  const [email, setEmail] = useState("");
  const [sentEmail, setSentEmail] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function sendCode() {
    setBusy(true);
    setError("");
    try {
      await api("guest/email/request/", "POST", emailEntry ? { email } : {});
      setSentEmail(email);
      setSent(true);
      setCode("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function verify(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onVerified(await api<T>("guest/email/verify/", "POST", { code }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="guest-page">
      <LanguagePicker />
      <div className="guest-brand">
        <Brand horizontal />
        <EnvironmentLabel />
      </div>
      <div className="guest-card">
        <h1>{t(emailEntry ? "Enter your email to continue" : "Verify your email to continue")}</h1>
        <h2>{challenge.title}</h2>
        {!emailEntry && <p>
          {t("A code will be sent to {email}.", {
            email: challenge.email_hint,
          })}
        </p>}
        {emailEntry && <form id="guest-email-request" className="modal-form" onSubmit={(e) => { e.preventDefault(); void sendCode(); }}>
          <label>
            {t("Email")}
            <input
              type="email"
              autoComplete="email"
              required
              disabled={busy}
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                setSent(false);
                setSentEmail("");
                setCode("");
                setError("");
              }}
            />
          </label>
        </form>}
        <p className="notice">
          {t(
            "Verification does not use an exam attempt. Codes expire in 10 minutes and allow five incorrect entries.",
          )}
        </p>
        <button className="btn full" type={emailEntry ? "submit" : "button"}
          form={emailEntry ? "guest-email-request" : undefined}
          onClick={emailEntry ? undefined : sendCode} disabled={busy}>
          {sent ? t("Send a new code") : t("Send verification code")}
        </button>
        {sent && (
          <form className="modal-form" onSubmit={verify}>
            <p role="status">
              {emailEntry
                ? t("A verification code has been sent to {email}.", { email: sentEmail })
                : t("A verification code has been sent to the invited recipient.")}
            </p>
            <label>
              {t("Six-digit verification code")}
              <input
                required
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]{6}"
                maxLength={6}
                value={code}
                onChange={(e) => setCode(e.target.value)}
              />
            </label>
            <button className="btn primary full" disabled={busy}>
              {busy ? t("Processing…") : t("Verify and continue")}
            </button>
          </form>
        )}
        <ErrorBox message={error} />
      </div>
    </div>
  );
}
