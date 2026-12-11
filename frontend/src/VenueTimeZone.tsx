import {useId} from 'react';
import {t} from './i18n';

/** Explicit metadata: a venue is never inferred from the organizer's computer or a place name. */
export default function VenueTimeZone({value, onChange}: {value: string; onChange: (value: string) => void}) {
  const id = useId();
  return <label>{t('Venue time zone')}
    <input list={id} value={value} placeholder="America/Chicago" maxLength={64} onChange={e => onChange(e.target.value)} />
    <datalist id={id}>
      {['America/Chicago', 'America/New_York', 'America/Denver', 'America/Los_Angeles', 'America/Phoenix', 'Asia/Taipei', 'UTC'].map(zone => <option key={zone} value={zone} />)}
    </datalist>
    <span className="field-hint">{t('Choose the venue time zone. This does not change the scheduled time.')}</span>
  </label>;
}
