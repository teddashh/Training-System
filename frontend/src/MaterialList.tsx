import {lazy, Suspense, useRef, useState} from 'react';
import {FileText, FileSpreadsheet, Presentation, Link as LinkIcon, LockKeyhole, Video} from 'lucide-react';
import {materialIsVideo, materialRow} from './materialSettings';
import type {Material} from './types';
import {t, useLocale} from './i18n';
import {ErrorBox, Modal} from './ui';
type ViewerProps = {item:Material;onClose:()=>void;onUnavailable?:()=>void};
function UnavailableViewer({item,onClose}:ViewerProps) {
  return <Modal title={item.title} onClose={onClose} showLanguagePicker={false}><ErrorBox message={t('The material could not be opened.')}/></Modal>;
}
const MaterialViewer = lazy(()=>import('./MaterialViewer').then(module=>module??{default:UnavailableViewer},()=>({default:UnavailableViewer})));
const VideoMaterialViewer = lazy(()=>import('./VideoMaterialViewer').then(module=>module??{default:UnavailableViewer},()=>({default:UnavailableViewer})));
function Viewer(props:ViewerProps) {
  return materialIsVideo(props.item) ? <VideoMaterialViewer {...props}/> : <MaterialViewer {...props}/>;
}
export function MaterialTitle({item,showTraining=true,edit=false,onOpen}: {item: Material;showTraining?:boolean;edit?:boolean;onOpen?:(item:Material,opener:HTMLElement)=>void}) {
  const [view,setView]=useState(false);
  const opener=useRef<HTMLElement|null>(null);
  function close(){setView(false);opener.current?.focus();}
  const row=materialRow(item,edit),ext=item.filename.split('.').pop()?.toLowerCase();
  const Icon=materialIsVideo(item)?Video:item.kind==='link'||item.url?LinkIcon:ext==='xlsx'?FileSpreadsheet:ext==='pptx'||ext==='ppt'?Presentation:FileText;
  if(row.action==='hidden')return null;
  return <><div className={'material-title'+(row.action==='locked'?' muted':'')}>
    {row.action==='locked'?<LockKeyhole size={18} aria-hidden="true"/>:<Icon size={18} aria-hidden="true"/>}
    {row.action==='link'?<a href={row.href} target="_blank" rel="noopener noreferrer">{item.title}</a>:row.action==='view'?<button type="button" className="text-btn" onClick={e=>{if(onOpen){onOpen(item,e.currentTarget);return;}if(view)return;opener.current=e.currentTarget;setView(true);}}>{item.title}</button>:<span>{item.title}</span>}
    {row.reason&&<small>{t(row.reason)}</small>}
    {showTraining&&item.training&&<small>{item.training}</small>}
    {item.size>0&&row.action!=='locked'&&<small>{item.size>=1024**3?`${(item.size/1024**3).toFixed(1)} GB`:item.size<1024*1024?`${Math.ceil(item.size/1024)} KB`:`${(item.size/1024/1024).toFixed(1)} MB`}</small>}
  </div>{view&&<Suspense fallback={<Modal title={item.title} onClose={close} showLanguagePicker={false}><p role="status">{t('Loading…')}</p></Modal>}><Viewer item={item} onClose={close}/></Suspense>}</>;
}
export default function MaterialList({items,showTraining=true,onUnavailable}: {items: Material[];showTraining?:boolean;onUnavailable?:()=>void}) {
  useLocale();
  // Keep the opened snapshot outside the rows: refreshing a newly hidden row must
  // leave the viewer's refusal visible until the reader closes it.
  const [view,setView]=useState<Material|null>(null);
  const opener=useRef<HTMLElement|null>(null);
  function close(){setView(null);opener.current?.focus();}
  return <><div className="session-list">{items.filter(item=>materialRow(item).action!=='hidden').map(item=><div className="session-row material-row" key={item.id}><MaterialTitle item={item} showTraining={showTraining} onOpen={(item,node)=>{if(view)return;opener.current=node;setView(item);}}/></div>)}</div>
    {view&&<Suspense fallback={<Modal title={view.title} onClose={close} showLanguagePicker={false}><p role="status">{t('Loading…')}</p></Modal>}><Viewer item={view} onClose={close} onUnavailable={onUnavailable}/></Suspense>}</>;
}
