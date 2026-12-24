import Practice from "./Practice";
import ChoiceOptions from "./ChoiceOptions";
import { ExamWindowFields, AttemptRuleFields } from './ExamRuleFields';
import ExamSchedule from './ExamSchedule';
import { options } from "./options";
import { examStyle } from "./examStyle";
import QuizRules from "./QuizRules";
import { setAttemptRun } from "./attemptRun";
import { examDuration } from "./examDuration";
import { localDateTimeToIso, toLocalDateTime } from "./datetime";
import ActionMenu from "./ActionMenu";
import DuplicateTraining from "./DuplicateTraining";
import { DeleteTraining } from "./TrainingLifecycle";
import { AssessmentWindow, ExamLearnerActions } from "./AssessmentBlock";
import { canInvite } from './invitationExam';
import { examLearnerState, isRetake } from "./examLearnerState";
import { GradingGuideEditor } from "./GradingGuide";
import QuestionFigureEditor from "./QuestionFigureEditor";
import { paperSummary } from './questionPools';
import { questionPayload } from "./QuestionFigure";
import { GroupPicker } from "./Groups";
import { PeoplePicker } from "./PeopleDirectory";
import { BrowserPolicy } from "./SafeExamBrowser";
import ExamBudget from "./ExamBudget";
import { useExamPreflight } from "./useExamPreflight";
import { RetryCountdown, RetryMessage, useRetryStatus } from "./RetryAvailability";
import { countLabel, t, useLocale } from "./i18n";
import { useEffect, useRef, useState } from "react";
import {
  Plus,
  Search,
  Clock3,
  Target,
  FileQuestion,
  ArrowRight,
  Trash2,
} from "lucide-react";
import { api } from "./api";
import type { Exam, Course, Question, User, Attempt } from "./types";
import { Modal, Badge, ErrorBox, Empty } from "./ui";
import { BankPicker } from "./QuestionBank";
import {languages} from './programming';
import { questionTypes, questionTypeDefaults } from "./questionTypes";
import StructuredQuestionFields from "./StructuredQuestionFields";
import TextAnswerFields from "./TextAnswerFields";
import ExamPreview from "./ExamPreview";
import ExamMonitor from "./ExamMonitor";
import ExamExport from './ExamExport';
import RecordHistory, { RecordIdentity } from './RecordHistory';
import CurrentRecordEditor from './CurrentRecordEditor';

type ExamEditorProps = {
  id: number | null;
  initialCourseId?: number;
  courses: Course[];
  onSaved: (published?: boolean) => void;
  onClose: () => void;
};

export function ExamEditor(props: ExamEditorProps) {
  useLocale();
  return props.id !== null
    ? <CurrentRecordEditor<Exam> key={props.id} resource="exams" id={props.id} title={t('Edit exam')} onClose={props.onClose}>
        {exam => <ExamEditorForm {...props} exam={exam} />}
      </CurrentRecordEditor>
    : <ExamEditorForm {...props} exam={null} />;
}

