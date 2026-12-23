import {t} from './i18n';
import {languages, languageNames, changeTest, newProgram, type Program, type ProgramTest} from './programming';
import type {Question} from './types';

export default function ProgramFields({question, onChange}: {
  question: Question;
  onChange: (patch:Partial<Question>) => void;
}) {
  const spec = question.solution?.[0];
  if (!spec || typeof spec !== 'object' || !languages.includes(spec.language))
    return <p className="notice">{t('This language requires a configured grading service.')}</p>;
  const patch = (changes:Partial<Program>) => onChange({solution:[{...spec,...changes}]});
  const update = (index:number, next:ProgramTest) => patch({tests:spec.tests.map((row,i) => i===index ? next : row)});
  return <section className="text-answer-rules" aria-label={t('Programming')}>
    <label>{t('Programming language')}
      <select value={spec.language} onChange={e=>patch({language:e.target.value as Program['language']})}>
        {languages.map(key=><option key={key} value={key}>{languageNames[key]}</option>)}
      </select>
    </label>
    <label>{t('Starter code')}
      <textarea spellCheck={false} rows={5} maxLength={20000} value={spec.starter_code ?? ''}
        onChange={e=>patch({starter_code:e.target.value})}/>
    </label>
    <div className="numeric-rule">
      <label>{t('Time limit (ms)')}
        <input type="number" required min={100} max={5000} value={spec.time_ms ?? 2000}
          onChange={e=>patch({time_ms:Number(e.target.value)})}/>
      </label>
      <label>{t('Memory limit (KiB)')}
        <input type="number" required min={16384} max={262144} value={spec.memory_kib ?? 131072}
          onChange={e=>patch({memory_kib:Number(e.target.value)})}/>
      </label>
    </div>
    <p className="field-hint">{t('Learners see the starter code and test outcomes. Test inputs, answers and harnesses stay private.')}</p>
    {spec.tests.map((item,i)=><fieldset key={i} className="text-answer-rule">
      <legend>{t('Hidden test {number}',{number:i+1})}</legend>
      <div className="numeric-rule">
        <label>{t('Test method')}
          <select value={item.kind} onChange={e=>update(i,changeTest(item,e.target.value as ProgramTest['kind']))}>
            <option value="stdin">{t('Compare output')}</option>
            <option value="assertion">{t('Append assertions')}</option>
            <option value="custom">{t('Custom harness')}</option>
          </select>
        </label>
        <label>{t('Weight')}
          <input required type="number" min={1} max={100} value={item.weight ?? 1}
            onChange={e=>update(i,{...item,weight:Number(e.target.value)})}/>
        </label>
      </div>
      <label>{t('Standard input')}
        <textarea maxLength={4096} spellCheck={false} value={item.stdin ?? ''} onChange={e=>update(i,{...item,stdin:e.target.value})}/>
      </label>
      {item.kind !== 'stdin' && <>
        <p className="field-hint">{item.kind === 'custom' ? <>{t('Insert the submission exactly once with this marker.')} <code>{'{{submission}}'}</code></> :
          t('Append assertions that fail the program when the answer is wrong.')}</p>
        <label>{t('Test harness')}
          <textarea required rows={4} spellCheck={false} maxLength={4096} value={item.harness ?? ''}
            onChange={e=>update(i,{...item,harness:e.target.value})}/>
        </label>
      </>}
      <label>{t('Expected output')}
        <textarea spellCheck={false} maxLength={4096} value={item.expected ?? ''}
          placeholder={item.kind === 'assertion' ? t('Leave blank to check assertions only.') : undefined}
          onChange={e=>update(i,{...item,expected:item.kind==='assertion' && !e.target.value ? undefined : e.target.value})}/>
      </label>
      <button type="button" className="text-btn" disabled={spec.tests.length<=1}
        onClick={()=>patch({tests:spec.tests.filter((_,j)=>j!==i)})}>{t('Remove test')}</button>
    </fieldset>)}
    <button type="button" className="btn" disabled={spec.tests.length>=20}
      onClick={()=>patch({tests:[...spec.tests,...newProgram().tests]})}>{t('Add hidden test')}</button>
  </section>;
}
