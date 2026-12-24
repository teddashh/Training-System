import { useEffect, useState } from 'react';
import { api } from './api';
import { appPath } from './paths';
import { t, useLocale } from './i18n';
import { Badge, ErrorBox, Modal, Spinner } from './ui';
import TimeDisplay from './TimeDisplay';
import type { Course, CourseSection, GradingPolicy } from './types';

import { qualificationLabels } from './courseProgress';

type Report = {
  policy: GradingPolicy | null;
  revision: number;
  stale: boolean;
  count: number;
  page: number;
  exams: {id:number; title:string; published:boolean}[];
  rows: {
    qualification?: keyof typeof qualificationLabels | null;
    person:string; username:string; session:string; progress:number|null;
    completed_at:string|null; modules:CourseSection[]; score:number|null;
    grade:string|null; scores:Record<number, number>;
  }[];
};

function editable(report: Report): GradingPolicy {
  const saved = report.policy;
  return {
    name: saved?.name || t('Course grade'), visible: saved?.visible ?? false,
    course_weight: saved?.course_weight ?? 100,
    ranges: saved?.ranges || [{minimum: 70, label: t('Proficient')}, {minimum:0, label:t('Needs practice')}],
    exams: report.exams.map(exam => ({id:exam.id, weight:saved?.exams.find(item => item.id === exam.id)?.weight ?? 0})),
  };
}

