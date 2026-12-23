import { lazy, Suspense, useEffect, useState } from 'react';
import { ArrowRight, Clock3, ListChecks, Play } from 'lucide-react';
import { api } from '../src/api';
import { LanguagePicker, t, useLocale } from '../src/i18n';
import { appPath } from '../src/paths';
import type { Course } from '../src/types';
import { ErrorBox, Spinner } from '../src/ui';
import { catalogue } from './showcase/library';
import type { DemoState } from './state';

const ScormPlayer = lazy(() => import('../src/Courses').then(({ScormPlayer}) => ({default: ScormPlayer})));
const ScormReport = lazy(() => import('../src/ScormReport'));

export default function Showcase({state}: {state: DemoState}) {
  const lang = useLocale();
  const [courses, setCourses] = useState<Course[]>();
  const [playing, setPlaying] = useState<Course>();
  const [error, setError] = useState('');
  const [report, setReport] = useState<{course:Course; mine:boolean}>();
  const saved = () => { /* State is read again when the player closes. */ };
  useEffect(() => {
    let active = true;
    api<Course[]>('courses/').then(rows => {
      if (!active) return;
      setCourses(rows);
      const slug = new URLSearchParams(location.search).get('course');
      if (!slug) return;
      const target = rows.find(c => c.package?.id === 'demo-' + slug && c.can_learn);
      if (target) setPlaying(target);
      else setError(t('Course unavailable'));
      if (!target) history.replaceState({}, '', appPath('/'));
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, []);
  function closeCourse() {
    history.replaceState({}, '', appPath('/'));
    setPlaying(undefined);
  }
  return <main className="showcase">
    <nav>
      <strong>Training System <span> / SCORM 2004</span></strong>
      <LanguagePicker />
      <a className="btn" href={appPath('/?route=' + encodeURIComponent(appPath('/my-training')))}>{t('Open workspace')} <ArrowRight size={16}/></a>
    </nav>
    <h1>{t('Make the call')}</h1>
    <p>{t('Inspect the evidence, choose a response and see the outcome. Close a lesson to resume it or inspect your SCORM record in this tab.')}</p>
    <ErrorBox message={error} />
    {!courses && !error && <Spinner />}
    <div className="case-grid">
      {catalogue.map((item, index) => {
        const course = courses?.find(c => c.package?.id === 'demo-' + item.slug && c.can_learn);
        if (!course) return null;
        const last = state.data.scormActivity.find(a => a.user === state.data.userId && a.course === course.id && a.saved_at);
        return <article key={item.slug} data-course={item.slug}>
          <img width="1200" height="600" src={appPath('/covers/' + item.cover + '.svg')} alt="" />
          <section>
            <div className="case-meta"><strong>0{index + 1} / {item.role[lang]}</strong><span><Clock3 size={15}/> {t('4 min')}</span></div>
            <h2>{item.title[lang]}</h2>
            <p>{item.summary[lang]}</p>
            {last && <strong className="case-result">{last.score != null ? last.score + '% · ' +
              (last.success === 'passed' ? t('Passed') : t('Failed')) : t('In progress') + ' · ' + (last.interactions?.length || 0) + (last.interactions?.[1]?.result === 'incorrect' ? '/5' : '/4')}</strong>}
            <div className="case-actions">
              <button className="btn primary" onClick={() => {
                history.replaceState({}, '', appPath('/?course=' + item.slug));
                setPlaying(course);
              }}><Play size={16}/>
                {last?.status === 'completed' ? t('Try again') : last ? t('Resume') : t('Play scenario')}</button>
              {last && <button className="btn" onClick={() => setReport({course,mine:true})}><ListChecks size={16}/>{t('My SCORM activity')}</button>}
              <a className="btn" href={appPath('/courses/' + item.slug + '-' + lang + '.zip')}>SCORM ZIP ↓</a>
              {course.can_manage && <button className="text-btn" onClick={() => setReport({course,mine:false})}>{t('Class activity')}</button>}
            </div>
          </section>
        </article>;
      })}
    </div>
    <footer><span>{t('Use the demo bar to switch roles. Reset clears all demo activity.')}</span>
      {state.data.view === 'admin' && <a href={appPath('/?route=' + encodeURIComponent(appPath('/settings')))}>{t('Browse the Taiwan and US course libraries')}</a>}
    </footer>
    <Suspense fallback={<Spinner />}>
      {playing && <ScormPlayer course={playing} onSaved={saved} onClose={closeCourse} />}
      {report && <ScormReport {...report} onClose={() => setReport(undefined)} />}
    </Suspense>
  </main>;
}
