import { ImportCourse } from './PortableCourse';
import { LessonReader } from './LessonReader';
import { MyTeachingAssignments } from './TeachingTeam';
import { browserTimeZone, localDateTimeToIso } from './datetime';
import ScormReport from './ScormReport';
import TrainingCalendar from './TrainingSchedule';
import {timingOptions, showTiming, lessonsMessage} from './materialSettings';
import TimeDisplay from "./TimeDisplay";
import { formatDateTime, zoneName, toLocalDateTime } from "./datetime";
import { arrival } from "./serverClock";
import AssessmentBlock from "./AssessmentBlock";
import { useAccess } from "./access";
import DocumentImport, { type DocumentPages } from "./DocumentImport";
import CourseCover, { DEFAULT_COVER, CourseArtwork } from "./CourseCover";
import CourseMaterials from './CourseMaterials';
import CourseAssessments from "./CourseAssessments";
import {SessionEnrollment,RegistrationShare} from './CourseSessions';
import { appPath } from "./paths";
import { countLabel, getLocale, t, useLocale } from "./i18n";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
  Plus,
  Search,
  Clock3,
  Users,
  ArrowRight,
  Upload,
  Pencil,
  Trash2,
  ArrowUp,
  ArrowDown,
  CheckCircle2,
  FileText,
  Download,
} from "lucide-react";
import type { Course, Block, User, Exam } from "./types";
import { api, ApiError } from "./api";
import { Modal, Badge, Empty, ErrorBox, Pagination } from "./ui";
import { EnrollmentAccess, EnrollmentManager, enrollmentLabel } from "./Enrollments";
import CourseManagement, { opensTrainingPage } from "./CourseManagement";
import ActionMenu from "./ActionMenu";
import { options } from "./options";
import DuplicateTraining from "./DuplicateTraining";
import { sortTrainings } from "./simpleTraining";
import CurrentRecordEditor from './CurrentRecordEditor';

type CourseEditorProps = {
  course: Course | null;
  onClose: () => void;
  onSaved: (saved?: Course) => void;
  onTrainingPage?: boolean;
  go?: (path: string, replace?: boolean) => void;
};

export function CourseEditor(props: CourseEditorProps) {
  useLocale();
  return props.course?.id
    ? <CurrentRecordEditor<Course> key={props.course.id} resource="courses" id={props.course.id} title={t('Course settings')} onClose={props.onClose}>
        {course => <CourseEditorForm {...props} course={course} />}
      </CurrentRecordEditor>
    : <CourseEditorForm {...props} />;
}

