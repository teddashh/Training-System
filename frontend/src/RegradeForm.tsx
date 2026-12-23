import { useEffect, useState } from 'react';
import { api } from './api';
import { t } from './i18n';
import { ErrorBox, Spinner } from './ui';
import type { Question } from './types';
import { QuestionContent } from './QuestionFigure';
import { acceptedAnswerText } from './questionTypes';
import QuestionAnswer from './QuestionAnswer';
import TextAnswerFields from './TextAnswerFields';
import StructuredQuestionFields from './StructuredQuestionFields';

type FrozenQuestion = Question & {variant:string;count:number};
export type RegradeTarget = 'exam' | {id:string; person:string; number:number};
export type RegradeRule = {
  action:'rescore'|'full_credit'|'replace';
  scope:'exam'|'learner'|'attempt';
  attempt_id?:string;
  variant?:string;
  correction?:Pick<Question,'solution'|'answer_tolerances'|'answer_matching'>;
};

export function scoringRule(action: RegradeRule['action']) {
  return action === 'full_credit' ? t('Award full credit')
    : action === 'replace' ? t('Use a corrected answer key') : t('Recalculate from the original key');
}

export default function RegradeForm({examId, target, busy, onPreview}:{
  examId:number;
  target:RegradeTarget;
  busy:boolean;
  onPreview:(data:RegradeRule & {reason:string}) => void;
}) {
  const [scope,setScope] = useState<RegradeRule['scope']>(target === 'exam' ? 'exam' : 'attempt');
  const [options,setOptions] = useState<FrozenQuestion[] | null>(null);
  const [error,setError] = useState('');
  const [reason,setReason] = useState('');
  const [selected,setSelected] = useState<FrozenQuestion>();
  const [action,setAction] = useState<RegradeRule['action']>('rescore');
  const [key,setKey] = useState<Question>();
  const attemptId = target === 'exam' ? undefined : target.id;
  useEffect(() => {
    let active = true;
    setOptions(null);
    setError('');
    setSelected(undefined);
    setAction('rescore');
    const query = new URLSearchParams({choices:'1',scope});
    if (attemptId) query.set('attempt_id',attemptId);
    api<{questions:FrozenQuestion[]}>(`exams/${examId}/marks/regrades/?${query}`)
      .then(data => { if (active) setOptions(data.questions); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [examId,scope,attemptId]);

  const patch = (values:Partial<Question>) => setKey(previous => previous && {...previous,...values});
  function submit(e:React.FormEvent) {
    e.preventDefault();
    if (!options || !reason.trim() || busy) return;
    const data:RegradeRule = {scope,action,attempt_id:attemptId,variant:selected?.variant};
    if (action === 'replace' && key) data.correction = {
      solution:key.solution,
      answer_tolerances:key.type === 'numeric' ? key.answer_tolerances : undefined,
      answer_matching:key.type === 'short' ? key.answer_matching : undefined,
    };
    onPreview({...data,reason});
  }
  return <form className="extension-form" onSubmit={submit}>
    {target === 'exam' ? <strong>{t('All submissions in this exam, regardless of monitor filters')}</strong> : <>
      <strong>{target.person}</strong>
      <label>{t('Regrade scope')}
        <select value={scope} disabled={busy} onChange={e => setScope(e.target.value as RegradeRule['scope'])}>
          <option value="attempt">{t('Attempt {number}', {number:target.number})}</option>
          <option value="learner">{t('All submissions from this participant')}</option>
        </select>
      </label>
    </>}
    <ErrorBox message={error}/>
    {!options && !error && <Spinner/>}
    {options && <label>{t('Frozen question')}
      <select disabled={busy} value={selected?.variant || ''} onChange={e => {
        const q = options.find(item => item.variant === e.target.value);
        setSelected(q);
        setKey(q);
        setAction('rescore');
      }}>
        <option value="">{t('All questions')}</option>
        {options.map(q => <option key={q.variant} value={q.variant}>
          #{q.id} · {q.description.slice(0,100)} · {q.points} · {q.variant.slice(0,8)}
        </option>)}
      </select>
    </label>}
    {selected && <>
      <section className="review-question">
        <QuestionContent question={selected}/>
        <small>{t('Papers containing this version: {count}',{count:selected.count})}</small>
        <p className="preserve-lines">{t('Accepted answers')} · {acceptedAnswerText(selected)}</p>
      </section>
      <label>{t('Scoring rule')}
        <select disabled={busy} value={action} onChange={e => setAction(e.target.value as RegradeRule['action'])}>
          <option value="rescore">{scoringRule('rescore')}</option>
          <option value="full_credit">{scoringRule('full_credit')}</option>
          {selected.type !== 'code' && new Set(selected.options).size === selected.options.length && <option value="replace">{scoringRule('replace')}</option>}
        </select>
      </label>
      {action === 'replace' && key && <fieldset disabled={busy}>
        <legend>{t('Corrected answers')}</legend>
        {key.type === 'short' ? <TextAnswerFields question={key} onChange={patch}/>
          : key.type === 'numeric' || key.type === 'integer' ? <StructuredQuestionFields question={key} onChange={patch}/>
          : <QuestionAnswer q={key} busy={busy} answer={key.solution?.map(Number)}
              setAnswer={value => patch({solution:Array.isArray(value) ? value : [value]})}/>}
      </fieldset>}
    </>}
    {action === 'rescore' && <p>{t('The original key replaces earlier automatic corrections in this selection.')}</p>}
    {action === 'full_credit' && <p>{t('Full credit includes blank answers.')}</p>}
    <label>{t('Reason for regrading')}
      <textarea required maxLength={500} disabled={busy} value={reason} onChange={e=>setReason(e.target.value)}/>
    </label>
    <button className="btn primary" disabled={!options || busy || !reason.trim()}>{t('Preview regrade')}</button>
  </form>;
}