function ExamEditorForm({
  exam,
  initialCourseId,
  courses,
  onSaved,
  onClose,
}: Omit<ExamEditorProps, "id"> & { exam: Exam | null }) {
  useLocale();
  const [linkOptions, setLinkOptions] = useState<Pick<Course, "id" | "title" | "published">[]>(courses.filter(c => c.can_manage));
  useEffect(() => { api<typeof linkOptions>("exams/link-options/").then(setLinkOptions).catch(e => setError(e.message)); }, []);
  const [style, setStyle] = useState(examStyle(exam?.style));
  const mandatory = exam?.course_links?.some(link => link.release === 'required');
  const [audience, setAudience] = useState<Exam["audience"]>(
    exam?.audience || (initialCourseId ? "course" : "all"),
  );
  const [departments, setDepartments] = useState(
    exam?.allowed_departments || [],
  );
  const [people, setPeople] = useState<number[]>(exam?.allowed_users || []);
  const [groups, setGroups] = useState<number[]>(exam?.allowed_groups || []);
  const [shuffleQuestions, setShuffleQuestions] = useState(
    exam?.shuffle_questions || false,
  );
  const [shuffleOptions, setShuffleOptions] = useState(
    exam?.shuffle_options || false,
  );
  const [practice, setPractice] = useState(exam?.practice_items || []);
  const [sample, setSample] = useState(
    exam?.questions_per_attempt?.toString() || "",
  );
  // A stable key keeps assignments intact while the organizer renames pools.
  const [pools, setPools] = useState(() => (exam?.question_pools || []).map(item => ({...item, key:item.name})));
  const [renew, setRenew] = useState(!!exam?.attempt_reset_minutes);
  const [renewUnit, setRenewUnit] = useState(!exam?.attempt_reset_minutes || exam.attempt_reset_minutes % 1440 === 0 ? 1440 : exam.attempt_reset_minutes % 60 === 0 ? 60 : 1);
  const [renewValue, setRenewValue] = useState(exam?.attempt_reset_minutes ? exam.attempt_reset_minutes / renewUnit : 1);
  const [audienceOptions, setAudienceOptions] = useState<{
    departments: string[];
    people: Pick<User, "id" | "display_name" | "username" | "department">[];
  }>({ departments: [], people: [] });
  useEffect(() => {
    api<typeof audienceOptions>("exams/audience-options/?page_size=1")
      .then(setAudienceOptions)
      .catch((e) => setError(e.message));
  }, []);
  const [uploads, setUploads] = useState(0);
  const [title, setTitle] = useState(exam?.title || ""),
    [description, setDescription] = useState(exam?.description || ""),
    [linkedCourses, setLinkedCourses] = useState<number[]>(exam?.courses || (initialCourseId ? [initialCourseId] : [])),
    [minutes, setMinutes] = useState(exam?.duration_minutes ?? 30),
    [limit, setLimit] = useState(exam?.max_attempts || 2),
    [retryInterval, setRetryInterval] = useState(
      exam?.retry_interval_minutes || 0,
    ),
    [pass, setPass] = useState(exam?.pass_score ?? 70),
    [published, setPublished] = useState(exam?.published || false),
    [allowSkip, setAllowSkip] = useState(exam?.allow_skip ?? true),
    [allowReview, setAllowReview] = useState(
      exam?.allow_response_review ?? true,
    ),
    [start, setStart] = useState(exam?.starts_at ? toLocalDateTime(exam.starts_at) : ""),
    [end, setEnd] = useState(exam?.ends_at ? toLocalDateTime(exam.ends_at) : ""),
    [questions, setQuestions] = useState<Question[]>(
      exam?.questions || [
        {
          description: "",
          type: "single",
          options: ["", ""],
          solution: [0],
          points: 10,
        },
      ],
    ),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  function patch(i: number, p: Partial<Question>) {
    setQuestions(current => current.map((q, j) => (i === j ? { ...q, ...p } : q)));
  }
  const poolByKey = new Map(pools.map(pool => [pool.key, pool]));
  const sizes = new Map<string, number>();
  for (const q of questions) if (q.pool) sizes.set(q.pool, (sizes.get(q.pool) || 0) + 1);
  const insufficient = pools.some(pool => pool.count > (sizes.get(pool.key) || 0));
  const duplicate = new Set(pools.map(pool => pool.name.trim().toLowerCase())).size !== pools.length;
  const [optionsOpen, setOptionsOpen] = useState(() => !!initialCourseId || !!exam && (
    exam.duration_minutes !== 30 || exam.max_attempts !== 2 || !!exam.retry_interval_minutes || !!exam.attempt_reset_minutes ||
    !!exam.starts_at || !!exam.ends_at || !exam.allow_skip || !exam.allow_response_review || exam.audience !== 'all' ||
    !!exam.practice_count || exam.shuffle_questions || exam.shuffle_options || !!exam.questions_per_attempt || !!exam.question_pools?.length || !!exam.description || !!exam.courses.length
  ));
  async function save(e: React.FormEvent) {
    e.preventDefault();
    // This editor can be a portal inside the course form.
    e.stopPropagation();
    if (uploads) return;
    setBusy(true);
    setError("");
    try {
      await api(
        exam ? `exams/${exam.id}/` : "exams/",
        exam ? "PATCH" : "POST",
        {
          title,
          style,
          description,
          courses: linkedCourses,
          duration_minutes: minutes,
          max_attempts: limit,
          retry_interval_minutes: retryInterval,
          attempt_reset_minutes: renew ? renewValue * renewUnit : 0,
          allow_skip: allowSkip,
          allow_response_review: allowReview,
          pass_score: pass,
          published,
          audience,
          allowed_departments: departments,
          allowed_users: people,
          allowed_groups: groups,
          shuffle_questions: shuffleQuestions,
          shuffle_options: shuffleOptions,
          practice_ids: practice.map(q => q.id),
          questions_per_attempt: sample ? Number(sample) : null,
          question_pools: pools.map(({name, count, points}) => ({name:name.trim(), count, points})),
          starts_at: localDateTimeToIso(start, exam?.starts_at),
          ends_at: localDateTimeToIso(end, exam?.ends_at),
          questions: questions.map((q, i) => ({
            ...questionPayload(q),
            pool: q.pool ? poolByKey.get(q.pool)?.name.trim() : '',
            id: undefined,
            position: i,
          })),
        },
      );
      onSaved(published);
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={
        exam ? t("Edit exam") : t("Create exam")
      }
      onClose={onClose}
      wide
      className={exam?.id ? 'record-editor' : ''}
    >
      <form className="modal-form" onSubmit={save}>
        {exam?.record_id && <p className="muted"><RecordIdentity record={exam} /></p>}
        <div className="form-grid">
          <label className="span-2">
            {t("Exam title") + " "}
            <input
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={200}
            />
          </label>
          <label>
            {t("Passing score") + " "}
            <input
              type="number"
              min={0}
              max={100}
              required
              value={pass}
              onChange={(e) => setPass(Number(e.target.value))}
            />
          </label>
        </div>
        <label>
          {t("Exam style")}
          <select aria-label={t("Exam style")} aria-describedby="exam-style-hint" value={style} onChange={e => setStyle(e.target.value as "internal" | "standard")}>
            <option value="internal">{t("Internal training exam")}</option>
            <option value="standard">{t("Standard exam")}</option>
          </select>
        </label>
        <p className="field-hint" id="exam-style-hint">{t(style === "standard"
          ? "Starting uses one attempt. Returning resumes it. The timer never pauses."
          : "Only a submission counts. Leaving starts over. 5 minutes without activity signs out.")}</p>
        <ExamWindowFields start={start} end={end} setStart={setStart} setEnd={setEnd} originalStart={exam?.starts_at} originalEnd={exam?.ends_at} noTimeLimit={minutes === 0}/>
        <p className="field-hint">{t('New starts, including invitation links, must wait until the opening date. Linked training may also require the participant’s session to end.')}</p>
        <details className="course-options" open={optionsOpen} onToggle={e => setOptionsOpen(e.currentTarget.open)}>
          <summary>{t("More options")}</summary>
          <div className="form-grid">
          <label className="span-2">
            {t("Instructions") + " "}
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </label>
          <div className="span-2">
            <span className="field-label">{t("Linked courses")}</span>
            <div className="heading-actions linked-course-chips">
              {linkedCourses.map(id => {
                const course = linkOptions.find(c => c.id === id) || exam?.course_links.find(c => c.id === id) || courses.find(c => c.id === id);
                return <span className="badge neutral" key={id}>{course?.title || t("Current linked course")}
                  {!mandatory && linkOptions.some(c => c.id === id) && <button type="button" className="icon-btn" aria-label={t("Remove {title}", {title: course?.title || String(id)})} onClick={() => setLinkedCourses(ids => ids.filter(value => value !== id))}>×</button>}
                </span>;
              })}
            </div>
            {linkedCourses.length > 0 && <p className="muted">{t(mandatory ? "Learners must complete the course, then pass this exam. The requirement locks after the first attempt." : audience === "invitation" ? "Invitation only: participants of linked courses can't take this exam." : audience === "course" ? "Approved participants of linked courses can take this exam." : audience === "all" ? "Everyone with an account can take this exam once it is published, not only course participants." : "Approved participants of linked courses can also take this exam.")}</p>}
            {!mandatory && <label>{t("Add course")}
              <select value="" onChange={e => { if (e.target.value) setLinkedCourses(ids => [...ids, Number(e.target.value)]); }}>
                <option value="">{t("Choose a course")}</option>
                {linkOptions.filter(c => !linkedCourses.includes(c.id)).map(c => <option key={c.id} value={c.id}>{c.title}</option>)}
              </select>
            </label>}
          </div>
          <label>
            {t("Minutes allowed") + " "}
            <input
              type="number"
              min={0}
              max={1440}
              required
              value={minutes}
              onChange={(e) => setMinutes(Number(e.target.value))}
            />
            <span className="field-hint">{t("0 means no time limit.")}</span>
          </label>
          <AttemptRuleFields limit={limit} setLimit={setLimit} retryInterval={retryInterval} setRetryInterval={setRetryInterval} renew={renew} setRenew={setRenew} renewUnit={renewUnit} setRenewUnit={setRenewUnit} renewValue={renewValue} setRenewValue={setRenewValue}/>
        </div>
        <div className="exam-randomization">
          <h3>{t("Navigation and review")}</h3>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={allowSkip}
              onChange={(event) => setAllowSkip(event.target.checked)}
            />
            {t("Allow skipping")}
          </label>
          {!allowSkip && <p className="field-hint">
            {t(
              "New attempts require each answer before the next question.",
            )}
          </p>}
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={allowReview}
              onChange={(event) => setAllowReview(event.target.checked)}
            />
            {t(options.review_all_questions ? "Show answers after submission" : "Allow response review")}
          </label>
          {allowReview && <p className="field-hint">{t(options.review_all_questions
            ? "Participants see their answers and whether each was correct. Correct answers are not shown."
            : "Shows each response and whether it is correct, without revealing the answer key.")}</p>}
          {!allowReview && <p className="field-hint">
            {t(
              "Hides responses from learners; scores and instructor access remain.",
            )}
          </p>}
        </div>
        <div className="form-section">
          <h3>{t("Exam audience")}</h3>
          <p>
            {t(mandatory ? "Only learners who complete this course can take the required exam." :
              "Applies to new attempts; invitations and active attempts keep access.")}
          </p>
        </div>
        <label>
          {t("Audience")}
          <select
            aria-label={t("Audience")}
            disabled={mandatory}
            value={audience}
            onChange={(e) => setAudience(e.target.value as Exam["audience"])}
          >
            {(
              [
                ["all", "Everyone with an account"],
                ["course", "Linked course participants only"],
                ["employees", "Employees"],
                ["contractors", "Contractors"],
                ["departments", "Selected departments"],
                ["people", "Selected people"],
                ["groups", "Groups"],
                ["invitation", "Invitation only"],
              ] as const
            ).map(([value, label]) => (
              <option key={value} value={value}>
                {t(label)}
              </option>
            ))}
          </select>
        </label>
        {audience === "course" && !mandatory && <>
          <p className="field-hint">{t("Approved participants of the linked courses can take it, plus anyone you assign or invite.")}</p>
          {!linkedCourses.length && <p className="field-hint">{t("Link a course, or only people you assign or invite can take it.")}</p>}
        </>}
        {audience === "departments" && (
          <fieldset className="audience-options">
            <legend>{t("Selected departments")}</legend>
            {[...new Set([...audienceOptions.departments, ...departments])].map(
              (name) => (
                <label className="checkbox" key={name}>
                  <input
                    type="checkbox"
                    checked={departments.includes(name)}
                    onChange={(e) =>
                      setDepartments(
                        e.target.checked
                          ? [...departments, name]
                          : departments.filter((d) => d !== name),
                      )
                    }
                  />
                  {name}
                </label>
              ),
            )}
            {!audienceOptions.departments.length && !departments.length && (
              <p>
                {t("Assign departments to people before using this audience.")}
              </p>
            )}
          </fieldset>
        )}
        {audience === "people" && <PeoplePicker selected={people} onChange={setPeople} />}
        {audience === 'groups' && <><GroupPicker selected={groups} onChange={setGroups} /><p className="muted">{t('Active group members and assigned people can take this exam.')}</p></>}

        <div className="form-section">
          <h3>{t("Practice")}</h3>
          <p className="notice">{t("Practice answers are revealed after each check. Select questions separate from the exam.")}</p>
          <BankPicker onPractice={items => setPractice(current => [
            ...current, ...items.filter(item => !current.some(q => q.id === item.id))
              .map(({id, description}) => ({id, description})),
          ])} />
          {practice.map(item => <div key={item.id} className="question-toolbar">
            <span className="preserve-lines">{item.description}</span>
            <button type="button" className="text-btn" onClick={() => setPractice(items => items.filter(q => q !== item))}>
              {t("Remove")}
            </button>
          </div>)}
        </div>
        <div className="exam-randomization">
          <h3>{t("Exam variation")}</h3>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={shuffleQuestions}
              onChange={(e) => setShuffleQuestions(e.target.checked)}
            />
            {t("Shuffle question order")}
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={shuffleOptions}
              onChange={(e) => setShuffleOptions(e.target.checked)}
            />
            {t("Shuffle answer options")}
          </label>
          <label>
            {t("Questions per attempt")}
            <input
              type="number"
              min={1}
              max={questions.length}
              disabled={!!pools.length}
              value={sample}
              onChange={(e) => setSample(e.target.value)}
            />
          </label>
          {pools.length ? <>
            <p>{t('Every attempt includes all fixed questions. Assign questions below. Removing a pool makes its questions fixed again and restores their original points.')}</p>
            {pools.map((pool, i) => <section key={pool.key} className="form-section">
              <div className="heading-actions">
                <strong>{t('Pool {number}', {number:i+1})}</strong>
                <span>{t('{count} assigned', {count:sizes.get(pool.key) || 0})}</span>
                <button type="button" className="text-btn" onClick={() => {
                  setPools(pools.filter(item => item.key !== pool.key));
                  setQuestions(current => current.map(q => q.pool === pool.key ? {...q, pool:''} : q));
                }}>{t('Remove pool')}</button>
              </div>
              <div className="form-grid">
                <label>{t('Pool name')}<input required maxLength={60} value={pool.name} onChange={e =>
                  setPools(pools.map(item => item === pool ? {...item, name:e.target.value} : item))}/></label>
                <label>{t('Draw count')}<input required type="number" min={1} max={200} value={pool.count} onChange={e =>
                  setPools(pools.map(item => item === pool ? {...item, count:Number(e.target.value)} : item))}/></label>
                <label>{t('Points per selected question')}<input required type="number" min={0.01} step={0.01} max={1000} value={pool.points} onChange={e =>
                  setPools(pools.map(item => item === pool ? {...item, points:Number(e.target.value)} : item))}/></label>
              </div>
            </section>)}
            {insufficient && <p className="notice">{t('A pool cannot draw more questions than it contains.')}</p>}
            {duplicate && <p className="notice">{t('Give each pool a different name, up to 60 characters.')}</p>}
            {!insufficient && <p role="status">{paperSummary(questions, pools)}</p>}
          </> : <p className="notice">
            {t(
              style === "standard" ? "Leave blank for all questions; resumed attempts keep their order." : "Leave blank for all questions; reopened submissions keep their order.",
            )}
          </p>}
          <button type="button" className="btn" disabled={!!sample || pools.length >= 200}
            onClick={() => setPools([...pools, {name:t('Pool {number}', {number:pools.length+1}), key:crypto.randomUUID(), count:1, points:10}])}>
            <Plus size={16}/>{t('Add question pool')}
          </button>
          {sample && <p className="field-hint">{t('Clear Questions per attempt before using named pools.')}</p>}
        </div>
        </details>
        <div className="form-section">
          <h3>
            {t("Exam questions") + " "}
            <Badge tone="neutral">
              {countLabel(questions.length, "{count} question", "{count} questions")}
            </Badge>
          </h3>
          <p>
            {t(
              "Only essays need manual grading.",
            )}
          </p>
        </div>
        <BankPicker
          disabled={uploads > 0}
          onAdd={(items) =>
            setQuestions((current) =>
              current.length === 1 && !current[0].description
                ? items
                : [...current, ...items],
            )
          }
        />
        {questions.map((q, i) => (
          <div className="question-editor" key={i}>
            <div className="question-toolbar">
              <strong>
                {t("Question") + " "}
                {i + 1}
              </strong>
              <select
                aria-label={t("Question {v0} type", { v0: i + 1 })}
                value={q.type}
                onChange={(e) => {
                  const type = e.target.value as Question["type"];
                  patch(i, questionTypeDefaults(type));
                }}
              >
                {questionTypes().map(([value, label]) => (
                  <option key={value} value={value} disabled={value === 'code' && !languages.length}>
                    {value === 'code' && !languages.length ? t('Programming requires a grading service') : label}
                  </option>
                ))}
              </select>
              <label className="inline-label">
                {t("Points") + " "}
                <input
                  type="number"
                  min={0.01}
                  step={0.01}
                  max={1000}
                  disabled={!!q.pool}
                  value={(q.pool && poolByKey.get(q.pool)?.points) || q.points}
                  onChange={(e) => patch(i, { points: Number(e.target.value) })}
                />
              </label>
              <button
                type="button"
                className="icon-btn"
                aria-label={t("Delete question {v0}", { v0: i + 1 })}
                disabled={uploads > 0}
                onClick={() =>
                  setQuestions(questions.filter((_, j) => i !== j))
                }
              >
                <Trash2 size={16} />
              </button>
            </div>
            {!!pools.length && <label>{t('Question {number} pool', {number:i+1})}
              <select value={q.pool || ''} onChange={e => patch(i, {pool:e.target.value})}>
                <option value="">{t('Fixed question')}</option>
                {pools.map(item => <option key={item.key} value={item.key}>{item.name}</option>)}
              </select>
            </label>}
            <textarea
              required
              aria-label={t("Question {v0} content", { v0: i + 1 })}
              value={q.description}
              onChange={(e) => patch(i, { description: e.target.value })}
              placeholder={t("Enter the question")}
              rows={2}
            />
            <QuestionFigureEditor question={q} onChange={values => patch(i, values)}
              onBusyChange={delta => setUploads(current => current + delta)} />
            {(q.type === "single" || q.type === "multiple") && (
              <ChoiceOptions question={q} questionIndex={i} onChange={values => patch(i, values)} />
            )}
            {q.type === "short" && (
              <TextAnswerFields
                question={q}
                onChange={(values) => patch(i, values)}
              />
            )}
            <StructuredQuestionFields
              question={q}
              onChange={(values) => patch(i, values)}
            />
            <GradingGuideEditor question={q} onChange={values => patch(i, values)} />
          </div>
        ))}
        <button
          type="button"
          className="btn dashed full"
          onClick={() =>
            setQuestions([
              ...questions,
              {
                description: "",
                type: "single",
                options: ["", ""],
                solution: [0],
                points: 10,
              },
            ])
          }
        >
          <Plus size={16} />
          {t("Add question") + " "}
        </button>
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={published}
            onChange={(e) => setPublished(e.target.checked)}
          />
          {t("Publish exam") + " "}
        </label>
        <ErrorBox message={error} />
        <div className="modal-footer">
          <button type="button" className="btn" onClick={onClose}>
            {t("Cancel") + " "}
          </button>
          <button className="btn primary" disabled={busy || uploads > 0 || duplicate || insufficient}>
            {busy ? t("Saving\u2026") : t("Save exam")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
export default function Exams({
  demo,
  exams,
  courses,
  user,
  onSaved,
  go,
}: {
  demo: boolean;
  exams: Exam[];
  courses: Course[];
  user: User;
  onSaved: () => void;
  go: (p: string) => void;
}) {
  useLocale();
  const [search, setSearch] = useState(""),
    [browserExam, setBrowserExam] = useState<Exam | null>(null),
    [exporting, setExporting] = useState<Exam | null | undefined>(),
    [history, setHistory] = useState<Exam | null>(null),
    [editing, setEditing] = useState<Exam | null | undefined>(),
    [previewing, setPreviewing] = useState<number | null>(null),
    [monitoring, setMonitoring] = useState<number | null>(null),
    [practicing, setPracticing] = useState<Exam | null>(null),
    [starting, setStarting] = useState<Exam | null>(null),
    [budget, setBudget] = useState<Exam | null>(null),
    [key, setKey] = useState(""),
    [limit, setLimit] = useState(3),
    [operation, setOperation] = useState("limit"),
    [opens, setOpens] = useState(""),
    [expires, setExpires] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const courseParam = new URLSearchParams(window.location.search).get("course") || "";
  const linkedCourseId = /^[1-9]\d*$/.test(courseParam) ? Number(courseParam) : null;
  if (linkedCourseId) exams = exams.filter(e => e.courses.includes(linkedCourseId));
  const manage = user.access.exams !== "none";
  const canExport = user.access.results !== 'none';
  const openedLink = useRef("");
  const [linkSearch, setLinkSearch] = useState(window.location.search);
  useEffect(() => {
    const onPop = () => { openedLink.current = ""; setEditing(undefined); setStarting(null); setPreviewing(null); setLinkSearch(window.location.search); };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const closeLink = () => {
    const url = new URL(window.location.href);
    if (["start", "preview", "edit", "create"].includes(url.searchParams.get("action") || "") || url.searchParams.has("exam")) {
      url.searchParams.delete("exam"); url.searchParams.delete("action");
      window.history.replaceState(window.history.state, "", url);
      openedLink.current = url.search; setLinkSearch(url.search);
    }
  };
  useEffect(() => {
    const destination = new URLSearchParams(window.location.search);
    const selected = exams.find(exam => exam.id === Number(destination.get("exam")));
    if (openedLink.current === linkSearch && linkSearch) return;
    if (selected && !destination.get("action")) {
      if (!selected.can_manage && selected.available_to_me) {
        openedLink.current = linkSearch;
        if (!selected.active_attempt_id && selected.last_result) go(`/attempt/${selected.last_result.id}`);
        else setStarting(selected);
      }
      return;
    }
    if (selected?.available_to_me && destination.get("action") === "start") {
      openedLink.current = linkSearch; setStarting(selected); return;
    }
    if (selected?.can_manage && destination.get("action") === "preview") {
      openedLink.current = linkSearch; setPreviewing(selected.id); return;
    }
    const params = new URLSearchParams(window.location.search);
    if (manage && params.get("action") === "create") {
      openedLink.current = linkSearch;
      setEditing(null);
      return;
    }
    const target = exams.find(exam => exam.id === Number(params.get("exam")));
    if (target?.can_manage && params.get("action") === "edit") {
      openedLink.current = linkSearch;
      setEditing(target);
    }
  }, [exams, manage, linkSearch]);
  const visibleExams = exams.filter(e => manage ? e.can_manage || (canExport && e.can_view_results) : e.published);
  const matchingExams = visibleExams.filter(exam => `${exam.title} ${exam.record_id || ''}`.toLowerCase().includes(search.toLowerCase()));
  const preflight = useExamPreflight(starting?.id);
  // The dialog shows the list's row at once and keeps the last answer through a refresh.
  // Only a fresh answer (preflight.exam) enables the start.
  const shownExam = preflight.shown ?? starting;
  const {waiting, now} = useRetryStatus(shownExam);
  async function start() {
    if (!starting) return;
    setBusy(true);
    setError("");
    try {
      const a = await api<Attempt>(`exams/${starting.id}/start/`, "POST", {});
      setAttemptRun(a.id, a.run || "");
      onSaved();
      go("/attempt/" + a.id);
    } catch (e) {
      setError((e as Error).message);
      preflight.refresh();
    } finally {
      setBusy(false);
    }
  }
  async function saveBudget(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const payload = operation === "limit" ? {key, limit} : operation === "grant"
        ? {key, operation, starts_at:localDateTimeToIso(opens), ends_at:localDateTimeToIso(expires)}
        : {key, operation};
      await api(`exams/${budget!.id}/budget/`, "POST", payload);
      setBudget(null);
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      {exporting !== undefined && <ExamExport exam={exporting} onClose={() => setExporting(undefined)} />}
      {browserExam && <BrowserPolicy exam={browserExam} demo={demo}
        close={() => setBrowserExam(null)} saved={onSaved} />}
      {history && <RecordHistory kind="exams" record={history} onClose={() => setHistory(null)} />}
      {monitoring !== null && (
        <ExamMonitor
          id={monitoring}
          userId={user.id}
          onClose={() => setMonitoring(null)}
        />
      )}
      {previewing !== null && (
        <ExamPreview
          id={previewing}
          onClose={() => { setPreviewing(null); closeLink(); }}
          go={go}
        />
      )}
      <div className="page-heading">
        <div>

          <h1>{t(linkedCourseId ? "Course assessment" : "Exams")}</h1>

        </div>
        <div className="heading-actions">
        {canExport && <button type="button" className="btn" onClick={() => setExporting(null)}>{t('Export all exams')}</button>}
        {manage && (
          <button className="btn primary" onClick={() => setEditing(null)}>
            <Plus size={17} />
            {t("New exam")}
          </button>
        )}
        </div>
      </div>
      {linkedCourseId && <button className="text-btn" onClick={() => go("/courses")}>{t("Back to courses")}</button>}
      {visibleExams.length > 8 && <div className="toolbar">
        <div className="search-field">
          <Search size={16}/><input value={search} onChange={e => setSearch(e.target.value)} aria-label={t('Search exams')} placeholder={t('Search exam titles or IDs…')}/>
        </div>
      </div>}
      {!starting && !budget && <ErrorBox message={error} />}
      {matchingExams.length ? (
        <div className={manage ? "exam-list exam-manage-list" : "exam-list"}>
          {matchingExams
            .map((exam) => (
              <RetryCountdown value={exam} key={exam.id}>{status => <article className="exam-card">
                <div className="exam-main">
                  <div className="exam-title"><h2>{exam.title}</h2>
                    {!exam.published && <Badge tone="neutral">{t('Draft')}</Badge>}
                    {exam.course_links?.some(link => link.release === 'required') && <Badge tone="blue">{t('Required exam')}</Badge>}
                    {!manage && exam.last_result?.status === 'pending_review' && <Badge tone="purple">{t('Awaiting grading')}</Badge>}
                  </div>
                  {exam.can_manage && exam.record_id && <p className="muted"><RecordIdentity record={exam} /></p>}
                  <div className="exam-details">{countLabel(exam.question_count, '{count} question', '{count} questions')}</div>
                  {manage ? <><ExamSchedule exam={exam}/>{exam.published && exam.ends_at && Date.parse(exam.ends_at) <= Date.now() && <p className="muted">{t('Assessment closed')}</p>}</> : exam.published && <AssessmentWindow exam={exam}/>}
                  {!manage && exam.available_to_me && <RetryMessage value={exam} status={status}/>}
                </div>
                <div className="exam-actions">
                  {!!exam.practice_count && exam.available_to_me &&
                    (!exam.starts_at || Date.parse(exam.starts_at) <= now) && (!exam.ends_at || now < Date.parse(exam.ends_at)) &&
                    <button className="btn" onClick={() => setPracticing(exam)}>{t("Practice")}</button>}
                  {!manage && exam.available_to_me && <ExamLearnerActions exam={exam} status={status} personal showWindow={false}/>}
                  {exam.can_manage && <button className="btn" aria-label={t("Edit ") + exam.title} onClick={() => setEditing(exam)}>{t('Edit')}</button>}
                  {(exam.can_manage || (canExport && exam.can_view_results)) && <>
                    <ActionMenu title={exam.title}>
                      {canExport && exam.can_view_results && <button type="button" onClick={() => setExporting(exam)}>{t('Export exam')}</button>}
                      {exam.can_manage && <>
                      <button type="button" onClick={() => setBrowserExam(exam)}>{t("Safe Exam Browser")}</button>
                      <DuplicateTraining<Exam> kind="exam" target={exam} onDuplicated={copy => { onSaved(); setEditing(copy); }} />
                      <button type="button" onClick={() => setHistory(exam)}>{t('Version history')}</button>
                      {!exam.published && <button type="button" disabled={busy || !exam.question_count} onClick={async () => {
                        setBusy(true); setError('');
                        try {await api(`exams/${exam.id}/`, 'PATCH', {published: true}); onSaved();}
                        catch (e) {setError((e as Error).message);} finally {setBusy(false);}
                      }}>{t('Publish exam')}</button>}
                      <button type="button" onClick={() => setPreviewing(exam.id)}>{t('Preview exam')}</button>
                      {exam.published && exam.can_view_results && <button type="button" onClick={() => setMonitoring(exam.id)}>{t('Live exam monitor')}</button>}
                      {exam.published && <button type="button" onClick={() => {setError(''); setKey(''); setOperation('limit');
                        setLimit(exam.max_attempts); setOpens(toLocalDateTime(new Date().toISOString()));
                        setExpires(exam.ends_at ? toLocalDateTime(exam.ends_at) : ''); setBudget(exam);}}>{t('Individual attempt limits')}</button>}
                      {exam.published && user.access.invitations && canInvite(exam) && <button type="button" onClick={() => go(`/invitations?exam=${exam.id}`)}>{t('Invite guest')}</button>}
                      <DeleteTraining kind="exam" target={exam} onDeleted={onSaved} />
                      </>}
                    </ActionMenu>
                  </>}
                </div>
              </article>}</RetryCountdown>
            ))}
        </div>
      ) : (
        <Empty title={t("No matching exams")} description="" />
      )}
      {editing !== undefined && (
        <ExamEditor
          id={editing?.id ?? null}
          initialCourseId={courses.find(c => c.can_manage && c.id === Number(new URLSearchParams(window.location.search).get("course")))?.id}
          courses={courses}
          onSaved={() => onSaved()}
          onClose={() => { setEditing(undefined); closeLink(); }}
        />
      )}{" "}
      {practicing && <Practice exam={practicing} close={() => setPracticing(null)} />}
      {starting && (
        <Modal title={t("Ready to start?")} onClose={() => { setStarting(null); closeLink(); }}>
          <div className="modal-form">
            <h3>{starting.title}</h3>
            {starting.description && <p className="preserve-lines">{starting.description}</p>}
            <div className="preflight">
              <div>
                <Clock3 />
                <strong>
                  {examDuration(starting.duration_minutes, t)}
                </strong>
                <span>{t("Time allowed")}</span>
              </div>
              <div>
                <Target />
                <strong>
                  {countLabel(starting.pass_score, "{count} point", "{count} points")}
                </strong>
                <span>{t("Passing score")}</span>
              </div>
              <div>
                <FileQuestion />
                <strong>
                  {countLabel(starting.question_count, "{count} question", "{count} questions")}
                </strong>
                <span>{t("Total questions")}</span>
              </div>
            </div>
            <div className="preflight-availability">{shownExam && <><ExamBudget exam={shownExam} /><AssessmentWindow exam={shownExam}/></>}
            <ErrorBox message={preflight.error} /></div>
            <button
              type="button"
              className="text-btn"
              onClick={() => {
                setError("");
                preflight.refresh();
              }}
              disabled={busy || preflight.loading}
            >
              {preflight.loading
                ? t("Checking availability…")
                : t("Refresh availability")}
            </button>
            <QuizRules style={shownExam?.style ?? starting.style} timed={(shownExam?.duration_minutes ?? 0) > 0 || !!shownExam?.ends_at} />
            <ErrorBox message={error} />
            <div className="modal-footer">
              <button className="btn" onClick={() => { setStarting(null); closeLink(); }}>
                {t("Take it later") + " "}
              </button>
              <button
                className="btn primary"
                disabled={
                  busy ||
                  preflight.loading ||
                  !preflight.exam ||
                  !preflight.exam.available_to_me ||
                  !['ready', 'retake', 'active'].includes(examLearnerState(preflight.exam, now).state) ||
                  waiting ||
                  (preflight.exam.attempts_remaining === 0 &&
                    !preflight.exam.active_attempt_id)
                }
                onClick={start}
              >
                {busy ? t("Preparing\u2026") : t(shownExam && examLearnerState(shownExam, now).state === 'active' ? "Resume" : shownExam && examLearnerState(shownExam, now).state === 'grading' ? "Awaiting grading" : shownExam && isRetake(shownExam, now) ? "Retake" : "Start exam")}
                <ArrowRight size={16} />
              </button>
            </div>
          </div>
        </Modal>
      )}
      {budget && (
        <Modal
          title={t("Participant attempt limit")}
          onClose={() => setBudget(null)}
        >
          <form className="modal-form" onSubmit={saveBudget}>
            <h3>{budget.title}</h3>
            <p className="muted">
              {t(
                "This is the total limit for this identity, including account access and all guest links.",
              ) + " "}
            </p>
            <label>
              {t("Email, username or employee ID") + " "}
              <input
                required
                value={key}
                onChange={(e) => setKey(e.target.value)}
              />
            </label>
            <label>
              {t("Change to make")}
              <select aria-label={t("Change to make")} value={operation} onChange={e => {setOperation(e.target.value); setError("");}}>
                <option value="limit">{t("Total attempt limit")}</option>
                <option value="grant">{t("Grant one extra attempt")}</option>
                <option value="revoke">{t("Revoke extra attempt")}</option>
              </select>
            </label>
            {operation === "grant" && <>
              <p className="muted">{t("After all attempts fail, allow one more start in this time window. Exam dates, waiting periods and guest link limits still apply.")}</p>
              <div className="form-grid">
                <label>{t("Extra attempt opens")}
                  <input type="datetime-local" required value={opens} onChange={e => setOpens(e.target.value)}/>
                </label>
                <label>{t("Last time to start")}
                  <input type="datetime-local" required min={opens} value={expires} onChange={e => setExpires(e.target.value)}/>
                </label>
              </div>
            </>}
            {operation === "revoke" && <p className="muted">{t("Revoking an unused grant does not cancel an attempt in progress.")}</p>}
            {operation === "limit" && <label>
              {t("Total attempt limit") + " "}
              <input
                type="number"
                min={1}
                max={100}
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
              />
            </label>}
            <ErrorBox message={error} />
            <div className="modal-footer">
              <button className="btn primary" disabled={busy}>
                {t("Save settings") + " "}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}
