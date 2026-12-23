import { Plus } from "lucide-react";
import { t } from "./i18n";
import type { Question } from "./types";

type Choices = Pick<Question, "type" | "options" | "solution" | "partial_grading">;

/** The options of one choice question. An exam shows several questions at once, so its labels name the question. */
export default function ChoiceOptions({ question, questionIndex, onChange }: {
  question: Choices; questionIndex?: number; onChange: (values: Partial<Choices>) => void;
}) {
  const label = (index: number, correct: boolean) => questionIndex === undefined
    ? t(correct ? "Correct option {number}" : "Option {number}", { number: index + 1 })
    : t(correct ? "Question {v0} option {v1} is correct" : "Question {v0} option {v1}", { v0: questionIndex + 1, v1: index + 1 });
  return <>
    <p className="field-hint">{t("Select the correct answer or answers.")}</p>
    {question.type === "multiple" && <>
      <label className="checkbox-label">
        <input type="checkbox" checked={!!question.partial_grading}
          onChange={event => onChange({partial_grading:event.target.checked})} />
        {t("Allow partial credit")}
      </label>
      {question.partial_grading && <p className="field-hint">
        {t("Each correct choice earns an equal share. Each wrong choice cancels one correct choice. The minimum score is zero.")}
      </p>}
    </>}
    {question.options.map((option, index) => <div className="choice-option" key={index}>
      <input
        aria-label={label(index, true)}
        type={question.type === "single" ? "radio" : "checkbox"}
        name={questionIndex === undefined ? "correct-answer" : `correct-answer-${questionIndex}`}
        checked={question.solution?.includes(index) || false}
        onChange={event => onChange({ solution: question.type === "single" ? [index]
          : event.target.checked ? [...(question.solution || []), index] : question.solution?.filter(value => value !== index) })}
      />
      <input required maxLength={4000}
        aria-label={label(index, false)}
        value={option}
        placeholder={t("Option {number}", { number: index + 1 })}
        onChange={event => onChange({ options: question.options.map((value, i) => i === index ? event.target.value : value) })}
      />
      <button type="button" className="text-btn" disabled={question.options.length <= 2}
        onClick={() => onChange({
          options: question.options.filter((_, i) => i !== index),
          solution: (question.solution || []).filter(value => value !== index).map(value => Number(value) > index ? Number(value) - 1 : value),
        })}>{t("Remove")}</button>
    </div>)}
    <button type="button" className="text-btn" disabled={question.options.length >= 20}
      onClick={() => onChange({ options: [...question.options, ""] })}>
      <Plus size={14} />{t("Add option")}
    </button>
  </>;
}
