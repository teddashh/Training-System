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
          <h2>{t("Sign in")}</h2>
          {idleNotice && <p className="notice" role="status">{t(inactivityMessage)}</p>}
          <SignInMethods entra={entra} onLogin={onLogin} allowPassword={signIn.password} />
          <p className="login-help">
            {t(
              "Need an account? Contact your company training administrator.",
            ) + " "}
            <br />
            {t(
              "Guests with an exam invitation should open their personal link.",
            ) + " "}
          </p>
        </div>
      </div>
    </div>
  );
}
