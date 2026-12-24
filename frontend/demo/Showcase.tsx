import { lazy, Suspense, useEffect, useState } from 'react';
import { ArrowRight, BookOpen, ListChecks, LockKeyhole, Play } from 'lucide-react';
import { api } from '../src/api';
import { LanguagePicker, t, useLocale } from '../src/i18n';
import { appPath } from '../src/paths';
import { examLearnerState } from '../src/examLearnerState';
import { RetryMessage, useRetryStatus } from '../src/RetryAvailability';
import type { Assessment, Course } from '../src/types';
import { ErrorBox, Spinner } from '../src/ui';
import { catalogue } from './showcase/library';
import type { DemoState } from './state';

const ScormPlayer = lazy(() => import('../src/Courses').then(({ScormPlayer}) => ({default: ScormPlayer})));
const ScormReport = lazy(() => import('../src/ScormReport'));

function workspace(path: string) {
  return appPath('/?route=' + encodeURIComponent(appPath(path)));
}

function FinalExam({exam}: {exam:Assessment}) {
  const retry = useRetryStatus(exam);
  const status = examLearnerState(exam, retry.now).state;
  const result = exam.last_result;
  const canStart = status === 'ready' || status === 'active' || status === 'retake';
  return <div className="final-exam">
      <strong>{t('End-of-course exam')}</strong>
      <span>{exam.title}</span>
      {result && <a className="exam-result" href={workspace('/attempt/' + result.id)}>
        {t('View exam result')}{result.score != null && ' · ' + result.score + ' · ' + (result.passed ? t('Passed') : t('Failed'))}
      </a>}
      {canStart && <a className="btn exam-start" href={workspace('/exams?exam=' + exam.id + '&action=start')}>
        {status === 'active' ? t('Resume') : status === 'retake' ? t('Retake') : t('Review exam rules')} <ArrowRight size={16}/>
      </a>}
      <RetryMessage value={exam} status={retry} showOpening />
      {!canStart && !result && !retry.waiting && !exam.round_awaiting_grading && <span>{t('Exam unavailable')}</span>}
  </div>;
}

export default function Showcase({state}: {state: DemoState}) {
  const lang = useLocale();
  const [courses, setCourses] = useState<Course[]>();
  const [playing, setPlaying] = useState<Course>();
  const [error, setError] = useState('');
  const [report, setReport] = useState<{course:Course; mine:boolean}>();
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let active = true;
    api<Course[]>('courses/').then(rows => {
      if (!active) return;
      setCourses(rows);
      const slug = new URLSearchParams(location.search).get('course');
      if (!slug) return;
      const target = rows.find(c => c.package?.id === 'demo-' + slug && c.can_learn);
      if (target) {
        const lesson = new URLSearchParams(location.search).get('lesson');
        if (lesson) {
          if (target.enrollment?.completed_at && /^[1-3]$/.test(lesson))
            state.review = {course:target.id, lesson};
          history.replaceState({}, '', appPath('/?course=' + slug));
        }
        setPlaying(target);
      }
      else setError(t('Course unavailable'));
      if (!target) history.replaceState({}, '', appPath('/'));
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [revision]);
  function closeCourse() {
    history.replaceState({}, '', appPath('/'));
    setPlaying(undefined);
    refresh(n => n + 1);
  }
  return <main className="showcase">
    <nav>
      <strong>Training System <span> / SCORM 2004</span></strong>
      <LanguagePicker />
      <a className="btn" href={workspace('/my-training')}>{t('Open workspace')} <ArrowRight size={16}/></a>
    </nav>
    <h1>{t('Workplace training')}</h1>
    <p>{t('Study three lessons, follow the worked examples and save the job checklist. Practice is optional and ungraded.')}</p>
    <ErrorBox message={error} />
    {!courses && !error && <Spinner />}
    <div className="case-grid">
      {catalogue.map((item, index) => {
        const course = courses?.find(c => c.package?.id === 'demo-' + item.slug && c.can_learn);
        if (!course) return null;
        const last = state.data.scormActivity.find(a => a.user === state.data.userId && a.course === course.id && a.saved_at);
        const completed = !!course.enrollment?.completed_at;
        const reviewing = completed && last?.status === 'incomplete';
        return <article key={item.slug} data-course={item.slug}>
          <img width="1200" height="600" src={appPath('/covers/' + item.cover + '.svg')} alt="" />
          <section>
            <div className="case-meta"><strong>0{index + 1} / {item.role[lang]}</strong><span><BookOpen size={15}/> {t('3 lessons')}</span></div>
            <h2>{item.title[lang]}</h2>
            <p>{item.summary[lang]}</p>
            {(completed || last) && <strong className="case-result">{completed ? t('Completed') :
              t('In progress') + ' · ' + (last?.progress ?? 0) + '%'}</strong>}
            <div className="case-actions">
              <button className="btn primary" onClick={() => {
                history.replaceState({}, '', appPath('/?course=' + item.slug));
                setPlaying(course);
              }}><Play size={16}/>
                {reviewing ? t('Resume review') + ' · ' + (last.progress ?? 0) + '%' : completed ? t('Review this course') : last ? t('Resume') : t('Start course')}</button>
              {last && <button className="btn" onClick={() => setReport({course,mine:true})}><ListChecks size={16}/>{t('My SCORM activity')}</button>}
              <a className="btn" href={appPath('/courses/' + item.slug + '-' + lang + '.zip')}>SCORM {t('Course ZIP')} ↓</a>
              {course.can_manage && <button className="text-btn" onClick={() => setReport({course,mine:false})}>{t('Class activity')}</button>}
            </div>
            {course.assessments.filter(e => e.published && e.available_to_me)
              .map(exam => <FinalExam key={exam.id} exam={exam} />)}
            {!course.enrollment?.completed_at && state.data.exams.some(e =>
              e.published && e.courses.includes(course.id) && (e.requiredCourse === course.id || e.completionCourses?.includes(course.id))) &&
              <div className="final-exam">
                <strong><LockKeyhole size={16}/>{t('End-of-course exam')}</strong>
                <span>{t('Complete and close the course to unlock the exam.')}</span>
              </div>}
            {course.can_manage && <details className="instructor-resources">
              <summary>{t('Instructor resources')}</summary>
              <p>{t('Public sample for instructors. Replace these questions before a live assessment.')}</p>
              <a className="text-btn" download href={appPath('/courses/' + item.slug + '-' + lang + '.exam.json')}>
                {t('Sample exam with answers (JSON)')} ↓
              </a>
            </details>}
          </section>
        </article>;
      })}
    </div>
    <footer><span>{t('Use the demo bar to switch roles. Reset clears all demo activity.')}</span>
      {state.data.view === 'admin' && <a href={workspace('/settings')}>{t('Browse the Taiwan and US course libraries')}</a>}
    </footer>
    <Suspense fallback={<Spinner />}>
      {playing && <ScormPlayer course={playing} onSaved={() => {}} onClose={closeCourse} />}
      {report && <ScormReport {...report} onClose={() => setReport(undefined)} />}
    </Suspense>
  </main>;
}
