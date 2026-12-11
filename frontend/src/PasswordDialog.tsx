import { useState } from "react";
import { CheckCircle2 } from "lucide-react";
import { api } from "./api";
import { t, useLocale } from "./i18n";
import { ErrorBox, Modal } from "./ui";

export default function PasswordDialog({ onClose }: { onClose: () => void }) {
  useLocale();
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [done, setDone] = useState(false);
  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    if (form.get("new_password") !== form.get("confirm_password")) {
      setError(t("The new passwords do not match."));
      return;
    }
    setBusy(true);
    try {
      await api("auth/password/", "POST", {
        current_password: form.get("current_password"),
        new_password: form.get("new_password"),
      });
      setDone(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={t("Change password")} onClose={onClose}>
      {done ? (
        <div className="modal-form">
          <CheckCircle2 size={32} />
          <p>{t("Password changed. You remain signed in on this browser.")}</p>
          <button className="btn primary" onClick={onClose}>
            {t("Close")}
          </button>
        </div>
      ) : (
        <form className="modal-form" onSubmit={save}>
          <p className="notice">
            {t(
              "This changes your local platform password. Manage your Microsoft password through your organization. If you have no local password, ask an administrator to set one.",
            )}
          </p>
          <label>
            {t("Current password")}
            <input
              required
              type="password"
              name="current_password"
              autoComplete="current-password"
            />
          </label>
          <label>
            {t("New password")}
            <input
              required
              type="password"
              name="new_password"
              minLength={12}
              maxLength={128}
              autoComplete="new-password"
            />
          </label>
          <label>
            {t("Confirm new password")}
            <input
              required
              type="password"
              name="confirm_password"
              minLength={12}
              maxLength={128}
              autoComplete="new-password"
            />
          </label>
          <ErrorBox message={error} />
          <div className="modal-footer">
            <button className="btn primary" disabled={busy}>
              {busy ? t("Saving…") : t("Change password")}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
