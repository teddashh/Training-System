import { roleInfo, roleLabel, rolesFor } from "./access";
import { useEffect, useState } from "react";
import { Upload } from "lucide-react";
import { api } from "./api";
import { signIn } from "./brand";
import { countLabel, t, useLocale } from "./i18n";
import { ErrorBox, Modal } from "./ui";
import type { Course, User } from "./types";

const yakshSample = "firstname,lastname,email,username,password,institute,department,roll_no,remove\nJordan,Lee,partner01@example.com,partner01,,,Operations,,false\n";

export function PeopleImport({
  onClose,
  onSaved,
}: {
  onClose: () => void;
  onSaved: () => void;
}) {
  useLocale();
  const [csv, setCsv] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [courses, setCourses] = useState<Course[]>([]);
  const [courseId, setCourseId] = useState<number>();
  const [sessionId, setSessionId] = useState<number>();
  const [notify, setNotify] = useState(false);
  const course = courses.find(item => item.id === courseId);
  useEffect(() => {
    let active = true;
    api<Course[]>('courses/').then(items => {
      if (active) setCourses(items.filter(item => item.can_manage));
    }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, []);
  const [preview, setPreview] = useState<{
    valid: boolean;
    count: number;
    applied: boolean;
    errors: { row: number; message: unknown }[];
    changes?: { created: number; enrolled: number; removed: number; unchanged: number; notified: number };
  } | null>(null);
  const sample =
    "username,email,employee_id,display_name,department,employment\npartner01,partner01@example.com,,Jordan Lee,Operations,contractor\n";
  function update(value: string) {
    setCsv(value);
    setPreview(null);
    setError("");
  }
  async function submit(apply: boolean) {
    if (busy || (apply && !preview?.valid)) return;
    setBusy(true);
    setPreview(null);
    setError("");
    try {
      const result = await api<NonNullable<typeof preview>>(
        "users/import/",
        "POST",
        { csv, apply, ...(course && {course: course.id, session: sessionId, notify}) },
      );
      setPreview(result);
      if (result.applied) onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal className="management-dialog" title={t("Import participants")} closeDisabled={busy} onClose={onClose} wide>
      <div className="modal-form">
        <p>
          {t(
            "Create up to 500 learner accounts from CSV. Preview checks every row and existing sign-in identifiers before any accounts are saved.",
          )}
        </p>
        <p className="notice">
          {t(
            "Supported columns: username, email, employee_id, display_name, department, employment. Use employee or contractor for employment. Passwords and administrator roles cannot be imported.",
          )}
        </p>
        <p className="field-hint">{t('Yaksh CSV needs firstname, lastname and email. Leave password empty. An empty username uses email. roll_no becomes employee ID. Institute and department are combined in the department field.')}</p>
        <div className="form-grid">
          <label>{t('Course enrollment')}
            <select disabled={busy} value={courseId ?? ''} onChange={e => {
              setCourseId(Number(e.target.value) || undefined); setSessionId(undefined); setNotify(false); update(csv);
            }}>
              <option value="">{t('Create accounts only')}</option>
              {courses.map(item => <option key={item.id} value={item.id}>{item.title} (#{item.id})</option>)}
            </select>
          </label>
          {course?.delivery_mode === 'scheduled' && <label>{t('Choose a session')}
            <select value={sessionId ?? ''} disabled={busy} onChange={e => { setSessionId(Number(e.target.value) || undefined); update(csv); }}>
              <option value="">{t('Choose a session')}</option>
              {course.sessions.filter(row => !row.cancelled && row.state !== 'ended').map(row =>
                <option key={row.id} value={row.id}>{row.title} (#{row.id})</option>)}
            </select>
          </label>}
        </div>
        {course && <>
          <p className="field-hint">{t('New accounts and enrollment changes are saved together. Existing accounts keep their details. Set remove to true to withdraw a participant without deleting the account.')}</p>
          <label className="checkbox-label">
            <input type="checkbox" disabled={busy} checked={notify} onChange={e => { setNotify(e.target.checked); update(csv); }} />
            {t('Email participants about enrollment changes')}
          </label>
        </>}
        <div className="toolbar">
          <label className="btn">
            <Upload size={16} />
            {t("Choose CSV file")}
            <input
              className="sr-only"
              type="file"
              accept=".csv,text/csv"
              disabled={busy}
              onChange={async (e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                e.target.value = '';
                update('');
                if (file.size > 1_000_000) {
                  setError(t("The CSV file must be smaller than 1 MB."));
                  return;
                }
                try {
                  setBusy(true);
                  update(await file.text());
                } catch {
                  setError(t("The CSV file could not be read."));
                } finally { setBusy(false); }
              }}
            />
          </label>
          <button
            className="text-btn"
            disabled={busy}
            onClick={() => update(sample)}
          >
            {t("Use sample template")}
          </button>
          <button className="text-btn" type="button" disabled={busy} onClick={() => update(yakshSample)}>{t('Use Yaksh template')}</button>
          <a className="text-btn" download="participants.csv" href={'data:text/csv;charset=utf-8,' + encodeURIComponent(yakshSample)}>{t('Download Yaksh CSV')}</a>
        </div>
        <label>
          {t("CSV content")}
          <textarea
            className="csv-input"
            rows={9}
            value={csv}
            disabled={busy || preview?.applied}
            onChange={(e) => update(e.target.value)}
          />
        </label>
        <ErrorBox message={error} />
        {preview && (
          <div aria-live="polite">
            <p className={preview.valid ? "notice success" : "notice"}>
              {preview.applied
                ? preview.changes ? t("Enrollment changes saved.") : countLabel(preview.count, "Created {count} learner account.", "Created {count} learner accounts.")
                : preview.valid
                  ? countLabel(preview.count, "{count} row is valid. Ready to import.", "All {count} rows are valid. Ready to import.")
                  : t("Fix the errors below. No accounts were created.")}
            </p>
            {preview.changes && <>
              <p>{t('New accounts {created} · Enrolled {enrolled} · Removed {removed} · Unchanged {unchanged}', preview.changes)}</p>
              {preview.applied && <p>{t('Email notifications queued: {count}', {count: preview.changes.notified})}</p>}
            </>}
            {preview.errors.map((item) => (
              <div className="import-error" key={item.row}>
                <strong>{t("Row {number}", { number: item.row })}</strong>
                <span>
                  {typeof item.message === "string"
                    ? item.message
                    : JSON.stringify(item.message)}
                </span>
              </div>
            ))}
          </div>
        )}
        <p className="notice">
          {t(signIn.password
            ? "New accounts can use email codes when email delivery is configured. For employee-ID-only accounts, set an initial password in Edit person. Existing accounts are never overwritten."
            : "New accounts can use email codes when email delivery is configured. Existing accounts are never overwritten.")}
        </p>
        <div className="modal-footer">
          <button className="btn" disabled={busy} onClick={onClose}>
            {t("Close")}
          </button>
          {!preview?.applied && (
            <>
              <button
                className="btn"
                disabled={busy || !csv.trim() || (course?.delivery_mode === 'scheduled' && !sessionId)}
                onClick={() => submit(false)}
              >
                {t("Validate preview")}
              </button>
              <button
                className="btn primary"
                disabled={busy || !preview?.valid}
                onClick={() => submit(true)}
              >
                {busy ? t("Saving…") : course ? t("Apply enrollment changes") : t("Create learner accounts")}
              </button>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}

export function PersonEditor({
  user,
  onClose,
  onSaved,
}: {
  user: User;
  onClose: () => void;
  onSaved: () => void;
}) {
  useLocale();
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [role, setRole] = useState<User["role"]>(user.role);
  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    setBusy(true);
    setError("");
    try {
      await api(`users/${user.id}/`, "PATCH", values);
      onSaved();
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal className="management-dialog" title={t("Edit person")} onClose={onClose}>
      <form className="modal-form" onSubmit={save}>
        <p className="notice">
          {user.username} · {user.email || user.employee_id || "—"}
        </p>
        <p>
          {t(
            "Sign-in identifiers stay fixed to preserve assessment ownership.",
          )}
        </p>
        {user.entra_subject && <p className="notice">{t("Microsoft sign-in linked. Role changes keep the existing company sign-in and learning history.")}</p>}
        <div className="form-grid">
          <label>
            {t("Display name")}
            <input
              name="display_name"
              required
              maxLength={100}
              defaultValue={user.display_name}
            />
          </label>
          <label>
            {t("Department")}
            <input
              name="department"
              maxLength={100}
              defaultValue={user.department}
            />
          </label>
          <label>
            {t("Employment type")}
            <select name="employment" defaultValue={user.employment}>
              <option value="employee">{t("Employees")}</option>
              <option value="contractor">{t("Contractors")}</option>
            </select>
          </label>
          <label>
            {t("System role")}
            <select name="role" value={role} onChange={event => setRole(event.target.value as User["role"])} aria-describedby="person-role-help">
              {rolesFor(user.role).map(key => <option key={key} value={key}>{roleLabel(key)}</option>)}
            </select>
          </label>
          <p className="span-2 role-help" id="person-role-help">{t(roleInfo[role].help)}</p>
          {signIn.password && (
            <label className="span-2">
              {t("New password (leave blank to keep current)")}
              <input
                type="password"
                name="password"
                minLength={12}
                maxLength={128}
                autoComplete="new-password"
              />
            </label>
          )}
        </div>
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button type="button" className="btn" onClick={onClose}>
            {t("Cancel")}
          </button>
          <button className="btn primary" disabled={busy}>
            {busy ? t("Saving…") : t("Save person")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
