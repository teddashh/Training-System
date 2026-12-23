import {languages, languageNames, publicProgram, programSource} from './programming';
import { CheckCircle2 } from "lucide-react";
import { t } from "./i18n";
import OrderingAnswer from "./OrderingAnswer";
import type { Question } from "./types";

export default function QuestionAnswer({ q, answer, setAnswer, busy, conflict = false, timedOut = false }: {
  q: Question;
  answer: string | number | number[] | undefined;
  setAnswer: (value: string | number | number[]) => void;
  busy: boolean;
  conflict?: boolean;
  timedOut?: boolean;
}) {
  if (q.type === 'code') {
    const spec = publicProgram(q);
    if (!spec || !languages.includes(spec.language))
      return <p className="notice">{t('This language requires a configured grading service.')}</p>;
    const source = typeof answer === 'string' ? answer : '';
    return <div className="text-answer-rules">
      <strong>{languageNames[spec.language]}</strong>
      {spec.starter_code && <details>
        <summary>{t('Starter code')}</summary>
        <pre className="review-answer">{spec.starter_code}</pre>
      </details>}
      {!!spec.starter_code && !source && <button type="button" className="btn" disabled={busy || timedOut || conflict}
        onClick={()=>setAnswer(spec.starter_code!)}>{t('Use starter code')}</button>}
      <textarea className="essay-answer" aria-label={t('Source code')} rows={12} spellCheck={false}
        style={{fontFamily:'monospace',tabSize:4}} autoCapitalize="none" autoCorrect="off" maxLength={20000}
        readOnly={conflict} disabled={busy || timedOut} value={source}
        onChange={e=>setAnswer(e.target.value.replaceAll('\0',''))}/>
      {!!source.trim() && !programSource(source) && <p role="alert">{t('Keep the source under 64 KiB.')}</p>}
    </div>;
  }
  return q.type === "single" || q.type === "multiple" ? (
    <div className="answer-options">
      {q.type === "multiple" && q.partial_grading && <p className="field-hint">
        {t("Each correct choice earns an equal share. Each wrong choice cancels one correct choice. The minimum score is zero.")}
      </p>}
      {q.options.map((option, i) => {
        const current = answer,
          checked = Array.isArray(current)
            ? current.includes(i)
            : current === i;
        return (
          <label key={i} className={checked ? "selected" : ""}>
            <input
              type={q.type === "single" ? "radio" : "checkbox"}
              name={"q" + q.id}
              checked={checked}
              disabled={busy || conflict || timedOut}
              onChange={() =>
                setAnswer(
                  q.type === "single"
                    ? i
                    : checked
                      ? (Array.isArray(current) ? current : []).filter(
                          (v) => v !== i,
                        )
                      : [...(Array.isArray(current) ? current : []), i],
                )
              }
            />
            <span className="option-letter">
              {String.fromCharCode(65 + i)}
            </span>
            <span>{option}</span>
            {checked && <CheckCircle2 size={18} />}
          </label>
        );
      })}
    </div>
  ) : q.type === "ordering" ? (
    <OrderingAnswer
      options={q.options}
      answer={answer}
      disabled={busy || conflict || timedOut}
      onChange={setAnswer}
    />
  ) : q.type === "integer" || q.type === "numeric" ? (
    <div className="numeric-answer">
      <p className="field-hint">
        {q.type === "integer"
          ? t("Enter a whole number.")
          : t(
              "Use decimals (12.5) or scientific notation.",
            )}
      </p>
      <input
        type="text"
        aria-label={t("Your answer")}
        maxLength={128}
        readOnly={conflict}
        disabled={busy || timedOut}
        value={String(answer ?? "")}
        onChange={(event) => setAnswer(event.target.value)}
      />
    </div>
  ) : (
    <div>
      {q.type === "short" && (
        <p className="field-hint" id="text-answer-format">
          {t(
            "Match the requested capitalization, spacing and line breaks.",
          )}
        </p>
      )}
      <textarea
        className="essay-answer"
        readOnly={conflict}
        disabled={busy || timedOut}
        aria-label={t("Your answer")}
        aria-describedby={
          q.type === "short" ? "text-answer-format" : undefined
        }
        autoCapitalize={q.type === "short" ? "none" : undefined}
        autoCorrect={q.type === "short" ? "off" : undefined}
        spellCheck={q.type === "short" ? false : undefined}
        placeholder={t("Enter your answer here\u2026")}
        rows={q.type === "essay" ? 10 : 4}
        value={String(answer || "")}
        onChange={(e) => setAnswer(e.target.value)}
        maxLength={20000}
      />
    </div>
  );
}
