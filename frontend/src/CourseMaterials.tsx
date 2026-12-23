import {useEffect, useMemo, useRef, useState} from 'react';
import {ArrowDown, ArrowUp} from 'lucide-react';
import {api} from './api';
import {appPath} from './paths';
import {t, useLocale} from './i18n';
import {ErrorBox} from './ui';
import {materialVideoUpload, UploadCancelled} from './materialVideoUpload';
import {materialVideoRequests} from './materialVideoRequests';
import type {Course, Material, MaterialTiming} from './types';

import {accessOptions, timingOptions, organizerSelects, materialUploadTypes} from './materialSettings';
import MaterialList, {MaterialTitle} from './MaterialList';
export default function CourseMaterials({course,edit=false,onItems}:{course:Course;edit?:boolean;onItems?:(items:Material[])=>void}) {
  useLocale();
  const [items,setItems]=useState<Material[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false),[loading,setLoading]=useState(true);
  const [title,setTitle]=useState(''),[url,setUrl]=useState(''),[file,setFile]=useState<File|null>(null),[kind,setKind]=useState('file'),[fileKey,setFileKey]=useState(0);
  const [access,setAccess]=useState('download'),[timing,setTiming]=useState<MaterialTiming>('always');
  const hasQuiz=!!course.assessments?.length;
  const uploadTypes=materialUploadTypes();
  const base=`courses/${course.id}/materials/`;
  const uploader=useMemo(()=>materialVideoUpload(materialVideoRequests(appPath('/api/'+base))),[base]);
  const [progress,setProgress]=useState<number|null>(null);
  useEffect(()=>{
    const cancel=()=>{void uploader.cancel();};
    window.addEventListener('pagehide',cancel);
    return()=>{window.removeEventListener('pagehide',cancel);cancel();};
  },[uploader]);
  const generation=useRef(0);
  const [drafts,setDrafts]=useState<Record<number,string>>({});
  async function refresh(){const request=++generation.current;const rows=await api<Material[]>(base);if(request===generation.current){setItems(rows);onItems?.(rows);setLoading(false);}}
  useEffect(()=>{let active=true;setLoading(true);setDrafts({});void refresh().catch(e=>{if(active){setError(e.message);setLoading(false);}});return()=>{active=false;generation.current++;};},[base]);
  async function run(action:()=>Promise<unknown>){setBusy(true);setError('');try{await action();await refresh();}catch(e){setError((e as Error).message);}finally{setBusy(false);}}
  async function add(){
    setBusy(true);setError('');
    try{
      const fields={title,access:kind==='file'&&file&&/\.(pdf|mp4)$/i.test(file.name)?access:'download',timing};
      if(kind==='file'&&file&&/\.mp4$/i.test(file.name)){
        setProgress(0);
        const added=await uploader.run(file,fields,setProgress);
        setItems(current=>[...current.filter(item=>item.id!==added.id),added]);setLoading(false);
      }else{
        const data=new FormData();
        for(const [key,value] of Object.entries(fields))data.append(key,value);
        if(kind==='file'&&file)data.append('file',file);else data.append('url',url);
        await api(base,'POST',data);
      }
      setTitle('');setUrl('');setFile(null);setFileKey(v=>v+1);
      await refresh();
    }catch(e){if(!(e instanceof UploadCancelled))setError(t((e as Error).message));}
    finally{setBusy(false);setProgress(null);}
  }
  function move(index:number,delta:number){const next=[...items];[next[index],next[index+delta]]=[next[index+delta],next[index]];void run(()=>api(base,'POST',{order:next.map(item=>item.id)}));}
  return <section className="form-section materials-section"><h3>{t('Materials')}</h3><ErrorBox message={error}/>
    {loading?<p role="status">{t('Loading…')}</p>:!edit?<><MaterialList items={items} onUnavailable={()=>{void refresh().catch(e=>setError(e.message));}}/>{!items.length&&<p className="muted">{t('No materials yet.')}</p>}</>:!items.length?<p className="muted">{t('No materials yet.')}</p>:<div className="session-list">{items.map((item,index)=><div className="session-row material-row material-row-edit" key={item.id}>
      <MaterialTitle item={item} showTraining={false} edit/>
      <div className="heading-actions material-row-actions">
        <button type="button" className="icon-btn" disabled={busy||index===0} aria-label={t('Move material up')} onClick={()=>move(index,-1)}><ArrowUp size={16}/></button>
        <button type="button" className="icon-btn" disabled={busy||index===items.length-1} aria-label={t('Move material down')} onClick={()=>move(index,1)}><ArrowDown size={16}/></button>
        <button type="button" className="btn danger-text" disabled={busy} onClick={()=>void run(()=>api(base+item.id+'/','DELETE'))}>{t('Delete')}</button></div>
      <div className="material-controls">
        {organizerSelects(item,hasQuiz).access&&<label>{t('Access')}<select aria-label={t('Access')} disabled={busy} value={item.access??'download'} onChange={e=>void run(()=>api(base+item.id+'/','PATCH',{access:e.target.value}))}>{accessOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>}
        {organizerSelects(item,hasQuiz).timing&&<label>{t('Available')}<select aria-label={t('Available')} disabled={busy} value={item.timing??'always'} onChange={e=>void run(()=>api(base+item.id+'/','PATCH',{timing:e.target.value}))}>{timingOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>}
        <div className="material-name"><label>{t('Title')}<input maxLength={200} value={drafts[item.id] ?? item.title} disabled={busy} onChange={e=>setDrafts({...drafts,[item.id]:e.target.value})}/></label>
        <button type="button" className="btn" disabled={busy||!(drafts[item.id] ?? item.title).trim()} onClick={()=>void run(async()=>{await api(base+item.id+'/','PATCH',{title:drafts[item.id] ?? item.title});setDrafts(current=>{const next={...current};delete next[item.id];return next;});})}>{t('Rename')}</button></div></div>
    </div>)}</div>}
    {edit&&<fieldset className="course-editor-fields" disabled={busy}><div className="form-grid">
      <label>{t('Material type')}<select value={kind} onChange={e=>setKind(e.target.value)}><option value="file">{t('File')}</option><option value="link">{t('Link')}</option></select></label>
      <label>{t('Title')}<input value={title} maxLength={200} onChange={e=>setTitle(e.target.value)}/></label>
      {kind==='file'?<label className="span-2">{t('File')}<input key={fileKey} type="file" accept={uploadTypes.accept} onChange={e=>{void uploader.cancel();setFile(e.target.files?.[0]||null);}}/><span className="field-hint">{t(uploadTypes.hint)}</span></label>:<label className="span-2">{t('Link')}<input type="url" value={url} placeholder="https://" onChange={e=>setUrl(e.target.value)}/></label>}
      {kind==='file'&&file&&/\.(pdf|mp4)$/i.test(file.name)&&<label>{t('Access')}<select aria-label={t('Access')} value={access} onChange={e=>setAccess(e.target.value)}>{accessOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>}
      {(hasQuiz||timing!=='always')&&<label>{t('Available')}<select aria-label={t('Available')} value={timing} onChange={e=>setTiming(e.target.value as MaterialTiming)}>{timingOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>}
    </div><button type="button" className="btn" disabled={busy||!title.trim()||(kind==='file'?!file:!url.startsWith('https://'))} onClick={()=>void add()}>{t(busy?'Saving…':'Add material')}</button></fieldset>}
    {progress!==null&&<div className="course-editor-fields">
      <p role="status">{t('Uploading… {percent}%',{percent:progress})}</p>
      <div className="progress" aria-hidden="true"><i style={{width:`${progress}%`}}/></div>
      <button type="button" className="btn" onClick={()=>void uploader.cancel()}>{t('Cancel')}</button>
    </div>}
  </section>;
}
