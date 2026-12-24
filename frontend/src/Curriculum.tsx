import { useEffect, useState } from 'react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { ErrorBox, Modal, Spinner } from './ui';

type CourseTemplate = {
  id: string; title: string; summary: string; source: string;
  lessons: { heading: string; body: string }[];
  questions: { prompt: string; choices: string[]; answer: number; explanation: string }[];
};
type Installed = { id: number; title: string; published: boolean };
type Pack = {
  items: CourseTemplate[]; installed: string[]; created: number;
  records?: Record<string, Installed & {exams: Installed[]}>;
};

export default function Curriculum({go}: {go: (path: string) => void}) {
  const locale = useLocale();
  const [country, setCountry] = useState('');
  const [search, setSearch] = useState('');
  const [pack, setPack] = useState<Pack | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [required, setRequired] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [added, setAdded] = useState<number | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!country) return;
    let active = true;
    api<Pack>(`settings/curriculum/?country=${country}`, 'GET', undefined, 15000)
      .then(result => { if (active) setPack(result); })
      .catch(reason => { if (active) setError(reason.message); });
    return () => { active = false; };
  }, [country, retry]);

  function choose(value: string) {
    setCountry(value);
    setSearch('');
    setPack(null);
    setError('');
    setSelected([]);
    setRequired(false);
    setAdded(null);
  }
  async function install() {
    setBusy(true);
    setError('');
    setAdded(null);
    try {
      const result = await api<Pack>('settings/curriculum/', 'POST', { country, ids: selected, ...(required && {required_training: true}) }, 60000);
      setPack(result);
      setSelected([]);
      setRequired(false);
      setAdded(result.created);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }
  const query = search.trim().normalize('NFKC').toLowerCase();
  const filtered = pack?.items.filter(item => !query || [
    item.title, item.summary, pack.records?.[item.id]?.title,
    ...item.lessons.flatMap(lesson => [lesson.heading, lesson.body]),
    ...item.questions.map(question => question.prompt),
    ...(pack.records?.[item.id]?.exams.map(exam => exam.title) ?? []),
  ].some(text => text?.normalize('NFKC').toLowerCase().includes(query))) ?? [];
  const available = filtered.filter(item => !pack?.installed.includes(item.id)).map(item => item.id);
  const title = t('Starter courses and exams');
  return <section className="panel settings-section" aria-label={title}>
    <div className="management-section-heading"><h2>{title}</h2></div>
    <div className="settings-body">
      <p>{t('Choose a country to preview lessons, questions and answers.')}</p>
      <button className="btn" onClick={() => choose(locale === 'zh-TW' ? 'TW' : 'US')}>{t('Browse courses')}</button>
    </div>
    {country && <Modal title={title} wide onClose={() => choose('')} closeDisabled={busy}>
      <div className="modal-form curriculum">
        <label>{t('Country')}
          <select value={country} disabled={busy} onChange={e => choose(e.target.value)}>
            <option value="TW">{t('Taiwan · Traditional Chinese')}</option>
            <option value="US">{t('United States · English')}</option>
          </select>
        </label>
        <p>{t('Each course includes a linked exam. Review and publish each draft separately. Existing courses stay unchanged.')}</p>
        <ErrorBox message={error} />
        {!pack && (error ? <button className="btn" onClick={() => { setError(''); setRetry(n => n + 1); }}>{t('Try again')}</button> : <Spinner />)}
        {added !== null && <div role="status" className="notice">{t('Added {count} courses with linked exams. Review the drafts in Trainings and Exams.', { count: added })}</div>}
        {pack && <>
          <label>{t('Search courses')}
            <input type="search" value={search} onChange={e => setSearch(e.target.value)} />
          </label>
          <div className="curriculum-actions">
            <label className="checkbox-label"><input type="checkbox" disabled={!available.length || busy}
              checked={available.length > 0 && available.every(id => selected.includes(id))}
              onChange={e => setSelected(e.target.checked
                ? [...new Set([...selected, ...available])]
                : selected.filter(id => !available.includes(id)))} />
              {t('Select all available ({count})', { count: available.length })}</label>
            {selected.length > 0 && <button className="text-btn" disabled={busy}
              onClick={() => { setSelected([]); setRequired(false); }}>{t('Clear selection')}</button>}
            {selected.length > 0 && <label className="checkbox-label">
              <input type="checkbox" checked={required} disabled={busy} onChange={e => setRequired(e.target.checked)}/>
              {t('Require a passing exam for training completion')}
            </label>}
            <button className="btn primary" disabled={busy || !selected.length} onClick={install}>
              {busy ? t('Adding drafts…') : t('Add drafts ({count})', { count: selected.length })}
            </button>
          </div>
          {!filtered.length && <p role="status">{t('No matching courses or exams')}</p>}
          {filtered.map(item => {
            const installed = pack.installed.includes(item.id);
            const course = pack.records?.[item.id];
            return <article key={item.id}>
              <label className="checkbox-label"><input type="checkbox" disabled={busy || installed}
                checked={selected.includes(item.id)} onChange={e => setSelected(e.target.checked
                  ? [...selected, item.id] : selected.filter(id => id !== item.id))} />
                <strong>{item.title}</strong>{installed && <span className="badge">{t('Already added')}</span>}
              </label>
              <p>{item.summary}</p>
              {course && <div className="curriculum-records">
                <div>
                  <span>{course.title} · {t(course.published ? 'Published' : 'Draft')}</span>
                  <button className="text-btn" disabled={busy}
                    onClick={() => go(`/authoring?course=${course.id}&action=edit`)}>{t('Edit course')}</button>
                </div>
                {course.exams.map(exam => <div key={exam.id}>
                  <span>{exam.title} · {t(exam.published ? 'Published' : 'Draft')}</span>
                  <button className="text-btn" disabled={busy}
                    onClick={() => go(`/exams?exam=${exam.id}&action=edit`)}>{t('Edit exam')}</button>
                </div>)}
                {!course.exams.length && <p>{t('No exam is linked to this course.')}</p>}
              </div>}
              <details>
                <summary>{t('{lessons} lessons · {questions} questions', { lessons: item.lessons.length, questions: item.questions.length })}</summary>
                {item.lessons.map(lesson => <div key={lesson.heading}><h3>{lesson.heading}</h3><p>{lesson.body}</p></div>)}
                <a href={item.source} target="_blank" rel="noreferrer">{t('Further reading')}</a>
                <ol>{item.questions.map(q => <li key={q.prompt}>
                  <strong>{q.prompt}</strong>
                  <ul>{q.choices.map(choice => <li key={choice}>{choice}</li>)}</ul>
                  <p>{t('Correct answer') + ' · ' + q.choices[q.answer]}</p>
                  <p>{q.explanation}</p>
                </li>)}</ol>
              </details>
            </article>;
          })}
        </>}
      </div>
    </Modal>}
  </section>;
}
