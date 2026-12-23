import {useEffect, useRef, useState} from 'react';
import {api} from './api';
import {attemptRunHeaders} from './attemptRun';
import {t} from './i18n';
import {languages, programSource, publicProgram, type CodeRun} from './programming';
import type {Attempt, Question} from './types';
import {ErrorBox} from './ui';

export function pendingCode(code?: CodeRun) {
  return code?.status === 'running' || code?.status === 'queued';
}

export function ProgramResult({code}: {code?:CodeRun}) {
  if (!code) return null;
  if (code.status === 'failed') return <p role="alert">{t('The grading service could not check this submission.')}</p>;
  if (pendingCode(code)) return <p role="status">{t(code.status === 'running' ? 'Checking your program…' : 'Waiting for the grading service…')}</p>;
  const result = code.result;
  if (!result) return null;
  const labels = {
    passed:t('Passed'), wrong_answer:t('Wrong answer'), compile_error:t('Compilation error'),
    runtime_error:t('Runtime error'), time_limit:t('Time limit exceeded'),
    memory_limit:t('Memory limit exceeded'), output_limit:t('Output limit exceeded'),
  };
  return <div role="status" className="notice">
    <strong>{t('Test weight earned')} · {result.earned} / {result.possible}</strong>
    <ol>{result.cases.map((item,i)=><li key={i}>{labels[item.status]} · {t('Weight')} {item.weight}</li>)}</ol>
  </div>;
}

/** One read at a time. A response belonging to the previous question is never committed. */
export function PollProgram<T>({code, read, apply}: {
  code:CodeRun; read:()=>Promise<T>; apply:(data:T)=>void;
}) {
  const [error, setError] = useState('');
  const [generation, retry] = useState(0);
  const actions = useRef({read,apply});
  actions.current = {read,apply};
  useEffect(()=>{
    setError('');
    if (!pendingCode(code)) return;
    let active = true;
    let delay = 1200;
    let timer = setTimeout(poll,delay);
    async function poll() {
      try {
        if (!document.hidden) {
          const data = await actions.current.read();
          if (!active) return;
          actions.current.apply(data);
        }
        delay = Math.min(5000,delay+500);
        if (active) timer = setTimeout(poll,delay);
      } catch (reason) {
        if (active) setError((reason as Error).message);
      }
    }
    return ()=>{active=false; clearTimeout(timer);};
  },[code.id, code.status, generation]);
  return <>
    <ProgramResult code={code}/>
    <ErrorBox message={error}/>
    {error && <button type="button" className="btn" onClick={()=>retry(n=>n+1)}>{t('Refresh test results')}</button>}
  </>;
}

export function AttemptProgram({attempt, question, answer, preview, disabled}: {
  attempt:Attempt; question:Question; answer:unknown; preview:boolean; disabled:boolean;
}) {
  const key = String(question.id);
  const saved = attempt.answers[key];
  const initial = attempt.code_results?.[key];
  const [run,setRun] = useState<CodeRun>();
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const code = run ?? initial;
  const spec = publicProgram(question);
  const path = `${preview?'previews':'attempts'}/${attempt.id}/code/${key}/`;
  const headers = preview || attempt.style === 'standard' ? {} : attemptRunHeaders(attempt.id);
  const ready = !disabled && !!spec && languages.includes(spec.language) && programSource(answer) && answer===saved;
  async function launch() {
    if (!ready || busy || pendingCode(code)) return;
    setError('');
    setBusy(true);
    try {
      setRun(await api<CodeRun>(path,'POST',{answer,answer_revision:attempt.answer_revision},15000,headers));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <>
    <button type="button" className="btn" disabled={!ready || busy || pendingCode(code)} onClick={()=>void launch()}>{t('Run tests')}</button>
    <ErrorBox message={error}/>
    {code && answer===saved && <PollProgram key={code.id} code={code}
      read={()=>api<CodeRun>(path+'?id='+encodeURIComponent(code.id),'GET',undefined,15000,headers)}
      apply={setRun}/>}
  </>;
}
