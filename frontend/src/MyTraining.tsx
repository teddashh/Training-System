import { MapPin } from "lucide-react";
import TimeDisplay from "./TimeDisplay";
import AddToCalendar from "./AddToCalendar";
import { useEffect, useState } from "react";
import { api } from "./api";
import { t, useLocale } from "./i18n";
import type { Course } from "./types";
import { Badge, Empty, ErrorBox, Spinner } from "./ui";
import { CourseArtwork } from "./CourseCover";
import { SessionEnrollment } from "./CourseSessions";
import AssessmentBlock from "./AssessmentBlock";
import { courseNow, nextSessionDelay } from "./sessionBoundary";
import { courseProgressLabels, endedAbsent } from "./courseProgress";
import { myTrainingTier, orderMyTraining } from "./myTrainingOrder";

export default function MyTraining({refreshKey, onSaved, go}: {refreshKey: number; onSaved: () => void; go: (path: string) => void}) {
  const locale = useLocale();
  const [courses, setCourses] = useState<Course[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState("");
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
    <div className="page-heading"><h1>{t("My Training")}</h1></div>
    <ErrorBox message={error}/>
    {loading ? <Spinner/> : !courses.length ? <div className="panel"><Empty title={t("No training yet")} description=""/></div> :
      <div className="personal-section personal-training">
        <div className="course-grid">
          {rows.map(c => {
            const ownSession = c.sessions.find(s => s.id === c.enrollment?.session?.id) || c.enrollment?.session;
            const absent = endedAbsent(c, courseNow(c));
            const running = ownSession && !ownSession.cancelled && Date.parse(ownSession.starts_at) <= courseNow(c) && Date.parse(ownSession.ends_at) > courseNow(c);
            const progressLabels = courseProgressLabels(c);
            const status = ownSession?.cancelled ? "Session cancelled" : c.enrollment?.status === "pending" ? "Pending approval" : absent ? "Absent" : myTrainingTier(c, courseNow(c)) === 2 ? "Completed" : running ? "In progress" : ownSession && Date.parse(ownSession.starts_at) > courseNow(c) ? "Registered" : progressLabels.status;
            return <article className="course-card" key={c.id}>
              <CourseArtwork cover={c.cover} title={c.title} heading/>
              <div className="course-body">
                <Badge tone={ownSession?.cancelled ? "amber" : status === "Completed" ? "teal" : "neutral"}>{t(status)}</Badge>
                {ownSession && <><p><strong>{ownSession.title}</strong></p><TimeDisplay start={ownSession.starts_at} end={ownSession.ends_at} venueZone={ownSession.time_zone}/>{ownSession.location && <p className="session-location"><MapPin size={16} aria-hidden="true"/><span>{t('Location')}: {ownSession.location}</span></p>}</>}
                {!c.published && <p className="muted">{t("Training is currently unavailable.")}</p>}
                <div className="course-actions">
                  {running && c.can_learn && <button type="button" className="btn primary" onClick={() => go(`/courses?course=${c.id}&action=learn&from=my-training`)}>{t("Start learning")}</button>}
                  {c.delivery_mode === "scheduled" ? <button type="button" className={`btn${(ownSession?.cancelled || absent) ? " primary" : ""}`} onClick={() => setSession(c)}>{t(ownSession?.cancelled || absent ? "Choose another session" : "View sessions")}</button> : <button className="btn" disabled={!c.published} onClick={() => go(`/courses?course=${c.id}&from=my-training`)}>{t(progressLabels.action)}</button>}
                  <AddToCalendar course={c}/>
                </div>
                <AssessmentBlock course={c} variant="learner"/>
              </div>
            </article>;
          })}
        </div>
      </div>}
    {session && <SessionEnrollment course={session} onClose={() => setSession(null)} onSaved={onSaved} onReady={c => go(`/courses?course=${c.id}&action=learn&from=my-training`)}/>}
  </>;
}
