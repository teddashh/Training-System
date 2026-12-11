import ExamSchedule from './ExamSchedule';
import { useEffect, useId, useState } from 'react';
import { api } from './api';
import { useAccess } from './access';
import { appPath } from './paths';
import { t } from './i18n';
import { ErrorBox } from './ui';
import { gated, type QuizOption } from './simpleTraining';
export default function TrainingQuiz({ value, onChange, disabled = false, allowBeforeSessionEnd = true, onAllowChange }: {
  value: number | null; onChange: (id: number | null) => void; disabled?: boolean;
  allowBeforeSessionEnd?: boolean; onAllowChange?: (allow: boolean) => void;
}) {
  const access = useAccess();
  const [options, setOptions] = useState<QuizOption[]>([]), [error, setError] = useState('');
  // An explicit label: one that wraps the list would read the option texts as part of its name.
  const id = useId();
  useEffect(() => {
    let active = true, generation = 0;
    const load = () => { const request = ++generation; void api<QuizOption[]>('exams/link-options/?quizzes=1').then(data => { if (active && generation === request) { setOptions(data); setError(''); } }).catch(e => { if (active && generation === request) setError(e.message); }); };
    load(); window.addEventListener('focus', load);
    return () => { active = false; window.removeEventListener('focus', load); };
  }, []);
  const selected = options.find(option => option.id === value);
  useEffect(() => {
    if (!selected || !gated(selected)) onAllowChange?.(true);
  }, [selected, onAllowChange]);
  return <div className="training-quiz"><div className="training-inline"><div className="training-quiz-field"><label htmlFor={id}>{t('Quiz')}</label><select id={id} disabled={disabled} value={value || ''} onChange={e => onChange(Number(e.target.value) || null)}><option value="">{t('No quiz')}</option>{options.map(option => <option key={option.id} value={option.id}>{option.title}{!option.published ? ` · ${t('Draft')}` : ''}</option>)}</select></div>{access.exams !== 'none' && <a className="text-btn" target="_blank" rel="noopener" href={appPath('/exams?action=create')}>{t('New quiz')}</a>}</div>
    {selected && gated(selected) && onAllowChange && <label className="checkbox-label training-switch"><input type="checkbox" checked={allowBeforeSessionEnd} disabled={disabled} onChange={e => onAllowChange(e.target.checked)} />{t('Allow learners to take the quiz before the session is completed')}</label>}
    {selected && <ExamSchedule exam={selected}/>}
    {value && <p className="muted">{t(gated(selected) && !allowBeforeSessionEnd ? 'Also waits until the participant’s session ends.' : 'Does not require the training session to end.')}</p>}<ErrorBox message={error} />
  </div>;
}
