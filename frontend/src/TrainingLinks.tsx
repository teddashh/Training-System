import {useEffect, useState} from 'react';
import {api} from './api';
import {Badge, ErrorBox, Modal} from './ui';
import {countLabel, getLocale, t, useLocale} from './i18n';
import {formatDateTime} from './datetime';
import {trainingLinkOptions} from './materialSettings';
import type {TrainingLink, LinkMaterials} from './types';
export default function TrainingLinks({courseId,hasQuiz}: {courseId:number;hasQuiz:boolean}) {
  useLocale();
  const [open,setOpen]=useState(false),[loading,setLoading]=useState(false),[rows,setRows]=useState<TrainingLink[]>([]),[materials,setMaterials]=useState<LinkMaterials>('set');
  const [attempts,setAttempts]=useState(1),[days,setDays]=useState(90),[error,setError]=useState(''),[busy,setBusy]=useState(false),[copied,setCopied]=useState('');
  const [revoking,setRevoking]=useState<TrainingLink|null>(null);
  const base=`courses/${courseId}/links/`;
  useEffect(()=>{if(!open)return;let active=true;setError('');setLoading(true);api<TrainingLink[]>(base).then(rows=>{if(active)setRows(rows);}).catch(e=>{if(active)setError(e.message);}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[open,base]);
  async function create(e:React.FormEvent){e.preventDefault();e.stopPropagation();setBusy(true);setError('');try{const row=await api<TrainingLink>(base,'POST',{...(hasQuiz?{materials}:{}),max_attempts:hasQuiz?attempts:1,days});setRows(rows=>[row,...rows]);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function copy(row:TrainingLink){setError('');try{await navigator.clipboard.writeText(row.url!);setCopied(row.id);}catch{setError(t('Clipboard unavailable. Select and copy the link manually.'));}}
  async function revoke(row:TrainingLink){setBusy(true);setError('');try{await api(base+row.id+'/revoke/','POST',{});setRows(rows=>rows.map(r=>r.id===row.id?{...r,revoked:true,state:'revoked',url:null}:r));setRevoking(null);}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  const states={active:'Active',expired:'Expired',revoked:'Disabled'};
  return <><button type="button" className="btn" onClick={()=>setOpen(true)}>{t('Link without registration')}</button>
    {open&&<Modal title={t('Link without registration')} className="training-links" onClose={()=>setOpen(false)} closeDisabled={busy}>
      <div className="modal-form">{!revoking&&<ErrorBox message={error}/>}
      {loading&&<p role="status">{t('Loading…')}</p>}
      <ul className="general-invitation-list">{rows.map(row=>{const materialLabel=trainingLinkOptions.find(([value])=>value===(row.materials??'set'))?.[1];return <li key={row.id}>
        <div className="general-invitation-details"><Badge tone={row.state==='active'?'teal':'neutral'}>{t(states[row.state])}</Badge>
          <small className="cell-note">{countLabel(row.participants,'{count} participant','{count} participants')}</small>
          <small className="cell-note">{t('Expires')}: {formatDateTime(row.expires_at,getLocale())}</small>
        </div>
        {hasQuiz&&materialLabel&&<small>{t('Materials and lessons')}: {t(materialLabel)}</small>}
        {row.url&&<input aria-label={t('Link without registration')} readOnly value={row.url} onFocus={e=>e.target.select()}/>}
        <div className="heading-actions">
          {row.url&&<button type="button" className="btn" onClick={()=>void copy(row)}>{t(copied===row.id?'Link copied':'Copy link')}</button>}
          {row.state!=='revoked'&&<button type="button" className="btn danger-text" disabled={busy||loading} onClick={()=>{setError('');setRevoking(row);}}>{t('Disable')}</button>}
        </div>
      </li>;})}</ul>
      <form onSubmit={create}><fieldset className="course-editor-fields" disabled={busy||loading}>
        {hasQuiz&&<label>{t('Materials and lessons')}<select aria-label={t('Materials and lessons')} value={materials} onChange={e=>setMaterials(e.target.value as LinkMaterials)}>{trainingLinkOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>}
        <div className="form-grid">{hasQuiz&&<label>{t('Quiz attempts')}<input type="number" min={1} max={100} required value={attempts} onChange={e=>setAttempts(Number(e.target.value))}/></label>}
          <label>{t('Valid for (days)')}<input type="number" min={1} max={365} required value={days} onChange={e=>setDays(Number(e.target.value))}/></label></div>
        <div className="modal-footer"><button className="btn primary" disabled={busy}>{t(busy?'Creating…':'Create link')}</button></div>
      </fieldset></form></div>
    </Modal>}
    {revoking&&<Modal title={t('Disable link?')} closeDisabled={busy} onClose={()=>setRevoking(null)}>
      <div className="modal-form">
        <p>{t('This link stops working immediately for everyone who entered through it, including active attempts. Saved answers and attempt usage are retained.')}</p>
        <ErrorBox message={error}/>
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={()=>setRevoking(null)}>{t('Cancel')}</button>
          <button type="button" className="btn primary" disabled={busy||loading} onClick={()=>void revoke(revoking)}>{t('Disable')}</button>
        </div>
      </div>
    </Modal>}
  </>;
}
