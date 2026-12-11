import TimeDisplay from './TimeDisplay';
import { getLocale, countLabel, t } from './i18n';
import { localDateTimeToIso, zoneName } from './datetime';

export function ExamWindowFields({start, end, setStart, setEnd, originalStart, originalEnd, noTimeLimit, errors = {}}: {
  start: string; end: string; setStart: (value: string) => void; setEnd: (value: string) => void;
  originalStart?: string | null; originalEnd?: string | null; noTimeLimit?: boolean;
  errors?: Record<string, string>;
}) {
  return <section className="form-section exam-rule-window">
    <h3>{t('Exam schedule')}</h3>
    <div className="form-grid">
      <label>{t('Opens at') + ' '}
        <input type="datetime-local" aria-label={t('Opens at')} value={start} onChange={e => setStart(e.target.value)} aria-invalid={!!errors.starts_at || undefined}/>
        {start && <TimeDisplay start={localDateTimeToIso(start, originalStart)!}/>}
        {errors.starts_at && <span className="rule-field-error" role="alert">{errors.starts_at}</span>}
      </label>
      <label>{t('Closes at') + ' '}
        <input type="datetime-local" aria-label={t('Closes at')} value={end} onChange={e => setEnd(e.target.value)} aria-invalid={!!errors.ends_at || undefined}/>
        {end && <TimeDisplay start={localDateTimeToIso(end, originalEnd)!}/>}
        {noTimeLimit && <span className="field-hint">{t('Attempts in progress end at this time.')}</span>}
        {errors.ends_at && <span className="rule-field-error" role="alert">{errors.ends_at}</span>}
      </label>
    </div>
    <p className="field-hint">{t('Enter dates and times in your computer time zone: {zone}.', {zone: zoneName(getLocale())})}</p>
  </section>;
}

export function AttemptRuleFields({limit, setLimit, retryInterval, setRetryInterval, renew, setRenew, renewUnit, setRenewUnit, renewValue, setRenewValue}: {
  limit: number; setLimit: (value: number) => void;
  retryInterval: number; setRetryInterval: (value: number) => void;
  renew: boolean; setRenew: (value: boolean) => void;
  renewUnit: number; setRenewUnit: (value: number) => void;
  renewValue: number; setRenewValue: (value: number) => void;
}) {
  return <>
    <label>{t(renew ? 'Attempts per round' : 'Attempts allowed') + ' '}
      <input type="number" aria-label={t(renew ? 'Attempts per round' : 'Attempts allowed')} min={1} max={100} required value={limit} onChange={e => setLimit(Number(e.target.value))}/>
    </label>
    <label className="span-2">{t('Retry wait (minutes)')}
      <input type="number" aria-label={t('Retry wait (minutes)')} min={0} max={525600} step={1} required value={retryInterval} onChange={e => setRetryInterval(Number(e.target.value))}/>
      <span className="field-hint">{t('Wait from the last start; 0 means no wait.')}</span>
    </label>
    <div className="form-section span-2">
      <label className="checkbox-label"><input type="checkbox" checked={renew} onChange={e => setRenew(e.target.checked)}/>{t('Renew failed rounds')}</label>
      {renew && <><div className="form-grid">
        <label>{t('Renewal wait')}<input type="number" min={1} max={Math.floor(525600/renewUnit)} step={1} required value={renewValue} onChange={e => setRenewValue(Number(e.target.value))}/></label>
        <label>{t('Waiting period unit')}<select aria-label={t('Waiting period unit')} value={renewUnit} onChange={e => {setRenewUnit(Number(e.target.value)); setRenewValue(1);}}>
          <option value={1}>{t('Minutes')}</option><option value={60}>{t('Hours')}</option><option value={1440}>{t('Days')}</option>
        </select></label>
      </div><p className="field-hint">{countLabel(limit, 'After {count} graded failure, renew in {duration}; results stay saved.', 'After {count} graded failures, renew in {duration}; results stay saved.').replace('{duration}', countLabel(renewValue, renewUnit === 1440 ? '{count} day' : renewUnit === 60 ? '{count} hour' : '{count} minute', renewUnit === 1440 ? '{count} days' : renewUnit === 60 ? '{count} hours' : '{count} minutes'))}</p></>}
    </div>
  </>;
}
