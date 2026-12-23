import { useState } from "react";
import { api } from "./api";
import { ErrorBox } from "./ui";
import { inactivityMessage } from "./attemptExit";
import { brand, signIn } from "./brand";
import Brand from "./Brand";
import EnvironmentLabel from "./EnvironmentLabel";
import SignInMethods from "./SignInMethods";
import { t, useLocale, LanguagePicker } from "./i18n";
import type { User } from "./types";
export default function Login({
  entra,
  idleNotice = false,
  onLogin,
}: {
  entra: boolean;
  idleNotice?: boolean;
  onLogin: (u: User) => void;
}) {
  useLocale();
  const [creating, setCreating] = useState(false);
  return (
    <div className="login-page">
      <div className="login-story">
        <div className="brand"><Brand /><EnvironmentLabel /></div>
        <div className="login-copy">

          <h1>{brand.title}</h1>

        </div>
        <footer>
          © {new Date().getFullYear()} {brand.organization}
        </footer>
      </div>
      <div className="login-form">
        <div className="login-box">
          <div className="login-mobile-brand"><Brand />{brand.organization !== brand.title && <strong>{brand.organization}</strong>}<EnvironmentLabel /></div>

          <LanguagePicker />
          {signIn.registration && creating ? <Signup onLogin={onLogin} back={() => setCreating(false)} /> : <>
          <h2>{t("Sign in")}</h2>
          {idleNotice && <p className="notice" role="status">{t(inactivityMessage)}</p>}
          <SignInMethods entra={entra} onLogin={onLogin} allowPassword={signIn.password} />
          {signIn.registration ? <button type="button" className="text-btn" onClick={() => setCreating(true)}>
            {t("Create a learner account")}
          </button> : <p className="login-help">
            {t(
              "Need an account? Contact your company training administrator.",
            ) + " "}
            <br />
            {t(
              "Guests with an exam invitation should open their personal link.",
            ) + " "}
          </p>}
          </>}
        </div>
      </div>
    </div>
  );
}

function Signup({onLogin, back}: {onLogin: (user: User) => void; back: () => void}) {
  const [email,setEmail] = useState("");
  const [sent,setSent] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  async function submit(data?: FormData) {
    setBusy(true);
    setError("");
    try {
      if (data && sent) {
        const result = await api<{user:User}>("auth/register/", "POST", {
          email, code:data.get("code"), display_name:data.get("name"),
        });
        onLogin(result.user);
      } else {
        await api("auth/register/", "POST", {email});
        setSent(true);
      }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <>
    <h2>{t("Create a learner account")}</h2>
    <form onSubmit={e => {e.preventDefault(); void submit(new FormData(e.currentTarget));}}>
      <label>{t("Email")}
        <input type="email" autoComplete="email" required maxLength={254} value={email} disabled={busy}
          onChange={e => {setEmail(e.target.value); setSent(false); setError("");}} />
      </label>
      {sent && <>
        <p className="notice" role="status">{t("If your address is eligible, enter the activation code within 10 minutes.")}</p>
        <label>{t("Display name")}<input required name="name" maxLength={100} autoComplete="name"/></label>
        <label>{t("Six-digit verification code")}
          <input name="code" required inputMode="numeric" pattern="[0-9]{6}" autoComplete="one-time-code"/>
        </label>
      </>}
      <ErrorBox message={error}/>
      <button className="btn primary full" disabled={busy}>{sent ? t("Activate account") : t("Send activation code")}</button>
      {sent && <button type="button" className="text-btn" disabled={busy}
        onClick={e => {const code=e.currentTarget.form?.elements.namedItem("code"); if (code instanceof HTMLInputElement) code.value=""; void submit();}}>
        {t("Request another code")}
      </button>}
    </form>
    <button type="button" className="text-btn" disabled={busy} onClick={back}>{t("Back to sign in")}</button>
  </>;
}
