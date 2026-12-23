import { useId, useState } from 'react';
import { api } from './api';
import { browserTimeZone, validTimeZone } from './datetime';
import { t } from './i18n';
import type { User } from './types';
import { ErrorBox, Modal } from './ui';

type Props = {user:User; onClose:()=>void; onSaved:(user:User)=>void};
const zones = ['UTC', ...(Intl.supportedValuesOf?.('timeZone') ?? [
  'America/Chicago', 'America/New_York', 'America/Denver', 'America/Los_Angeles', 'America/Phoenix', 'Asia/Taipei',
])];

export default function MyProfile({user,onClose,onSaved}:Props) {
  const zoneList = useId();
  const [name,setName] = useState(user.display_name);
  const [zone,setZone] = useState(user.time_zone || '');
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [stage,setStage] = useState<'profile'|'request'|'verify'>('profile');
  const [email,setEmail] = useState('');
  const [password,setPassword] = useState('');
  const [currentCode,setCurrentCode] = useState('');
  const [code,setCode] = useState('');
  const [requiresCurrent,setRequiresCurrent] = useState(false);
  function changeStage(next:typeof stage) {
    setStage(next);
    setError('');
    setCurrentCode('');
    setCode('');
    setPassword('');
  }
  async function submit(event:React.FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      if (stage === 'profile') {
        const changes: {display_name?:string; time_zone?:string} = {};
        if (user.can_edit_name && name.trim() !== user.display_name) changes.display_name = name.trim();
        // Blank also represents an automatic notification zone learned at enrollment.
        if (zone.trim() !== (user.time_zone || '')) {
          if (zone.trim() && !validTimeZone(zone.trim())) throw new Error(t('Choose a valid time zone.'));
          changes.time_zone = zone.trim();
        }
        if (!Object.keys(changes).length) return onClose();
        const updated = await api<{user:User}>('auth/profile/','PATCH',changes);
        onSaved(updated.user);
      } else if (stage === 'request') {
        const sent = await api<{requires_current_code:boolean}>('auth/profile/email/request/','POST',{
          email:email.trim(), ...(user.email ? {} : {current_password:password}),
        },30000);
        setRequiresCurrent(sent.requires_current_code);
        changeStage('verify');
      } else {
        const updated = await api<{user:User}>('auth/profile/email/verify/','POST',{current_code:currentCode,code});
        onSaved(updated.user);
      }
    } catch(e) {
      setError((e as Error).message);
    } finally { setBusy(false); }
  }
  return <Modal title={t('My profile')} onClose={onClose}>
    <form className="modal-form" onSubmit={submit}>
      <strong>{user.username}</strong>
      {user.employee_id && <span>{t('Employee ID')} · {user.employee_id}</span>}
      {user.department && <span>{t('Department')} · {user.department}</span>}
      {user.email && <span className="profile-address">{t('Current email')} · {user.email}</span>}
      <ErrorBox message={error}/>
      {stage === 'profile' && <>
        <label>{t('Display name')}
          <input required maxLength={100} value={name} disabled={busy || !user.can_edit_name} onChange={e=>setName(e.target.value)}/>
        </label>
        {!user.can_edit_name && <p className="field-hint">{t('Your organization manages your name and email.')}</p>}
        <label>{t('Display time zone')}
          <input list={zoneList} value={zone} placeholder={browserTimeZone() || 'UTC'} maxLength={64}
            disabled={busy} onChange={e=>setZone(e.target.value)}/>
        </label>
        <datalist id={zoneList}>{zones.map(value=><option key={value} value={value}/>)}</datalist>
        <p className="field-hint">{t('Schedules and notifications use this time zone. Leave it blank to follow your device. Scheduling forms still use your computer time zone.')}</p>
        <div className="modal-footer">
          {user.can_change_email && <button type="button" className="btn" disabled={busy} onClick={()=>changeStage('request')}>{t('Change email')}</button>}
          <button className="btn primary" disabled={busy || !!user.can_edit_name && !name.trim()}>{t('Save profile')}</button>
        </div>
      </>}
      {stage === 'request' && <>
        <label>{t('New email address')}
          <input required maxLength={254} autoComplete="email" type="email" value={email} disabled={busy} onChange={e=>setEmail(e.target.value)}/>
        </label>
        {!user.email && <label>{t('Current password')}
          <input required autoComplete="current-password" type="password" value={password} disabled={busy} onChange={e=>setPassword(e.target.value)}/>
        </label>}
        <p>{user.email ? t('We will send a different code to each address. Enter both codes here within 10 minutes.')
          : t('Enter your password and verify your new address with a code.')}</p>
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={()=>changeStage('profile')}>{t('Back')}</button>
          <button className="btn primary" disabled={busy}>{t('Send verification codes')}</button>
        </div>
      </>}
      {stage === 'verify' && <>
        <p className="profile-address">{t('New email address')} · {email}</p>
        {requiresCurrent && <label>{t('Code sent to current email')}
          <input required pattern="[0-9]{6}" inputMode="numeric" maxLength={6} value={currentCode} disabled={busy}
            onChange={e=>setCurrentCode(e.target.value)}/>
        </label>}
        <label>{t('Code sent to new email')}
          <input required pattern="[0-9]{6}" inputMode="numeric" maxLength={6} value={code} disabled={busy}
            onChange={e=>setCode(e.target.value)}/>
        </label>
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={()=>changeStage('request')}>{t('Request new codes')}</button>
          <button className="btn primary" disabled={busy}>{t('Verify and change email')}</button>
        </div>
      </>}
    </form>
  </Modal>;
}