function CourseEditorForm({
  course: initialCourse,
  onClose,
  onSaved,
  onTrainingPage = false,
  go,
}: CourseEditorProps) {
  useLocale();
  const access = useAccess();
  const [course, setCourse] = useState(initialCourse);
  const [contentTiming,setContentTiming]=useState<Course["content_timing"]>(course?.content_timing??"always");
  const [contentType, setContentType] = useState<"interactive" | "text" | "document">(!access.scorm_upload || (course && !course.package) ? "text" : "interactive");
  const [document, setDocument] = useState<DocumentPages | null>(null);
  const [deliveryMode,setDeliveryMode]=useState<Course['delivery_mode']>(course?.delivery_mode||'self_paced');
  const [venue,setVenue]=useState<Course['venue']>(course?.venue||'online');
  const [release,setRelease]=useState(course?.release_at ? toLocalDateTime(course.release_at) : '');
  const [hidden, setHidden] = useState(course?.hidden ?? false);
  const [opens, setOpens] = useState(course?.enrollment_opens_at ? toLocalDateTime(course.enrollment_opens_at) : '');
  const [closes, setCloses] = useState(course?.enrollment_closes_at ? toLocalDateTime(course.enrollment_closes_at) : '');
  const [prior, setPrior] = useState(course?.prerequisite ?? null);
  const [requirePass, setRequirePass] = useState(course?.require_exam_pass ?? false);
  const [choices, setChoices] = useState<Pick<Course, 'id' | 'title'>[] | null>(null);
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [optionsError, setOptionsError] = useState('');
  useEffect(() => {
    if (!optionsOpen || choices) return;
    let alive = true;
    setOptionsError('');
    api<Pick<Course, 'id' | 'title'>[]>('courses/prerequisite-options/')
      .then(rows => { if (alive) setChoices(rows.filter(row => row.id !== course?.id)); })
      .catch(err => { if (alive) setOptionsError(err.message); });
    return () => { alive = false; };
  }, [course?.id, optionsOpen, choices]);
  const [title, setTitle] = useState(course?.title || ""),
    [cover, setCover] = useState(course?.cover || DEFAULT_COVER),
    [description, setDescription] = useState(course?.description || ""),
    [category, setCategory] = useState(
      course?.category || t("General training"),
    ),
    [duration, setDuration] = useState(course?.duration_minutes || 30),
    [published, setPublished] = useState(course?.published || false),
    [requiresApproval, setRequiresApproval] = useState(course?.requires_approval || false),
    [blocks, setBlocks] = useState<Block[]>(
      course?.blocks || [
        { type: "heading", text: "" },
        { type: "text", text: "" },
      ],
    ),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function save(e: React.SyntheticEvent, publishNow = published) {
    e.preventDefault();
    if (busy || (venue !== "onsite" && !course && contentType === "document" && !document)) return;
    setBusy(true);
    setError("");
    try {
      const saved = await api<Course>(
        course ? `courses/${course.id}/` : "courses/",
        course ? "PATCH" : "POST",
        {
          title,
          description,
          cover,
          category: category.trim() || t("General training"),
          duration_minutes: duration,
          published: venue !== "onsite" && !course && contentType !== "text" ? false : publishNow,
          requires_approval: requiresApproval,
          hidden,
          enrollment_opens_at: localDateTimeToIso(opens, course?.enrollment_opens_at),
          enrollment_closes_at: localDateTimeToIso(closes, course?.enrollment_closes_at),
          prerequisite: prior,
          require_exam_pass: !!prior && requirePass,
          content_timing: contentTiming,
          delivery_mode: deliveryMode,
          venue,
          release_at: localDateTimeToIso(release, course?.release_at),
          blocks: venue === "onsite" ? [] : !course && contentType === "document" ? document!.pages.flatMap(p => [{ type: "heading", text: `Page ${p.number}`, source_page: p.number }, { type: "text", text: p.text }]) : !course && contentType === "interactive" ? blocks.filter(block => block.text.trim()) : blocks,
        },
      );
      if (venue !== "onsite" && !course && contentType !== "text" && access.scorm_upload) {
        window.location.assign(appPath(`/studio/?course=${saved.id}#/app`));
        return;
      }
      onSaved(saved);
      onClose();
      // The Training area (list, new training, training page) already shows drafts.
      if (!saved.published && !window.location.pathname.includes("/authoring")) window.location.assign(appPath("/authoring"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function move(i: number, delta: number) {
    const next = [...blocks],
      j = i + delta;
    if (j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j], next[i]];
    setBlocks(next);
  }
  return (
    <Modal
      title={
        course ? t("Course settings") : t("Create course")
      }
      onClose={onClose}
      closeDisabled={busy}
      wide={!!course || contentType === "text"}
      className={initialCourse?.id ? 'record-editor' : ''}
    >
      <form onSubmit={e => void save(e)} className="modal-form" aria-busy={busy}>
        <fieldset className="course-editor-fields" disabled={busy}>
        <div className="form-grid"><label>{t('Course type')}<select value={venue==='onsite'?'onsite':deliveryMode} onChange={e=>{setVenue(e.target.value==='onsite'?'onsite':'online');setDeliveryMode(e.target.value==='self_paced'?'self_paced':'scheduled');}}><option value="self_paced">{t('Self-paced')}</option><option value="scheduled">{t('Scheduled online sessions')}</option><option value="onsite">{t('On-site sessions')}</option></select></label></div>
        {!course && venue !== "onsite" && <fieldset className="course-format" disabled={busy}>
          <legend>{t("Content type")}</legend>
          {access.scorm_upload && <label><input type="radio" name="content-type" value="interactive" checked={contentType === "interactive"} onChange={() => setContentType("interactive")} />{t("Interactive content")}</label>}
          <label><input type="radio" name="content-type" value="text" checked={contentType === "text"} onChange={() => setContentType("text")} />{t("Text lesson")}</label>
          <label><input type="radio" name="content-type" value="document" checked={contentType === "document"} onChange={() => setContentType("document")} />{t("PDF / PowerPoint")}</label>
        </fieldset>}
        {!course && venue !== "onsite" && contentType === "document" && <DocumentImport onBusy={setBusy} onLoaded={(doc, name) => { setDocument(doc); if (!title && name) setTitle(name); }} />}
        <div className="form-grid">
          <label className="span-2">
            {t("Course title") + " "}
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              required
              maxLength={200}
              placeholder={t("For example: Information security and privacy")}
            />
          </label>
          <label className="span-2">
            {t("Course description") + " "}
            <textarea
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
        </div>
        <CourseCover value={cover} title={title} onChange={setCover} />
        {venue !== 'onsite' && showTiming(!!course?.assessments?.length,contentTiming) && <label>{t('Lessons available')}<select aria-label={t('Lessons available')} value={contentTiming} onChange={e=>setContentTiming(e.target.value as Course['content_timing'])}>{timingOptions.map(([value,label])=><option key={value} value={value}>{t(label)}</option>)}</select></label>}
        {venue === "onsite" ? <p className="muted">{t("On-site courses are completed when the session ends.")}</p> : course?.package ? <div className="form-section">
          <h3>{t("Learning content")}</h3>
          {access.scorm_source && course.package.has_source && <a className="btn" href={appPath(`/studio/?course=${course.id}#/app`)}>{t("Edit content")}<ArrowRight size={16} /></a>}

        </div> : contentType === "text" ? <div className="course-text-editor">
          <h3>{t("Text lesson")}</h3>
        <div className="block-editor">
          {blocks.map((block, i) => (
            <div className="editor-block" key={i}>
              <div className="block-toolbar">
                <select
                  aria-label={t("Block {v0} type", { v0: i + 1 })}
                  value={block.type}
                  onChange={(e) =>
                    setBlocks(
                      blocks.map((b, n) =>
                        n === i
                          ? { ...b, type: e.target.value as Block["type"] }
                          : b,
                      ),
                    )
                  }
                >
                  <option value="heading">{t("Heading")}</option>
                  <option value="text">{t("Paragraph")}</option>
                  <option value="callout">{t("Callout")}</option>
                </select>
                <span />
                <button
                  type="button"
                  className="icon-btn"
                  aria-label={t("Move block up")}
                  onClick={() => move(i, -1)}
                  disabled={!i}
                >
                  <ArrowUp size={15} />
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label={t("Move block down")}
                  onClick={() => move(i, 1)}
                  disabled={i === blocks.length - 1}
                >
                  <ArrowDown size={15} />
                </button>
                <button
                  type="button"
                  className="icon-btn danger-text"
                  aria-label={t("Delete block")}
                  onClick={() => setBlocks(blocks.filter((_, n) => n !== i))}
                >
                  <Trash2 size={15} />
                </button>
              </div>
              <textarea
                aria-label={t("Block {v0} content", { v0: i + 1 })}
                value={block.text}
                rows={block.type === "heading" ? 1 : 3}
                onChange={(e) =>
                  setBlocks(
                    blocks.map((b, n) =>
                      n === i ? { ...b, text: e.target.value } : b,
                    ),
                  )
                }
                placeholder={t("Enter learning content\u2026")}
              />
            </div>
          ))}
        </div>
        <button
          className="btn dashed full"
          type="button"
          onClick={() => setBlocks([...blocks, { type: "text", text: "" }])}
        >
          <Plus size={16} />
          {t("Add content block") + " "}
        </button>
        </div> : <p className="muted">{t("Next: edit your draft in Studio.")}</p>}
        {course && <CourseAssessments key={course.id} course={course} onSaved={() => {
          onSaved();
          void api<Course>(`courses/${course.id}/`).then(setCourse).catch(e => setError(e.message));
        }} />}
        {((deliveryMode !== 'scheduled' && !course?.published) || (deliveryMode === 'scheduled' &&
          (!onTrainingPage || course?.delivery_mode !== 'scheduled' || course.venue !== venue))) &&
          <section className="form-section"><h3>{t('Delivery and release')}</h3>
            {deliveryMode !== 'scheduled' ? <p className="muted">{t('Publish before scheduling or assigning.')}</p>
              : course?.delivery_mode === 'scheduled' && course.venue === venue
                ? <a className="btn small" href={appPath(`/authoring/${course.id}`)} onClick={go ? event => { event.preventDefault(); go(`/authoring/${course.id}`); } : undefined}>{t('Open training page')}</a>
                : <p className="muted">{t('Save the course as Scheduled sessions first.')}</p>}
          </section>}
        {course?.delivery_mode==='scheduled'&&<CourseMaterials course={course} edit/>}
        {(course || venue === "onsite" || contentType === "text") && <label className="checkbox-label">
          <input
            type="checkbox"
            checked={published}
            onChange={(e) => setPublished(e.target.checked)}
          />
          {t("Visible to learners") + " "}
        </label>}
        <details className="course-options" onToggle={e => setOptionsOpen(e.currentTarget.open)}>
          <summary>{t("More options")}</summary>
          {course?.published && course.delivery_mode !== 'scheduled' && deliveryMode !== 'scheduled' && <RegistrationShare course={course} />}
          {course?.published && <label>{t('Release time')}<input type="datetime-local" value={release} onChange={e=>setRelease(e.target.value)}/><span className="field-hint">{t("Enter dates and times in your computer time zone: {zone}.", {zone:zoneName(getLocale())})}</span>{release && <TimeDisplay start={new Date(release).toISOString()}/>}<span className="field-hint">{t('Leave blank to release immediately.')}</span></label>}
          <div className="form-grid">
            <label>{t("Course category")}<input value={category} onChange={e => setCategory(e.target.value)} maxLength={50} /></label>
            <label>{t("Duration (minutes)")}<input type="number" min={1} max={10000} value={duration} onChange={e => setDuration(Number(e.target.value))} /></label>
          </div>
        <label className="checkbox-label">
          <input type="checkbox" checked={requiresApproval} onChange={e => setRequiresApproval(e.target.checked)} />
          {t("Require approval")}
        </label>
        {requiresApproval && <p className="muted">{t("Assignments still require approval; existing access stays.")}</p>}
        <label className="checkbox-label">
          <input type="checkbox" checked={hidden} onChange={e => setHidden(e.target.checked)} />
          {t('Hide from the course catalog')}
        </label>
        {hidden && <p className="field-hint">{t('Share a registration link or code with participants after publishing. Assigned learners can also find the course in My Training.')}</p>}
        <div className="form-grid">
          <label>{t('Registration starts')}<input type="datetime-local" value={opens} onChange={e => setOpens(e.target.value)} /></label>
          <label>{t('Registration ends')}<input type="datetime-local" value={closes} onChange={e => setCloses(e.target.value)} /></label>
        </div>
        <p className="field-hint">{t('Enter dates and times in your computer time zone: {zone}.', {zone:zoneName(getLocale())})}</p>
        {opens && closes && opens >= closes && <p role="alert">{t('Course registration must open before it closes.')}</p>}
        <label>{t('Prerequisite course')}
          <select value={prior ?? ''} onChange={e => { setPrior(Number(e.target.value) || null); setRequirePass(false); }}>
            <option value="">{t('No prerequisite')}</option>
            {prior && !choices?.some(row => row.id === prior) && <option value={prior}>{course?.prerequisite_title || '#' + prior}</option>}
            {choices?.map(row => <option key={row.id} value={row.id}>{row.title}</option>)}
          </select>
        </label>
        <ErrorBox message={optionsError}/>
        {prior && <label className="checkbox-label">
          <input type="checkbox" checked={requirePass} onChange={e => setRequirePass(e.target.checked)} />
          {t('Require a passing result on every published exam in the prerequisite course')}
        </label>}
        {prior && requirePass && <p className="field-hint">{t('Publish at least one exam in the prerequisite course to allow registration.')}</p>}
        {(opens || closes || prior) && <p className="field-hint">{t('Existing enrollments keep their access. For scheduled courses, both course and session registration must be open.')}</p>}
        </details>
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button className="btn" type="button" disabled={busy} onClick={onClose}>
            {t("Cancel") + " "}
          </button>
          <button className={"btn" + (course && !published ? "" : " primary")} disabled={busy || (venue !== "onsite" && !course && contentType === "document" && !document)}>
            {busy ? t("Saving\u2026") : venue !== "onsite" && !course && contentType !== "text" ? t("Create and edit") : t("Save course")}
          </button>
          {course && !published && <button type="button" className="btn primary" disabled={busy || (venue !== "onsite" && !course.package && !blocks.some(b => b.text.trim()))} onClick={e => void save(e, true)}>{t(release&&new Date(release).getTime()>Date.now()?"Schedule release":"Publish course")}</button>}
        </div>
        </fieldset>
      </form>
    </Modal>
  );
}
interface ActivityNavigation {
  action?: 'previous' | 'retry' | 'continue' | 'exitAll';
  attempt?: { number: number; limit: number };
  rollup?: {
    score_scaled: number | null;
    success_status: 'unknown' | 'passed' | 'failed';
    completion_status: 'unknown' | 'incomplete' | 'completed';
  };
  current: string;
  previous: string | null;
  next: string | null;
  items: { id: string; title: string; trail: string[]; available: boolean; completed: boolean }[];
}

interface ActivityMove {
  activity: string;
  navigation: 'continue' | 'previous' | 'choice' | 'jump';
  nonce: string;
}

interface ScormLaunch {
  url: string;
  nonce: string;
  origin: string;
  ticket?: string;
  untracked?: boolean;
  access_ends_at?: string | null;
  server_time?: string;
  navigation?: ActivityNavigation;
}

// A completion response describes progress, not permission to start an exam.
// Refresh only the course summary, keeping the open lesson and SCORM session intact.
function useUnlockedAssessments(id: number | null) {
  const [updated, setUpdated] = useState<Course>();
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    setUpdated(undefined);
    setError('');
    if (id === null) return;
    const controller = new AbortController();
    api<Course>(`courses/${id}/`, 'GET', undefined, 15000, undefined, controller.signal)
      .then(course => { if (!controller.signal.aborted) setUpdated(course); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [id, retry]);
  return {
    fresh: updated?.id === id ? updated : undefined,
    notice: id !== null && error && <div>
      <ErrorBox message={error}/>
      <button type="button" className="btn" onClick={() => setRetry(n => n + 1)}>{t('Try again')}</button>
    </div>,
  };
}

export function ScormPlayer({
  course,
  onClose,
  onSaved,
  move,
  onMove,
}: {
  course: Course;
  onClose: () => void;
  onSaved: () => void;
  move?: ActivityMove;
  onMove?: (target: ActivityMove) => void;
}) {
  useLocale();
  const [navigation, setNavigation] = useState<ActivityNavigation>();
  const [completed, setCompleted] = useState(false);
  const {fresh, notice} = useUnlockedAssessments(completed && !course.enrollment?.completed_at ? course.id : null);
  const assessmentCourse = fresh ?? course;
  const destination = useRef<ActivityMove | null>(null);
  const [launch, setLaunch] = useState<ScormLaunch | null>(null),
    [error, setError] = useState(""),
    [closing, setClosing] = useState(false),
    [timeLimit, setTimeLimit] = useState<'continue' | 'exit' | null>(null),
    [closeFailed, setCloseFailed] = useState(false),
    [savedProgress, setSavedProgress] = useState<number | null>(null),
    [status, setStatus] = useState("Preparing content\u2026");
  const frame = useRef<HTMLIFrameElement>(null),
    queue = useRef(Promise.resolve());
  const closeRequest = useRef<string | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );
  const assessmentDestination = useRef<string | null>(null);
  const savedToLeave = useRef(false);
  // A newer launch owns the bookmark. Discard queued writes as well as any
  // pending navigation, which depends on successfully saving this activity.
  const retired = useRef(false);
  function retire(reason: ApiError) {
    retired.current = true;
    savedToLeave.current = true;
    clearTimeout(closeTimer.current);
    destination.current = null;
    assessmentDestination.current = null;
    setLaunch(null);
    setError(reason.message);
  }
  const finishClose = useRef(onClose);
  finishClose.current = () => {
    savedToLeave.current = true;
    if (destination.current && onMove) onMove(destination.current);
    else if (assessmentDestination.current) window.location.assign(assessmentDestination.current);
    else onClose();
  };
  function cancelClose() {
    clearTimeout(closeTimer.current);
    closeRequest.current = null;
    setClosing(false);
    setCloseFailed(true);
  }
  function requestClose() {
    if (retired.current) {
      onClose();
      onSaved();
      return;
    }
    if (closeRequest.current) return;
    if (!launch) {
      finishClose.current();
      return;
    }
    closeRequest.current = crypto.randomUUID();
    setClosing(true);
    setCloseFailed(false);
    setError("");
    setStatus("Saving learning progress…");
    frame.current?.contentWindow?.postMessage(
      {
        type: "scorm.flush",
        nonce: launch.nonce,
        close_request: closeRequest.current,
      },
      launch.origin,
    );
    closeTimer.current = setTimeout(() => {
      cancelClose();
      setError(
        t(
          "The player did not confirm a save. Keep it open and retry, or close without saving.",
        ),
      );
    }, 15000);
  }
  function changeActivity(activity: string | null, direction: ActivityMove['navigation']) {
    if (!launch || !activity || closeRequest.current) return;
    destination.current = { activity, nonce: launch.nonce, navigation: direction };
    requestClose();
  }
  const scheduledClose = useRef(requestClose);
  scheduledClose.current = requestClose;
  useEffect(() => {
    if (!launch?.access_ends_at || !launch.server_time) return;
    const deadline = arrival(launch.server_time) + Date.parse(launch.access_ends_at) - Date.parse(launch.server_time);
    let timer:ReturnType<typeof setTimeout>;
    const check=()=>{const remaining=deadline-performance.now();if(remaining<=0)scheduledClose.current();else timer=setTimeout(check,Math.min(remaining,2147483647));};
    check();
    return () => clearTimeout(timer);
  }, [launch]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (savedToLeave.current) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      clearTimeout(closeTimer.current);
      window.removeEventListener("beforeunload", warn);
    };
  }, []);
  const pendingLaunch = useRef<{
    packageId: string;
    promise: Promise<ScormLaunch>;
  } | null>(null);
  useEffect(() => {
    let alive = true;
    const packageId = course.package!.id;
    // StrictMode replays effects. Reuse the launch so a second response cannot
    // overwrite the session nonce while the first player is already running.
    if (pendingLaunch.current?.packageId !== packageId) {
      pendingLaunch.current = {
        packageId,
        promise: api(`scorm/${packageId}/launch/`, "POST", move || {}, 20000),
      };
    }
    pendingLaunch.current.promise
      .then((v) => {
        if (alive) {
          setLaunch(v);
          setNavigation(v.navigation);
          setStatus("Your learning progress saves automatically");
        }
      })
      .catch((e) => {
        if (!alive) return;
        if (e instanceof ApiError && e.code === "scorm_superseded") retire(e);
        else setError(e.message);
      });
    return () => {
      alive = false;
    };
  }, [course.package?.id, move]);
  const submittedLaunch = useRef<typeof launch>(null);
  useEffect(() => {
    if (!launch?.ticket || submittedLaunch.current === launch || !frame.current) return;
    submittedLaunch.current = launch;
    const form = document.createElement("form");
    form.method = "POST";
    form.action = launch.url;
    form.target = frame.current.name;
    form.hidden = true;
    const ticket = document.createElement("input");
    ticket.name = "ticket"; ticket.type = "hidden"; ticket.value = launch.ticket;
    form.append(ticket); document.body.append(form);
    try { form.submit(); } finally { form.remove(); }
  }, [launch]);
  useEffect(() => {
    if (!launch) return;
    const receive = (e: MessageEvent) => {
      if (
        e.source !== frame.current?.contentWindow ||
        e.origin !== launch.origin ||
        !["scorm.commit", "scorm.flushed", "scorm.timeout"].includes(e.data?.type) ||
        e.data?.nonce !== launch.nonce
      )
        return;
      const message = e.data;
      if (message.type === "scorm.timeout") {
        if (message.notify) setTimeLimit(message.exited ? 'exit' : 'continue');
        else if (message.exited) scheduledClose.current();
        return;
      }
      if (message.type === "scorm.flushed") {
        if (
          message.close_request &&
          message.close_request === closeRequest.current
        ) {
          clearTimeout(closeTimer.current);
          finishClose.current();
        }
        return;
      }
      setStatus("Saving learning progress\u2026");
      queue.current = queue.current.then(async () => {
        if (retired.current) return;
        try {
          const discard = message.navigation_request === 'abandon' || message.navigation_request === 'abandonAll';
          const result = await api<{
            completed: boolean;
            progress: number;
            progress_known: boolean;
            navigation?: ActivityNavigation;
          }>(`scorm/${course.package!.id}/commit/`, "POST", {
            nonce: launch.nonce,
            sequence: message.sequence,
            terminated: message.terminated === true || Boolean(message.close_request),
            navigation_request: discard || message.navigation_request === 'exitAll'
              ? message.navigation_request : undefined,
            cmi: message.cmi,
          }, 15000);
          if (result.navigation) setNavigation(result.navigation);
          frame.current?.contentWindow?.postMessage(
            {
              type: "scorm.ack",
              nonce: launch.nonce,
              sequence: message.sequence,
              ok: true,
              navigation: result.navigation,
            },
            launch.origin,
          );
          setError("");
          if (discard) {
            clearTimeout(closeTimer.current);
            destination.current = null;
            finishClose.current();
            return;
          }
          setSavedProgress(result.progress_known ? result.progress : null);
          if (result.completed) setCompleted(true);
          setStatus(
            result.completed
              ? "Course completed and progress saved"
              : "Learning progress saved",
          );
          onSaved();
          // A SCO can request a transition while setting its final status. Use
          // the navigation returned by that commit, never a stale permissions list.
          const nav = result.navigation;
          // In bounded flow a terminal rule can supersede the SCO's request.
          // A background commit only previews the outcome and never moves the player.
          if (message.terminated && ['exit', 'exitAll', 'suspendAll'].includes(message.navigation_request)) {
            clearTimeout(closeTimer.current);
            destination.current = null;
            finishClose.current();
            return;
          }
          const ended = message.terminated && message.cmi?.['cmi.exit'] !== 'suspend';
          if (nav && !closeRequest.current) {
            let requested = message.navigation_request ?? (ended && nav.action ? 'continue' : undefined);
            const choice = typeof requested === 'string' && /^\{target=([^}]+)\}(choice|jump)$/.exec(requested);
            let target = requested === 'continue' ? nav.next : requested === 'previous' ? nav.previous :
              choice ? nav.items.find(item => item.id === choice[1] && item.available && item.id !== nav.current)?.id : null;
            if (ended && nav.attempt && !target) {
              requested = nav.next ? 'continue' : 'exitAll';
              target = nav.next;
            }
            if (target) destination.current = {
              nonce: launch.nonce, activity: target,
              navigation: requested === 'continue' || requested === 'previous' ? requested :
                choice && choice[2] === 'jump' ? 'jump' : 'choice',
            };
            if (target || ['exit', 'exitAll', 'suspendAll'].includes(requested)) finishClose.current();
          }
          if (
            message.close_request &&
            message.close_request === closeRequest.current
          ) {
            clearTimeout(closeTimer.current);
            if (nav?.attempt && destination.current) {
              const move = destination.current;
              const allowed = move.navigation === 'previous' ? nav.previous === move.activity :
                move.navigation === 'continue' ? nav.next === move.activity :
                nav.items.some(item => item.id === move.activity && item.available);
              if (!allowed) {
                destination.current = nav.next
                  ? { nonce: launch.nonce, activity: nav.next, navigation: 'continue' }
                  : null;
              }
            }
            finishClose.current();
          }
        } catch (err) {
          if (err instanceof ApiError && err.code === "scorm_superseded") {
            retire(err);
            return;
          }
          if (
            message.close_request &&
            message.close_request === closeRequest.current
          )
            cancelClose();
          setError((err as Error).message);
          setStatus("Save failed. Keep the player open and try again shortly.");
          frame.current?.contentWindow?.postMessage(
            {
              type: "scorm.ack",
              nonce: launch.nonce,
              sequence: message.sequence,
              ok: false,
            },
            launch.origin,
          );
        }
      });
    };
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [launch, course.package?.id, onSaved]);
  if (retired.current) return (
    <Modal title={course.title} onClose={requestClose} className="learning-player">
      <ErrorBox message={error} />
      <div className="modal-footer">
        <button className="btn primary" onClick={requestClose}>{t("Close")}</button>
      </div>
    </Modal>
  );
  return (
    <Modal title={course.title} onClose={requestClose} closeDisabled={closing} fullViewport className="learning-player">
      <ErrorBox message={error} />
      {navigation && timeLimit !== 'exit' && <nav aria-label={t("Lessons")}
        style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '8px 12px', flexWrap: 'wrap' }}>
        <button type="button" className="btn small" disabled={closing || !navigation.previous}
          onClick={() => changeActivity(navigation.previous, 'previous')}>{t("Previous")}</button>
        <select aria-label={t("Lesson")} value={navigation.current} disabled={closing}
          style={{flex: '1 1 100px', minWidth: 0, width: 'auto'}}
          onChange={event => changeActivity(event.target.value, 'choice')}>
          {navigation.items.map(item => <option key={item.id} value={item.id} disabled={!item.available}>
            {item.completed ? '✓ ' : ''}{[...item.trail, item.title].join(' / ')}
          </option>)}
        </select>
        <button type="button" className="btn small" disabled={closing || !navigation.next}
          onClick={() => changeActivity(navigation.next, 'continue')}>
          {navigation.action === 'retry' ? t("Retry") : navigation.action === 'previous' ? t("Review lesson") : t("Next")}
        </button>
        {navigation.attempt && <small>
          {t("Attempts")} {navigation.attempt.number}/{navigation.attempt.limit}
        </small>}
        {navigation.rollup && <small role="status">
          {[navigation.rollup.completion_status === 'completed' ? t("Completed") :
            navigation.rollup.completion_status === 'incomplete' ? t("Incomplete") : '',
            navigation.rollup.success_status === 'passed' ? t("Passed") :
            navigation.rollup.success_status === 'failed' ? t("Failed") : '',
            navigation.rollup.score_scaled === null ? '' : t("Score") + " " + Number(navigation.rollup.score_scaled.toFixed(4)),
          ].filter(Boolean).join(' · ')}
        </small>}
      </nav>}
      {timeLimit && <p role="alert">{t("Time is up")}</p>}
      {launch && (
        <iframe
          style={timeLimit === 'exit' ? {display: 'none'} : undefined}
          ref={frame}
          className="scorm-frame"
          name={`scorm-player-${course.package!.id}`}
          src={launch.ticket ? undefined : launch.url}
          title={t("SCORM course player")}
          allow="fullscreen"
          referrerPolicy="no-referrer"
        />
      )}
      {notice}
      {!!assessmentCourse.assessments?.length && <details className="player-assessments" open={fresh?.assessments?.some(exam => exam.release === 'required' && exam.available_to_me)}>
        <summary>{t("Course assessment")}</summary>
        <AssessmentBlock course={assessmentCourse} onNavigate={path => {assessmentDestination.current = path; requestClose();}}/>
      </details>}
      <div className="modal-footer">
        <div className="player-status" role="status" aria-live="polite">
          <CheckCircle2 size={15} />
          {launch?.untracked ? t("This lesson does not save answers or scores.") :
            <>{t(status)}{savedProgress !== null && status === "Learning progress saved" ? ` · ${savedProgress}%` : ""}</>}
        </div>
        {closeFailed && (
          <button className="btn" onClick={onClose}>
            {t("Close without saving")}
          </button>
        )}
        <button
          className="btn primary"
          disabled={closing}
          onClick={requestClose}
        >
          {launch?.untracked ? t("Close") : closing ? t("Saving…") : t("Save and close")}
        </button>
      </div>
    </Modal>
  );
}
export default function Courses({
  courses,
  exams = [],
  user,
  onSaved,
  studio = false,
  bare = false,
  loaded = true,
  registrationMessage,
  go = (path, replace = false) => replace ? window.location.replace(appPath(path)) : window.location.assign(appPath(path)),
}: {
  courses: Course[];
  exams?: Exam[];
  user: User;
  onSaved: () => void;
  studio?: boolean;
  bare?: boolean;
  loaded?: boolean;
  registrationMessage?: string;
  go?: (path: string, replace?: boolean) => void;
}) {
  useLocale();
  const [search, setSearch] = useState(""),
    [filter, setFilter] = useState("All courses"),
    [editing, setEditing] = useState<Course | null | undefined>(undefined),
    [viewing, setViewing] = useState<Course | null>(null),
    [enrolling, setEnrolling] = useState<Course | null>(null),
    [roster, setRoster] = useState<Course | null>(null),
    [uploading, setUploading] = useState<Course | null>(null),
    [report, setReport] = useState<Course | null>(null),
    [playing, setPlaying] = useState<Course | null>(null),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [activityMove, setActivityMove] = useState<ActivityMove>();
  const {fresh, notice} = useUnlockedAssessments(viewing?.progress === 100 && !viewing.enrollment?.completed_at ? viewing.id : null);
  const [opening, setOpening] = useState(false);
  const [categoryFilter,setCategoryFilter]=useState('');
  const manage = user.access.courses !== "none";
  function clearLink() {
    if (!openedLink.current) return;
    const url = new URL(window.location.href); url.searchParams.delete("course"); url.searchParams.delete("action");
    history.replaceState(history.state, "", url); openedLink.current = false;
  }
  function closeLearning() {
    const from = new URLSearchParams(window.location.search).get("from");
    clearLink();
    setViewing(null); setPlaying(null); setEnrolling(null); setActivityMove(undefined);
    if (from === "assignments") go("/assignments", true);
    else if (bare || from === "my-training") go("/my-training", true);
  }
  function openEnrollments(course: Course, replace = false) {
    if (opensTrainingPage(course)) go(`/authoring/${course.id}?tab=people${replace ? '&status=pending' : ''}`, replace);
    else setRoster(course);
  }
  const openedLink = useRef(false);
  useEffect(()=>{
    if(!viewing?.enrollment?.session || viewing.can_manage)return;
    const deadline=arrival(viewing.server_time)+Date.parse(viewing.enrollment.session.ends_at)-Date.parse(viewing.server_time);
    let timer:ReturnType<typeof setTimeout>;
    const check=()=>{const remaining=deadline-performance.now();if(remaining<=0){setViewing(null);onSaved();}else timer=setTimeout(check,Math.min(remaining,2147483647));};
    check();
    return()=>clearTimeout(timer);
  },[viewing]);
  useEffect(() => {
    if (openedLink.current || !loaded) return;
    const params = new URLSearchParams(window.location.search);
    const action = params.get("action");
    if (manage && action === "create") {
      openedLink.current = true;
      setEditing(null);
      return;
    }
    const id = Number(params.get("course"));
    const target = courses.find((course) => course.id === id);
    if (!manage && (!target || !target.published)) { go("/my-training", true); return; }
    if (target) {
      openedLink.current = true;
      if (action === "register" && target.published) setEnrolling(target);
      else if (action === "learn" && target.published) void open(target, false, true);
      else if (target.can_manage && action === "preview") void open(target, true);
      else if (target.can_manage && action === "edit") {
        if (opensTrainingPage(target)) go(`/authoring/${target.id}?settings=1`, true);
        else setEditing(target);
      }
      else if (target.can_manage && action === "enrollments") openEnrollments(target, true);
      else if (!action && target.published) void open(target);
    }
  }, [courses, manage, go, loaded]);
  // One list of everything the person manages: upcoming sessions first, then the latest.
  // Keep the full authorized lookup for direct links, calendars and assignment pickers.
  const available = useMemo(() => studio
    ? sortTrainings(courses.filter(course => course.can_manage))
    : courses.filter(course => course.published), [courses, studio]);
  const query = search.trim().toLocaleLowerCase();
  const filtered = useMemo(() => available.filter(c =>
    (studio || !categoryFilter || c.category === categoryFilter) &&
    (studio || filter !== "Scheduled training" || c.delivery_mode === "scheduled") &&
    (!query || [c.title, c.record_id, c.category, c.description].join(' ').toLocaleLowerCase().includes(query))),
    [available, categoryFilter, filter, query, studio]);
  const [pageSize, setPageSize] = useState(25);
  const [page, setPage] = useState(1);
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / pageSize)));
  const visible = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  async function upload(e: React.ChangeEvent<HTMLInputElement>) {
    if (!e.target.files?.[0] || !uploading) return;
    setBusy(true);
    setError("");
    const data = new FormData();
    data.append("file", e.target.files[0]);
    try {
      await api(`courses/${uploading.id}/upload/`, "POST", data);
      setUploading(null);
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function open(c: Course, preview = false, enterSession = false) {
    setError("");
    setOpening(true);
    try {
      const fresh = await api<Course>(`courses/${c.id}/`);
      if (fresh.venue === "onsite" || (fresh.delivery_mode === "scheduled" && !preview && !enterSession)) { setEnrolling(fresh); return; }
      if (!fresh.can_learn) {
        setEnrolling(fresh);
        return;
      }
      if (!preview) await api(`courses/${c.id}/enroll/`, "POST", {time_zone: browserTimeZone()});
      // Refetch content after admission; the catalog may predate an approval.
      const admitted = await api<Course>(`courses/${c.id}/content/`, "POST", {});
      if (!admitted.can_learn) setEnrolling(admitted);
      else if (admitted.package) setPlaying(admitted);
      else setViewing(admitted);
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally { setOpening(false); }
  }
  const sections = new Map(viewing?.modules?.map((item, i) => [item.end, {...item, number:i+1}]));
  async function complete(module?: string) {
    if (!viewing) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<Pick<Course, 'progress' | 'modules'>>(`courses/${viewing.id}/complete/`, "POST", {module});
      setViewing({ ...viewing, ...result });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function sessionSummary(course: Course) {
    const own = course.enrollment && ['approved', 'pending'].includes(course.enrollment.status) && course.enrollment.session;
    if (own && !own.cancelled) return t('Your session: {time}', {time: formatDateTime(own.starts_at, getLocale(), {weekday: true, venueZone: own.time_zone})});
    const upcoming = course.sessions.filter(s => ['open', 'upcoming'].includes(s.state) && !s.cancelled && s.remaining > 0 && Date.parse(s.starts_at) > Date.now()).sort((a,b) => Date.parse(a.starts_at)-Date.parse(b.starts_at));
    if (!upcoming.length) return t(course.sessions.some(s => !s.cancelled && Date.parse(s.starts_at) > Date.now()) ? 'No sessions are open for registration right now.' : 'No upcoming sessions');
    return `${t('Next session: {time}', {time: formatDateTime(upcoming[0].starts_at, getLocale(), {weekday: true, venueZone: upcoming[0].time_zone})})} · ${countLabel(course.sessions.length, '{count} session', '{count} sessions')} · ${t(course.sessions.some(s=>s.state==='open') ? 'Registration open' : 'View sessions')}`;
  }
  return (
    <>
      {!bare && (studio ? <div className="page-heading calendar-heading">
        <h1>{t("Training")}</h1>
        <div className="heading-actions">
          {user.access.courses === 'own' && <MyTeachingAssignments />}
          <TrainingCalendar courses={available} scope="manage" onSaved={onSaved} go={go}/>
          <ActionMenu title={t("Training")} label={t("More")}>
            <button type="button" onClick={() => setEditing(null)}><Plus size={16} />{t("Create course")}</button>
            {manage && options.duplicate && <ImportCourse onSaved={onSaved} />}
            {user.access.scorm_upload && <a href={appPath("/studio/#/app")}><Pencil size={16} />{t("Open Studio")}</a>}
          </ActionMenu>
          <a className="btn primary" href={appPath("/authoring/new")} onClick={event => { event.preventDefault(); go("/authoring/new"); }}><Plus size={17} />{t("New training")}</a>
        </div>
      </div> : <div className="page-heading calendar-heading">
        <div>
          <h1>{t("Courses")}</h1>

        </div>
        {manage && (
          <div className="heading-actions">
          <TrainingCalendar courses={available} scope="catalogue" onSaved={onSaved} go={go}/>
          <a className="btn" href={appPath("/authoring")}>{t("Open library")}</a>
          <button className="btn primary" onClick={() => setEditing(null)}>
            <Plus size={17} />
            {t("Create course") + " "}
          </button>
          </div>
        )}
      </div>)}
      {registrationMessage && <p className="notice" role="status">{courses.find(course => String(course.id) === new URLSearchParams(window.location.search).get('course'))?.title}: {registrationMessage}</p>}
      <ErrorBox message={error} />
      {!bare && <>
      {studio ? available.length > 8 && <div className="toolbar course-toolbar">
        <div className="search-field">
          <Search size={16} />
          <input value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} placeholder={t("Search")} aria-label={t("Search courses")} />
        </div>
      </div> : <div className="toolbar course-toolbar">
        <div className="tabs">
          {["All courses", "Scheduled training"].map(
            (tab) => (
              <button
                key={tab}
                className={filter === tab ? "active" : ""}
                aria-pressed={filter === tab}
                onClick={() => { setFilter(tab); setPage(1); }}
              >
                {t(tab)}
                {tab === "All courses" && <span>{available.length}</span>}
              </button>
            ),
          )}
        </div>
        <select aria-label={t('Filter course category')} value={categoryFilter} onChange={e=>{ setCategoryFilter(e.target.value); setPage(1); }}><option value="">{t('All categories')}</option>{[...new Set(available.map(c=>c.category))].sort().map(category=><option key={category}>{category}</option>)}</select>
        <div className="search-field">
          <Search size={16} />
          <input
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }}
            placeholder={t("Search course titles and categories\u2026")}
            aria-label={t("Search courses")}
          />
        </div>
      </div>}
      {filtered.length ? (
        studio ? <div className="training-list">
          {visible.map(course => <CourseManagement key={course.id} course={course}
            onOpen={() => opensTrainingPage(course) ? go(`/authoring/${course.id}`) : setEditing(course)}
            onDuplicated={copy => { onSaved(); if (opensTrainingPage(copy)) go(`/authoring/${copy.id}?settings=1`); else setEditing(copy); }}
            onSaved={onSaved} onSettings={() => opensTrainingPage(course) ? go(`/authoring/${course.id}?settings=1`) : setEditing(course)}
            onEnrollments={() => openEnrollments(course)}
            onUpload={() => { setError(""); setUploading(course); }} />)}
        </div> : <div className="course-grid">
          {visible.map(c => (
            <article className="course-card" key={c.id}>
              <CourseArtwork cover={c.cover} title={c.title} heading>
                {c.can_manage && <Badge tone={c.published ? "white" : "amber"}>
                  {c.published ? t(c.release_at&&Date.parse(c.release_at)>Date.now()?"Scheduled":"Published") : t("Draft")}
                </Badge>}
              </CourseArtwork>
              <div className="course-body">
                <div className="course-meta">
                  <span>{c.category}</span>
                  <span>
                    {c.venue === "onsite" ? <Badge tone="neutral">{t("On-site course")}</Badge> : c.package
                      ? t("Interactive content")
                      : t("Text lesson")}
                  </span>
                </div>
                {c.description && <p>{c.description}</p>}
                {c.delivery_mode === "scheduled" && <p className="session-summary">{sessionSummary(c)}</p>}
                <div className="course-details">
                  <span>
                    <Clock3 size={14} />
                    {countLabel(c.duration_minutes, "{count} minute", "{count} minutes")}
                  </span>
                  {c.can_manage && <span>
                    <Users size={14} />
                    {c.enrolled_count}
                    {" " + t("enrolled") + " "}
                  </span>}
                </div>
                {!c.can_learn && <Badge tone="amber">{c.delivery_mode==='scheduled'?t(c.enrollment?.status==='approved'?'Registered':'Scheduled sessions'):c.enrollment || c.requires_approval ? enrollmentLabel(c.enrollment?.status || "") : t(c.enrollment_block ? "Registration unavailable" : "Registration open")}</Badge>}
                {c.progress !== null && c.progress_known === false ? <p className="muted">{t("In progress")}</p> : c.progress !== null && (
                  <div className="course-progress">
                    <div className="progress">
                      <i style={{ width: c.progress + "%" }} />
                    </div>
                    <small>{c.progress}%</small>
                  </div>
                )}
                {c.package && c.can_learn && c.progress !== null && <button className="text-btn" type="button" onClick={() => setReport(c)}>{t("My SCORM activity")}</button>}
                <AssessmentBlock course={c} variant="compact" onManage={() => setEditing(c)}/>
                {c.can_manage && c.venue !== "onsite" && <button className="text-btn" onClick={()=>void open(c,true)}>{t("Preview content")}</button>}
                <div className="course-actions">
                  <button className="text-btn" disabled={opening} onClick={() => void open(c)}>
                    {c.delivery_mode === "scheduled" ? t("View sessions") : !c.can_learn ? c.enrollment ? t("View enrollment") : c.requires_approval && !c.enrollment_block ? t("Request enrollment") : t("View registration") : c.progress === 100
                      ? t("Learn again")
                      : c.progress !== null
                        ? t("Continue learning")
                        : t("Start learning")}
                    <ArrowRight size={16} />
                  </button>
                  {c.can_manage && (
                    <div>
                      <button className="icon-btn" title={t("Manage enrollments")} aria-label={t("Manage enrollments for {v0}", { v0: c.title })} onClick={() => openEnrollments(c)}><Users size={16} /></button>
                      {user.access.scorm_source && c.package?.has_source && (
                        <a
                          className="icon-btn"
                          href={appPath(`/api/courses/${c.id}/source/`)}
                          title={t("Content backup")}
                          aria-label={t("Content backup")}
                        >
                          <Download size={16} />
                        </a>
                      )}
                      {c.venue !== "onsite" && user.access.scorm_upload && <button
                        className="icon-btn"
                        title={t("Upload SCORM")}
                        aria-label={
                          t("Upload ") + c.title + t(" SCORM package")
                        }
                        onClick={() => {
                          setError("");
                          setUploading(c);
                        }}
                      >
                        <Upload size={16} />
                      </button>}
                      <button
                        className="icon-btn"
                        title={t("Edit course")}
                        aria-label={t("Edit ") + c.title}
                        onClick={() => setEditing(c)}
                      >
                        <Pencil size={16} />
                      </button>
                      {options.duplicate && c.can_duplicate && <ActionMenu title={c.title}>
                        <DuplicateTraining<Course> kind="course" target={c} onDuplicated={copy => { onSaved(); setEditing(copy); }} />
                      </ActionMenu>}
                    </div>
                  )}
                </div>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <div className="course-empty">
          <Empty title={t(available.length ? "No matching courses" : studio ? "No trainings yet" : "No courses yet")}
             />
          {available.length > 0 && <button className="btn" onClick={() => { setSearch(""); setFilter("All courses"); setCategoryFilter(""); setPage(1); }}>{t("Clear filters")}</button>}
        </div>
      )}
      {available.length > 10 && <Pagination page={currentPage} total={filtered.length} pageSize={pageSize}
        loading={false} onPage={setPage} onPageSize={size => { setPageSize(size); setPage(1); }}
        label={t('Course pages')} countText={countLabel(filtered.length, 'Page {page} of {pages} · {count} course', 'Page {page} of {pages} · {count} courses')} />}
      </>}
      {editing !== undefined && (
        <CourseEditor
          course={editing}
          go={go}
          onClose={() => { clearLink(); setEditing(undefined); }}
          onSaved={() => onSaved()}
        />
      )}{" "}
      {enrolling && (enrolling.delivery_mode==='scheduled'?<SessionEnrollment message={registrationMessage} course={enrolling} onClose={closeLearning} onSaved={onSaved} onReady={course => {setEnrolling(null);void open(course,false,true);}}/>:<EnrollmentAccess course={enrolling} onClose={closeLearning} onSaved={onSaved} onReady={course => { setEnrolling(null); void open(course); }} />)}
      {roster && <EnrollmentManager course={roster} onClose={() => { clearLink(); setRoster(null); }} onSaved={onSaved} />}
      {uploading && (
        <Modal
          title={t("Upload SCORM content")}
          onClose={() => setUploading(null)}
        >
          <div className="modal-form">
            <h3>{uploading.title}</h3>
            <p className="muted">
              {t(
                "Upload a SCORM 1.2 or 2004 ZIP up to 100 MB. Multiple lessons need an ordered organization. Earlier records are preserved.",
              ) + " "}
            </p>
            <label className="upload-zone">
              <Upload size={34} />
              <strong>
                {busy
                  ? t("Validating and uploading\u2026")
                  : t("Choose SCORM ZIP package")}
              </strong>
              <span>
                {t("Exported from Training Content Studio or another authoring tool")}
              </span>
              <input
                type="file"
                accept=".zip"
                disabled={busy}
                onChange={upload}
              />
            </label>
            <ErrorBox message={error} />
          </div>
        </Modal>
      )}
      {viewing && (
        <Modal title={viewing.title} onClose={closeLearning} closeDisabled={busy} fullViewport>
          <div className="lesson-content">
            <div className="lesson-kicker">
              <FileText size={16} />
              {viewing.category} · {countLabel(viewing.duration_minutes, "{count} minute", "{count} minutes")}
            </div>
            {viewing.has_lessons && <LessonReader course={fresh ? {...viewing, assessments:fresh.assessments} : viewing} onComplete={(progress,section)=>{
              setViewing(current=>current && current.id===viewing.id ? {...current,progress,modules:current.modules?.map(m=>
                m.id===section?{...m,completed:true}:m)} : current);
              onSaved();
            }}/>}
            {lessonsMessage(viewing.lessons_state) ? <p className="muted">{t(lessonsMessage(viewing.lessons_state))}</p> : viewing.blocks.length ? (
              viewing.blocks.map((b, i) => {
                const section = sections.get(i);
                return <Fragment key={i}>
                  {b.type === 'heading' ? <h2>{b.text}</h2>
                    : <p className={b.type === 'callout' ? 'lesson-callout' : ''}>{b.text}</p>}
                  {sections.size > 1 && section && (section.completed || viewing.progress === 100
                    ? <p className="muted">{t('Section {number} completed', {number:section.number})}</p>
                    : <button type="button" className="btn" disabled={busy} onClick={() => void complete(section.id)}>
                        {t('Complete section {number}', {number:section.number})}
                      </button>)}
                </Fragment>;
              })
            ) : (
              !viewing.has_lessons && <Empty
                title={t("Content is being prepared")}

              />
            )}
            {notice}
            <AssessmentBlock course={fresh ?? viewing}/>
            <ErrorBox message={error} />
            {viewing.blocks.length > 0 && (
              <button
                className="btn primary"
                disabled={busy || viewing.progress === 100}
                onClick={() => void complete()}
              >
                <CheckCircle2 size={16} />
                {viewing.progress === 100
                  ? t("Learning completed")
                  : t("Mark as completed")}
              </button>
            )}
          </div>
        </Modal>
      )}
      {report && <ScormReport course={report} mine onClose={() => setReport(null)} />}
      {playing && (
        <ScormPlayer
          key={activityMove?.nonce}
          move={activityMove}
          onMove={setActivityMove}
          course={playing}
          onClose={closeLearning}
          onSaved={onSaved}
        />
      )}
    </>
  );
}