export default function CourseGrades({course, personal = false, onClose}: {
  course: Course; personal?: boolean; onClose: () => void;
}) {
  useLocale();
  const [report, setReport] = useState<Report | null>(null);
  const [policy, setPolicy] = useState<GradingPolicy | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const [page, setPage] = useState(1);
  const path = `courses/${course.id}/grades/`;
  const total = policy ? policy.exams.reduce((sum, item) => sum + item.weight, policy.course_weight) : 0;
  useEffect(() => {
    let active = true;
    setBusy(true); setError('');
    api<Report>(path + (personal ? '?mine=1' : '?page=' + page))
      .then(result => {
        if (!active) return;
        setReport(result);
        if (!personal) setPolicy(previous => previous ?? editable(result));
      })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [path, personal, page]);

  async function save(remove = false) {
    if (!report || !policy || busy || personal) return;
    if (remove && !window.confirm(t('Clear this grading policy? Recorded progress and exam results will stay.'))) return;
    setBusy(true); setError(''); setSaved(false);
    try {
      const result = await api<Report>(path + '?page=' + page, 'POST', {
        revision: report.revision, policy: remove ? null : {...policy, exams:policy.exams.filter(item => item.weight > 0)},
      });
      setReport(result); setPolicy(editable(result)); setSaved(true);
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <Modal title={t(personal ? 'My course progress' : 'Progress and grades')} wide onClose={onClose} closeDisabled={busy}>
    <div className="modal-form">
      <div className="heading-actions">
        <h3>{course.title}</h3>
        {!personal && report && <a className="btn" href={appPath('/api/' + path + '?csv=1')}>{t('Export grade CSV')}</a>}
      </div>
      <ErrorBox message={error}/>
      {!report && busy && <Spinner/>}
      {report?.stale && <p className="notice">{t('A weighted exam was unlinked. Update the weights to resume grading.')}</p>}
      {report && policy && !personal && <details className="course-options" open={report.stale || undefined}>
        <summary>{t('Grading policy')}</summary>
        <form onChange={() => setSaved(false)} onSubmit={event => {event.preventDefault(); void save();}}>
          <fieldset disabled={busy} className="modal-form">
            <p className="field-hint">{t('Use whole percentages. Each exam uses its highest graded score. A missing score or unknown progress leaves the grade pending. Zero weight excludes a component.')}</p>
            <div className="form-grid">
              <label>{t('Scale name')}<input value={policy.name} required maxLength={100} onChange={e => setPolicy({...policy, name:e.target.value})}/></label>
              <label>{t('Course progress weight (%)')}<input type="number" min={0} max={100} required value={policy.course_weight}
                onChange={e => setPolicy({...policy, course_weight:Number(e.target.value)})}/></label>
            </div>
            {!!policy.exams.length && <><strong>{t('Exam weights (%)')}</strong>
              <div className="form-grid">{policy.exams.map((item, i) =>
                <label key={item.id}>{report.exams[i].title} (#{item.id})
                  <input type="number" required min={0} max={100} value={item.weight} onChange={e => setPolicy({...policy,
                    exams:policy.exams.map(entry => entry.id === item.id ? {...entry, weight:Number(e.target.value)} : entry)})}/>
                </label>)}</div></>}
            <p className="notice" aria-live="polite">{t('Total weight {total}%', {total})} {total !== 100 && t('The weights must add up to 100%.')}</p>
            {policy.ranges.map((band, i) => <div className="form-grid" key={i}>
              <label>{t('Grade label')}<input required maxLength={40} value={band.label} onChange={e => setPolicy({...policy,
                ranges:policy.ranges.map((entry, j) => i === j ? {...entry, label:e.target.value} : entry)})}/></label>
              <label>{t('Minimum score')}<input type="number" required min={0} max={100} value={band.minimum} onChange={e => setPolicy({...policy,
                ranges:policy.ranges.map((entry, j) => i === j ? {...entry, minimum:Number(e.target.value)} : entry)})}/></label>
              <button className="text-btn" type="button" disabled={policy.ranges.length === 1} onClick={() => {
                setSaved(false); setPolicy({...policy, ranges:policy.ranges.filter((_, j) => i !== j)});
              }}>{t('Remove grade band')}</button>
            </div>)}
            <button className="btn" type="button" disabled={policy.ranges.length >= 20} onClick={() => {
              setSaved(false); setPolicy({...policy, ranges:[...policy.ranges, {minimum:0, label:''}]});
            }}>{t('Add grade band')}</button>
            <label className="checkbox-label"><input type="checkbox" checked={policy.visible}
              onChange={e => setPolicy({...policy, visible:e.target.checked})}/>{t('Show grades to participants')}</label>
            <div className="heading-actions">
              <button className="btn primary" disabled={total !== 100}>{t('Save grading policy')}</button>
              {report.policy && <button type="button" className="text-btn" onClick={() => void save(true)}>{t('Remove grading policy')}</button>}
            </div>
          </fieldset>
        </form>
      </details>}
      {saved && <p role="status" className="notice success">{t('Grading policy saved.')}</p>}
      {report?.policy && <h3>{report.policy.name}</h3>}
      {report && report.count === 0 && <p>{t('No approved participants yet.')}</p>}
      {report?.rows.map(row => <section className="form-section" key={row.username}>
        {!personal && <h3>{row.person}</h3>}
        {!personal && <p className="muted">{row.username}</p>}
        {row.qualification && <Badge tone={row.qualification === 'qualified' ? 'teal' : 'blue'}>
          {t(qualificationLabels[row.qualification])}
        </Badge>}
        {row.session && <p>{row.session}</p>}
        <div className="heading-actions">
          <span>{t('Progress')}</span><strong>{row.progress == null ? t('Not recorded') : row.progress + '%'}</strong>
          {row.completed_at && <TimeDisplay start={row.completed_at}/>}
        </div>
        {report.policy && !report.stale && <>
          <p>{t('Course grade')} · <strong>{row.score == null ? t('Grade pending') : row.score + '% · ' + row.grade}</strong></p>
          <p>{t('Progress')} × {report.policy.course_weight}%</p>
          {report.policy.exams.map(exam => <p key={exam.id}>
            {report.exams.find(e => e.id === exam.id)?.title} × {exam.weight}% · {row.scores[exam.id] == null ? t('Grade pending') : row.scores[exam.id] + '%'}
          </p>)}
        </>}
        <details open={personal || undefined}>
          <summary>{t('Completion evidence')}</summary>
          {!row.modules.length && <p>{t('No section records yet.')}</p>}
          {row.modules.map((item, i) => <p key={i}>
            {item.title || t('Section {number}', {number:i+1})} · {t(item.completed ? 'Completed' : 'Not recorded')}
            {item.completed_at && <TimeDisplay start={item.completed_at}/>}
          </p>)}
        </details>
      </section>)}
      <div className="modal-footer">
        {report && report.count > 25 && <>
          <button className="btn" disabled={busy || page <= 1} onClick={() => setPage(page-1)}>{t('Previous')}</button>
          <span>{t('Page {page} of {pages}', {page:report.page, pages:Math.ceil(report.count / 25)})}</span>
          <button className="btn" disabled={busy || page*25 >= report.count} onClick={() => setPage(page+1)}>{t('Next')}</button>
        </>}
        <button className="btn" disabled={busy} onClick={onClose}>{t('Close')}</button>
      </div>
    </div>
  </Modal>;
}
