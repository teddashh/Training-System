import { useEffect, useState } from "react";
import { Badge, ErrorBox, Spinner } from "./ui";
import { api } from "./api";
import { t, useLocale } from "./i18n";

export default function Readiness() {
  useLocale();
  const [checks, setChecks] = useState<
    { key: string; label: string; status: string; detail: string }[]
  >();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    api<{ checks: NonNullable<typeof checks> }>("readiness/", "GET", undefined, 15000, undefined, controller.signal)
      .then(result => { if (!controller.signal.aborted) setChecks(result.checks); })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [revision]);
  return (
    <section className="panel readiness-panel" aria-labelledby="readiness-title">
      <h2 id="readiness-title">{t("Deployment readiness")}</h2>
      <p>
        {t(
          "These checks inspect server configuration. They do not test company sign-in, email delivery or network connectivity.",
        )}
      </p>
      <ErrorBox message={error} />
      {error && <button className="btn small" onClick={() => setRevision(n => n + 1)}>{t("Try again")}</button>}
      {!checks && !error && <Spinner />}
      <div className="readiness-grid">
        {checks?.map((check) => (
          <div className="readiness-check" key={check.key}>
            <div>
              <strong>{t(check.label)}</strong>
              <Badge
                tone={
                  check.status === "ready"
                    ? "teal"
                    : check.status === "action_required"
                      ? "amber"
                      : "blue"
                }
              >
                {
                  {
                    ready: t("Ready"),
                    action_required: t("Action required"),
                    configured: t("Configured"),
                    deferred: t("Verification needed"),
                    off: t("Off"),
                  }[check.status]
                }
              </Badge>
            </div>
            <p>{t(check.detail)}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
