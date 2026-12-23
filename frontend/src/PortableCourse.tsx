import {useState} from 'react';
import {api, downloadFile} from './api';
import {t, useLocale} from './i18n';
import {appPath} from './paths';
import {options} from './options';
import {ErrorBox, Modal} from './ui';
import type {Course} from './types';

const demo = Boolean(import.meta.env.STATIC_DEMO);

export function ExportCourse({course}: {course: Course}) {
  useLocale();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!options.duplicate) return null;
  async function save(kind: 'zip' | 'markdown') {
    if (busy || demo) return;
    setBusy(true);
    setError('');
    try {
      await downloadFile(`courses/${course.id}/portable/?kind=${kind}`, kind === 'zip' ? 'course.zip' : 'course.md');
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <>
    <button type="button" onClick={() => {setError(''); setOpen(true);}}>{t('Export course')}</button>
    {open && <Modal title={t('Export course')} onClose={() => setOpen(false)} closeDisabled={busy}>
      <div className="modal-form">
        <strong style={{overflowWrap:'anywhere'}}>{course.title}</strong>
        <p>{t('Keep the ZIP private. It includes draft lessons, video check answers, downloadable files and exam titles. Exam questions, sessions and learner records stay here.')}</p>
        <p>{t('Markdown contains editable course and lesson text only. Hidden courses, timed content and view-only materials block export.')}</p>
        {demo && <p role="status">{t('Course transfers are disabled in this demo.')}</p>}
        <ErrorBox message={error} />
        <div className="modal-footer" style={{flexWrap:'wrap'}}>
          <button className="btn" type="button" disabled={demo || busy} onClick={() => void save('markdown')}>{t('Download Markdown')}</button>
          <button className="btn primary" type="button" disabled={demo || busy} onClick={() => void save('zip')}>{t('Download ZIP')}</button>
        </div>
      </div>
    </Modal>}
  </>;
}

type Preview = {
  preview: string; title: string; blocks: number; lessons: string[]; materials: string[];
  exams: string[]; choices: Pick<Course, 'id' | 'title'>[];
};

export function ImportCourse({onSaved}: {onSaved: () => void}) {
  useLocale();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<Preview>();
  const [links, setLinks] = useState<string[]>([]);
  const [saved, setSaved] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  function choose(next?: File) {
    setFile(next);
    setPreview(undefined);
    setLinks([]);
    setError('');
  }
  async function submit() {
    if (!file || busy || demo || saved) return;
    setError('');
    setBusy(true);
    const form = new FormData();
    form.set('file', file);
    try {
      if (preview) {
        form.set('preview', preview.preview);
        form.set('mapping', JSON.stringify(links.map(id => id === 'skip' ? null : Number(id))));
        const result = await api<{id:number}>('courses/restore/', 'POST', form, 120_000);
        setSaved(result.id);
        choose();
        onSaved();
      } else {
        const review = await api<Preview>('courses/restore/', 'POST', form, 120_000);
        setPreview(review);
        setLinks(review.exams.map(() => ''));
      }
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <>
    <button type="button" onClick={() => {setSaved(undefined); choose(); setOpen(true);}}>{t('Import course')}</button>
    {open && <Modal title={t('Import course')} closeDisabled={busy} onClose={() => {choose(); setOpen(false);}}>
      <div className="modal-form" aria-busy={busy} style={{overflowWrap:'anywhere'}}>
        {saved ? <>
          <p role="status">{t('Course and lessons saved as drafts. Review permissions before publishing.')}</p>
          <a className="btn primary" href={appPath(`/authoring?course=${saved}&action=edit`)}>{t('Open draft')}</a>
        </> : <>
          <p>{t('Choose a course ZIP up to 100 MB or UTF-8 Markdown up to 4 MB. Previewing creates no records.')}</p>
          <details><summary>{t('Markdown format')}</summary>
            <p>{t('Start with # and the course title. Use ## for sections, > for callouts, ### for modules and #### for lessons. Links and HTML stay plain text.')}</p>
          </details>
          {demo && <p role="status">{t('Course transfers are disabled in this demo.')}</p>}
          <label>{t('Course file')}
            <input type="file" accept=".zip,.md" disabled={demo || busy} onChange={event => choose(event.target.files?.[0])}/>
          </label>
          {preview && <>
            <strong>{preview.title}</strong>
            <p>{t('{blocks} blocks · {lessons} lessons · {materials} materials', {
              blocks:preview.blocks, lessons:preview.lessons.length, materials:preview.materials.length,
            })}</p>
            {!!preview.lessons.length && <details open><summary>{t('Course lessons')}</summary>
              <ol>{preview.lessons.map((title,i) => <li key={i}>{title}</li>)}</ol>
            </details>}
            {!!preview.materials.length && <details open><summary>{t('Lesson materials')}</summary>
              <ol>{preview.materials.map((title,i) => <li key={i}>{title}</li>)}</ol>
            </details>}
            {!!preview.exams.length && <p>{t('Choose a local exam you manage for each link, or skip it. Existing exams will not be published. Confirm within 20 minutes.')}</p>}
            {preview.exams.map((title,i) => <label key={i}>{title}
              <select disabled={busy} value={links[i]} onChange={event => setLinks(links.map((id,j) => j===i ? event.target.value : id))}>
                <option value="">{t('Choose an exam')}</option>
                <option value="skip">{t('Leave unlinked')}</option>
                {preview.choices.map(exam => <option key={exam.id} value={exam.id}
                  disabled={links[i] !== String(exam.id) && links.includes(String(exam.id))}>{exam.title} (#{exam.id})</option>)}
              </select>
            </label>)}
          </>}
          <ErrorBox message={error}/>
          <div className="modal-footer">
            <button type="button" className="btn primary" disabled={demo || !file || busy || links.includes('')} onClick={() => void submit()}>
              {t(preview ? 'Create draft' : 'Preview import')}
            </button>
          </div>
        </>}
      </div>
    </Modal>}
  </>;
}
