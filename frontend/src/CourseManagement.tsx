import { ExportCourse } from './PortableCourse';
import { CourseLessons } from './CourseLessons';
import { TeachingTeamButton } from './TeachingTeam';
import CourseCommunity from "./CourseCommunity";
import ScormReport from './ScormReport';
import CourseGrades from "./CourseGrades";
import { useState } from "react";
import { Download, Eye, Pencil, Send, Settings, Upload, UserPlus, Users } from "lucide-react";
import { useAccess } from "./access";
import { api } from "./api";
import { appPath } from "./paths";
import { t, useLocale } from "./i18n";
import { Badge, ErrorBox } from "./ui";
import { coverUrl } from "./CourseCover";
import ActionMenu from "./ActionMenu";
import DuplicateTraining from "./DuplicateTraining";
import { CancelTraining, DeleteTraining } from "./TrainingLifecycle";
import TimeDisplay from "./TimeDisplay";
import { nextSession } from "./simpleTraining";
import type { Course } from "./types";
import RecordHistory, { RecordIdentity } from './RecordHistory';

/** Every scheduled training has its own page, including drafts without sessions. */
export const opensTrainingPage = (course: Course) => course.delivery_mode === "scheduled";

export default function CourseManagement({ course, onOpen, onSettings, onEnrollments, onUpload, onSaved, onDuplicated }: {
  course: Course;
  onOpen: () => void;
  onSaved: () => void;
  onSettings: () => void;
  onEnrollments: () => void;
  onUpload: () => void;
  onDuplicated: (copy: Course) => void;
}) {
  useLocale();
  const access = useAccess();
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [report, setReport] = useState(false);
  const [grades, setGrades] = useState(false);
  const [community, setCommunity] = useState(false);
  const [history, setHistory] = useState(false);
  const hasContent = !!course.package || course.blocks.some(block => block.text.trim());
  const editable = course.venue !== "onsite" && access.scorm_source && (!course.package || course.package.has_source);
  const native = course.venue !== "onsite" && !course.package && hasContent;
  const scheduled = course.published && !!course.release_at && Date.parse(course.release_at) > Date.now();
  const state = !course.published ? "Draft" : scheduled ? "Scheduled" : "";
  const next = nextSession(course);
  const publishable = course.venue === "onsite" || hasContent;
  async function publish() {
    setBusy(true); setError("");
    try { await api(`courses/${course.id}/`, "PATCH", { published: true }); onSaved(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  const href = appPath(opensTrainingPage(course) ? `/authoring/${course.id}` : `/authoring?course=${course.id}&action=edit`);
  return <><article className="training-row">
    <img className="training-thumb" src={coverUrl(course.cover)} alt="" loading="lazy" />
    <div className="training-row-info">
      <h2><a href={href} onClick={event => { event.preventDefault(); onOpen(); }}>{course.title}</a></h2>
      {course.record_id && <p><RecordIdentity record={course} /></p>}
      <p>{state && <Badge tone={course.published ? "neutral" : "amber"}>{t(state)}</Badge>}{next && <TimeDisplay start={next.starts_at} end={next.ends_at} venueZone={next.time_zone}/>}<span>{t("{count} registered", { count: course.enrolled_count })}</span></p>
      <ErrorBox message={error} />
    </div>
    <ActionMenu title={course.title}>
      <CourseLessons course={course} />
      {course.can_manage && <TeachingTeamButton course={course} />}
      {course.can_manage && course.published && !scheduled &&
        <button type="button" onClick={() => setCommunity(true)}>{t("Course community")}</button>}
      {course.can_manage && course.package && access.results !== 'none' && <button type="button" onClick={() => setReport(true)}>{t('SCORM activity')}</button>}
      {course.can_manage && access.results !== 'none' && <button type="button" onClick={() => setGrades(true)}>{t('Progress and grades')}</button>}
      {course.can_manage && <button type="button" onClick={() => setHistory(true)}>{t('Version history')}</button>}
      {!native && editable && <a href={appPath(`/studio/?course=${course.id}#/app`)} aria-label={t("Edit {title} content", { title: course.title })}><Pencil size={16} />{t(hasContent ? "Edit content" : "Add content")}</a>}
      {course.venue !== "onsite" && <a href={appPath(`/courses?course=${course.id}&action=preview`)}><Eye size={16} />{t("Preview content")}</a>}
      {!course.published && <button type="button" disabled={busy || !publishable} title={!publishable ? t("Add content before publishing") : undefined} onClick={() => void publish()}><Send size={16} />{t(course.release_at && Date.parse(course.release_at) > Date.now() ? "Schedule release" : "Publish course")}</button>}
      <button type="button" onClick={onSettings}><Settings size={16} />{t("Course settings")}</button>
      {!opensTrainingPage(course) && course.published && access.assign && <a href={appPath(`/assignments?action=assign&course=${course.id}&report=1`)}><UserPlus size={16} />{t("Assign training")}</a>}
      <button type="button" disabled={!opensTrainingPage(course) && !course.published} onClick={onEnrollments}><Users size={16} />{t("People")}</button>
      {native && access.scorm_upload && <a href={appPath(`/studio/?course=${course.id}#/app`)}><Pencil size={16} />{t("Open in Studio")}</a>}
      {course.venue !== "onsite" && access.scorm_upload && <button type="button" onClick={onUpload}><Upload size={16} />{t(hasContent ? "Replace content" : "Upload SCORM")}</button>}
      {access.scorm_source && course.package?.has_source && <a href={appPath(`/api/courses/${course.id}/source/`)}><Download size={16} />{t("Content backup")}</a>}
      {course.can_duplicate && course.venue === "online" && !course.package && <ExportCourse course={course} />}
      {course.can_duplicate && <DuplicateTraining<Course> kind="course" target={course} onDuplicated={onDuplicated} />}
      <CancelTraining course={course} onSaved={onSaved} />
      <DeleteTraining kind="course" target={course} onDeleted={onSaved} />
    </ActionMenu>
  </article>{community && <CourseCommunity course={course} onClose={() => setCommunity(false)} />}{report && <ScormReport course={course} onClose={() => setReport(false)} />}{grades && <CourseGrades course={course} onClose={() => setGrades(false)}/>}{history && <RecordHistory kind="courses" record={course} onClose={() => setHistory(false)} />}</>;
}
