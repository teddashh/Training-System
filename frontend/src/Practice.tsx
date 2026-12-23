import {PollProgram, pendingCode} from './ProgramResult';
import {programSource, type CodeRun} from './programming';
import { useEffect, useState } from "react";
import { api } from "./api";
import { t, useLocale } from "./i18n";
import { ErrorBox, Modal, Spinner } from "./ui";
import QuestionAnswer from "./QuestionAnswer";
import { QuestionContent } from "./QuestionFigure";
import { acceptedAnswerText, answerProvided } from "./questionTypes";
import type { Exam, Question } from "./types";

type Answer = string | number | number[];
type Result = Pick<Question, "solution" | "answer_matching" | "answer_tolerances" | "explanation"> & {
  code?: CodeRun; answer: Answer; points: number | null; tries: number; seconds: number;
};
type Paper = { questions: Question[]; revision: string; results: Record<string, Result> };

function Exercise({ question, result, check, busy, read, apply }: {
  read:()=>Promise<Paper>; apply:(data:Paper)=>void;
  question: Question; result?: Result; check: (answer: Answer, seconds: number) => void; busy: boolean;
}) {
  const [answer, setAnswer] = useState<Answer | undefined>(result?.answer);
  const [editing, setEditing] = useState(!result);
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!editing) return;
    let last = performance.now(), elapsed = 0;
    function tick() {
      const now = performance.now();
      if (!document.hidden) elapsed += Math.min(1500, now - last);
      last = now;
      setSeconds(Math.min(86400, Math.floor(elapsed / 1000)));
    }
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [editing]);
  return <>
    <QuestionContent question={question} heading="h2" />
    <div className="muted">{t("Time on this question")} · {(result?.seconds || 0) + seconds} s</div>
    <QuestionAnswer q={question} answer={answer} busy={busy || !editing} setAnswer={setAnswer} />
    {editing ? <button type="button" className="btn primary" disabled={busy || (question.type==="code" ? !programSource(answer) : !answerProvided(answer))}
      onClick={() => check(answer!, seconds)}>{t("Check answer")}</button> :
      result && <>
        {result.code ? <>
          <PollProgram key={result.code.id} code={result.code} read={read} apply={apply}/>
          <p>{t("Checks")} {result.tries}{result.points !== null && <strong> · {result.points} / {question.points}</strong>}</p>
          {result.code.status === 'done' && result.explanation && <p className="preserve-lines">{result.explanation}</p>}
        </> : <div role="status" className="notice">
          <strong>{result.points === null ? t("Self-assessment") : result.points + " / " + question.points}</strong>
          {" · "}{t("Checks")} {result.tries}
          {result.points !== null && <p className="preserve-lines">
            {t("Accepted answers")} · {acceptedAnswerText({ ...question, ...result, points: question.points })}
          </p>}
          {result.explanation && <p className="preserve-lines">{result.explanation}</p>}
        </div>}
        <button type="button" className="btn" disabled={pendingCode(result.code)} onClick={() => {
          if (question.type!=='code') setAnswer(undefined);
          setEditing(true);
        }}>
          {t("Try again")}
        </button>
      </>}
  </>;
}

export default function Practice({ exam, close }: { exam: Exam; close: () => void }) {
  useLocale();
  const path = "exams/" + exam.id + "/practice/";
  const [paper, setPaper] = useState<Paper>();
  const [index, setIndex] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let current = true;
    api<Paper>(path, "GET", undefined, 15000).then(data => {
      if (!current) return;
      setPaper(data);
      setIndex(Math.max(0, data.questions.findIndex(q => !data.results[String(q.id)])));
    }).catch(e => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [path]);
  const q = paper?.questions[index];
  async function check(answer: Answer, seconds: number) {
    if (busy || !q || !paper) return;
    setBusy(true);
    setError("");
    try {
      setPaper(await api<Paper>(path, "POST", { question: q.id, answer, seconds, revision: paper.revision }, 15000));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title={t("Practice") + " · " + exam.title} onClose={close} wide>
    <div className="modal-form">
      <p className="muted">{t("Practice has no time limit and does not use an exam attempt.")}</p>
      <ErrorBox message={error} />
      {paper && q ? <>
        <label>{t("Question")}
          <select disabled={busy} value={index} onChange={e => { setIndex(Number(e.target.value)); setError(""); }}>
            {paper.questions.map((item, i) => <option key={item.id} value={i}>
              {i + 1} / {paper.questions.length} {paper.results[String(item.id)] ? "✓" : ""}
            </option>)}
          </select>
        </label>
        <Exercise key={paper.revision + "-" + index} question={q} result={paper.results[String(q.id)]}
          check={check} busy={busy} apply={setPaper} read={async ()=>{
            const update = await api<Paper>(path,"GET",undefined,15000);
            if (update.revision !== paper.revision || update.results[String(q.id)]?.code?.id !== paper.results[String(q.id)]?.code?.id)
              throw new Error(t("This practice question changed. Reopen practice to see the latest result."));
            return update;
          }} />
        <div className="modal-footer">
          <button className="btn" disabled={busy || !index} onClick={() => setIndex(index-1)}>{t("Previous question")}</button>
          {index+1 < paper.questions.length ?
            <button className="btn" disabled={busy} onClick={() => setIndex(index+1)}>{t("Next question")}</button> :
            <button className="btn" disabled={busy} onClick={close}>{t("Close")}</button>}
        </div>
      </> : !error && <Spinner />}
    </div>
  </Modal>;
}
