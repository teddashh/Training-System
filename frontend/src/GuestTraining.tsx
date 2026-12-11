import RetryPolicy from './RetryPolicy';
import {useEffect,useRef,useState} from 'react';
import {api} from './api';
import GuestVerification from './GuestVerification';
import MaterialList from './MaterialList';
import {lessonsMessage} from './materialSettings';
import Brand from './Brand';
import EnvironmentLabel from './EnvironmentLabel';
import {ErrorBox,Spinner} from './ui';
import {attemptCount,LanguagePicker,t,useLocale} from './i18n';
import type {Guest,GuestEmailEntry,GuestTraining} from './types';
import {guestLearnerExam,examLearnerState,isRetake} from './examLearnerState';
import {RetryNotice,useRetryStatus} from './RetryAvailability';
import ExamPolicyNotice from './ExamPolicyNotice';
import {AssessmentWindow} from './AssessmentBlock';
type Entry=GuestTraining|GuestEmailEntry;
function QuizCard({quiz,busy,onChoose}: {quiz:Guest;busy:boolean;onChoose:(quiz:Guest)=>void}) {
  const exam=guestLearnerExam(quiz),{now,waiting}=useRetryStatus(exam),state=examLearnerState(exam,now).state;
  const disabled=busy||(state!=='completed'&&(waiting||['closed','upcoming','grading'].includes(state)||(quiz.remaining===0&&!quiz.active_attempt_id)));
  const action=state==='completed'?'View results':state==='active'?'Resume':state==='grading'?'Awaiting grading':state==='closed'?'Closed':isRetake(exam,now)?'Retake':'Start quiz';
  return <section className="form-section guest-quiz"><h2>{quiz.title}</h2><p className="preserve-lines">{quiz.description}</p>
    <p>{t('New attempts remaining')}: {attemptCount(quiz.remaining)}</p>
    <RetryPolicy value={quiz}/><RetryNotice value={exam}/><ExamPolicyNotice value={quiz}/>
    {quiz.last_result&&<p>{t('Last result')}: {t(quiz.last_result.status==='pending_review'?'Awaiting grading':quiz.last_result.passed?'Passed':'Not passed')}{quiz.last_result.score!==null&&` · ${quiz.last_result.score}%`}</p>}
    {(state==='upcoming'||state==='closed')&&<AssessmentWindow exam={quiz} now={now}/>}
    <button className="btn primary" disabled={disabled} onClick={()=>onChoose(quiz)}>{t(action)}</button>
  </section>;
}
export default function GuestTrainingPage({go,onLeave}: {go:(path:string)=>void;onLeave:()=>void}) {
  useLocale();
  const [entry,setEntry]=useState<Entry|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const pending=useRef<Promise<Entry>|null>(null);
  useEffect(()=>{
    const token=window.location.hash.slice(1);history.replaceState({},'',window.location.pathname);
    if(!pending.current)pending.current=token?api<Entry>('guest/training/exchange/','POST',{token}):api<Entry>('guest/training/');
    let active=true;pending.current.then(value=>{if(active)setEntry(value);}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};
  },[]);
  async function choose(quiz:Guest){setBusy(true);setError('');try{await api('guest/training/quiz/','POST',{exam:quiz.exam_id});go('/invite');}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function leave(){setBusy(true);setError('');try{await api('guest/end/','POST',{});onLeave();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  if(entry&&'email_required' in entry)return <GuestVerification<GuestTraining> challenge={entry} onVerified={setEntry}/>;
  return <div className="guest-page"><LanguagePicker/><div className="guest-brand"><Brand horizontal/><EnvironmentLabel/></div><div className="guest-card">
    <ErrorBox message={error}/>{!entry&&!error&&<Spinner/>}
    {entry&&<><h1>{entry.title}</h1><p className="preserve-lines">{entry.description}</p>
      {entry.lessons.state!=='none'&&<section className="form-section"><h2>{t('Lessons')}</h2>
        {lessonsMessage(entry.lessons.state)?<p className="muted">{t(lessonsMessage(entry.lessons.state))}</p>:<>
          <div className="lesson-content">{entry.lessons.blocks.map((block,i)=>block.type==='heading'?<h2 key={i}>{block.text}</h2>:<p className={block.type==='callout'?'lesson-callout':''} key={i}>{block.text}</p>)}</div>
          {entry.lessons.interactive&&<p className="muted">{t('The interactive lesson needs a company sign-in.')}</p>}
        </>}
      </section>}
      {!!entry.materials.length&&<section className="form-section"><h2>{t('Materials')}</h2><MaterialList items={entry.materials} showTraining={false}/></section>}
      {entry.quizzes.map(quiz=><QuizCard key={quiz.exam_id} quiz={quiz} busy={busy} onChoose={quiz=>void choose(quiz)}/>)}
      <div className="guest-footer"><button className="text-btn" disabled={busy} onClick={()=>void leave()}>{t('Leave')}</button></div>
    </>}
  </div></div>;
}
