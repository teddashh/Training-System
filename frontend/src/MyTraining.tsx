import CourseCommunity from "./CourseCommunity";
import CourseGrades from "./CourseGrades";
import TrainingCalendar from './TrainingSchedule';
import { MapPin } from "lucide-react";
import TimeDisplay from "./TimeDisplay";
import AddToCalendar from "./AddToCalendar";
import { useEffect, useState } from "react";
import { api } from "./api";
import { t, useLocale } from "./i18n";
import type { Course } from "./types";
import { appPath } from './paths';
import { Badge, Empty, ErrorBox, Modal, Spinner } from "./ui";
import { CourseArtwork } from "./CourseCover";
import { SessionEnrollment } from "./CourseSessions";
import ScormReport from "./ScormReport";
import AssessmentBlock from "./AssessmentBlock";
import { courseNow, nextSessionDelay } from "./sessionBoundary";
import { courseProgressLabels, endedAbsent, trainingStatus } from "./courseProgress";
import { myTrainingTier, orderMyTraining } from "./myTrainingOrder";

type InboxSummary = {unread: number; latest: number | null; total: number};

export default function MyTraining({refreshKey, onSaved, go}: {refreshKey: number; onSaved: () => void; go: (path: string) => void}) {
  useLocale();
  const [courses, setCourses] = useState<Course[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState("");
  const [community, setCommunity] = useState<Course | 'inbox' | null>(
    () => new URLSearchParams(window.location.search).get('inbox') === '1' ? 'inbox' : null,
  );
  const [summary, setSummary] = useState<InboxSummary>();
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let active: AbortController | undefined;
    let delay = 20000;
    function pause() {
      clearTimeout(timer);
      active?.abort();
      active = undefined;
    }
    async function refresh() {
      clearTimeout(timer);
      if (document.hidden) { pause(); return; }
      if (active) return;
      const controller = new AbortController();
      active = controller;
      try {
        const next = await api<InboxSummary>("courses/inbox/?summary=1", "GET", undefined, 12000, undefined, controller.signal);
        if (controller.signal.aborted) return;
        setSummary(next);
        setOffline(false);
        delay = 20000;
      } catch {
        if (controller.signal.aborted) return;
        setSummary(undefined);
        setOffline(true);
        delay = Math.min(delay * 2, 120000);
      } finally {
        if (active === controller) {
          active = undefined;
          timer = setTimeout(refresh, delay);
        }
      }
    }
    void refresh();
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    window.addEventListener('online', refresh);
    return () => {
      pause();
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('online', refresh);
    };
  }, [community, refreshKey]);
  const [joining, setJoining] = useState(false);
  const [report, setReport] = useState<Course | null>(null);
  const [grades, setGrades] = useState<Course | null>(null);
  const [session, setSession] = useState<Course | null>(null);
  useEffect(() => {
    let alive = true, timer: ReturnType<typeof setTimeout>;
    const fetchCourses = () => {
      api<Course[]>("courses/mine/").then(rows => {if (alive) {
        const published = rows.filter(course => course.published); setCourses(published); setError("");
        const delay = nextSessionDelay(published);
        if (delay !== null) timer = setTimeout(fetchCourses, delay);
      }}).catch(e => {if (alive) setError(e.message);}).finally(() => {if (alive) setLoading(false);});
    };
    fetchCourses();
    return () => {alive = false; clearTimeout(timer);};
  }, [refreshKey]);
  const rows = orderMyTraining(courses, courseNow);
  return <>
    <div className="page-heading calendar-heading"><h1>{t("My Training")}</h1>
      {!loading && <TrainingCalendar courses={courses} scope="mine" onSaved={onSaved} go={go}/>}
      <button type="button" className="btn" onClick={() => setCommunity('inbox')}>{t("Inbox")}
        <span aria-live="polite">{offline ? ' · ' + t("Updates paused") :
          summary?.unread ? ' · ' + t("{count} unread", {count:summary.unread}) : ''}</span>
      </button>
      <button type="button" className="btn" onClick={() => setJoining(true)}>{t('Join by code')}</button>
    </div>
    {community && <CourseCommunity inboxRevision={summary ? [summary.total,summary.latest,summary.unread].join('/') : ''}
      course={community === 'inbox' ? undefined : community} onClose={() => {
      if (community === 'inbox') {
        const url = new URL(window.location.href);
        url.searchParams.delete('inbox');
        window.history.replaceState(window.history.state, "", url);
      }
      setCommunity(null);
    }}/>}
    {joining && <Modal title={t('Join by code')} onClose={() => setJoining(false)}>
      <form className="modal-form" onSubmit={event => {
        event.preventDefault();
        const code = String(new FormData(event.currentTarget).get('code')).trim();
        window.location.assign(appPath('/register') + '#' + encodeURIComponent(code));
      }}>
        <label>{t('Registration code')}<input name="code" required autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={64}/></label>
        <div className="modal-footer">
          <button type="button" className="btn" onClick={() => setJoining(false)}>{t('Cancel')}</button>
          <button className="btn primary">{t('Open registration')}</button>
        </div>
      </form>
    </Modal>}
    <ErrorBox message={error}/>
    {loading ? <Spinner/> : !courses.length ? <div className="panel"><Empty title={t("No training yet")} description=""/></div> :
      <div className="personal-section personal-training">
        <div className="course-grid">
          {rows.map(c => {
            const ownSession = c.sessions.find(s => s.id === c.enrollment?.session?.id) || c.enrollment?.session;
            const absent = endedAbsent(c, courseNow(c));
            const running = ownSession && !ownSession.cancelled && Date.parse(ownSession.starts_at) <= courseNow(c) && Date.parse(ownSession.ends_at) > courseNow(c);
            const progressLabels = courseProgressLabels(c);
            const qualification = trainingStatus(c);
            const status = ownSession?.cancelled ? "Session cancelled" : c.enrollment?.status === "pending" ? "Pending approval" : absent ? "Absent"
              : qualification === 'qualified' ? 'Training completed'
              : qualification === 'exam' ? 'Course completed · exam required'
              : qualification === 'study' && c.progress === 100 ? 'In progress'
              : myTrainingTier(c, courseNow(c)) === 2 ? "Completed" : running ? "In progress" : ownSession && Date.parse(ownSession.starts_at) > courseNow(c) ? "Registered" : progressLabels.status;
            return <article className="course-card" key={c.id}>
              <CourseArtwork cover={c.cover} title={c.title} heading/>
              <div className="course-body">
                <Badge tone={ownSession?.cancelled || qualification === 'exam' ? "amber" : status === "Completed" || status === 'Training completed' ? "teal" : "neutral"}>{t(status)}</Badge>
                {ownSession && <><p><strong>{ownSession.title}</strong></p><TimeDisplay start={ownSession.starts_at} end={ownSession.ends_at} venueZone={ownSession.time_zone}/>{ownSession.location && <p className="session-location"><MapPin size={16} aria-hidden="true"/><span>{t('Location')}: {ownSession.location}</span></p>}</>}
                {!c.published && <p className="muted">{t("Training is currently unavailable.")}</p>}
                <div className="course-actions">
                  {running && c.can_learn && <button type="button" className="btn primary" onClick={() => go(`/courses?course=${c.id}&action=learn&from=my-training`)}>{t("Start learning")}</button>}
                  {c.delivery_mode === "scheduled" ? <button type="button" className={`btn${(ownSession?.cancelled || absent) ? " primary" : ""}`} onClick={() => setSession(c)}>{t(ownSession?.cancelled || absent ? "Choose another session" : "View sessions")}</button> : <button className="btn" disabled={!c.published} onClick={() => go(`/courses?course=${c.id}&from=my-training`)}>{t(progressLabels.action)}</button>}
                  {c.published && !ownSession?.cancelled && c.enrollment?.status === 'approved' &&
                    <button type="button" className="btn" onClick={() => setCommunity(c)}>{t("Course community")}</button>}
                  {c.enrollment?.status === 'approved' && <button className="btn" type="button" onClick={() => setGrades(c)}>{t('My course progress')}</button>}
                  <AddToCalendar course={c}/>
                </div>
                {c.package && c.can_learn && <button className="text-btn" type="button" onClick={() => setReport(c)}>{t("My SCORM activity")}</button>}
                <AssessmentBlock course={c} variant="learner"/>
              </div>
            </article>;
          })}
        </div>
      </div>}
    {report && <ScormReport course={report} mine onClose={() => setReport(null)} />}
    {grades && <CourseGrades course={grades} personal onClose={() => setGrades(null)}/>}
    {session && <SessionEnrollment course={session} onClose={() => setSession(null)} onSaved={onSaved} onReady={c => go(`/courses?course=${c.id}&action=learn&from=my-training`)}/>}
  </>;
}
