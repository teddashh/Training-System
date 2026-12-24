import type {Program, PublicProgram, CodeRun} from './programming';

export type Access = {
  courses: 'none' | 'own' | 'all'; exams: 'none' | 'own' | 'all'; results: 'none' | 'own' | 'all';
  assign: boolean; invitations: boolean; system_admin: boolean; people: boolean;
  scorm_upload: boolean; scorm_source: boolean;
};
export type User = {
  time_zone?: string;
  can_edit_name?: boolean;
  can_change_email?: boolean;
  learner_view?: boolean;
  can_switch_view?: boolean;
  id: number;
  username: string;
  display_name: string;
  email: string;
  role: "admin" | "training_admin" | "course_creator" | "exam_admin" | "training_scheduler" | "instructor" | "learner";
  access: Access;
  employment: string;
  department: string;
  employee_id: string | null;
  is_active?: boolean;
  is_staff?: boolean;
  entra_subject?: string | null;
  job_title?: string;
  directory_linked?: boolean;
  has_signed_in?: boolean;
  directory_disabled?: boolean;
};
export type Block = { type: "heading" | "text" | "callout"; text: string };
export type CourseSession = {
  id: number; title: string; revision: number; location: string; time_zone?: string; meeting_url?: string;
  registration_opens_at: string | null; registration_closes_at: string;
  starts_at: string; ends_at: string; capacity: number;
  reserved: number; remaining: number; cancelled: boolean;
  state: 'open' | 'upcoming' | 'closed' | 'full' | 'in_progress' | 'ended' | 'cancelled';
};
export type Enrollment = {
  attendance?: "" | "present" | "absent";
  effective_attendance: "" | "present" | "absent";
  attended_at: string | null;
  attendance_marked_at: string | null;
  id: number;
  status: "pending" | "approved" | "rejected" | "removed" | "cancelled";
  session: Pick<CourseSession, 'id' | 'title' | 'starts_at' | 'ends_at' | 'cancelled' | 'location' | 'time_zone'> | null;
  revision: number;
  request_note: string;
  requested_at: string | null;
  review_note: string;
  reviewed_at: string | null;
  progress: number;
  progress_known?: boolean;
  completed_at: string | null;
};
export type Assessment = Pick<Exam, "style" | "audience" | "id" | "title" | "published" | "can_manage" | "available_to_me" | "starts_at" | "ends_at" | "active_attempt_id" | "last_result" | "has_passed" | "attempts_remaining" | "next_attempt_at"> & {
  release: 'immediate' | 'after_session' | 'after_completion' | 'required' | null; gated: boolean; gateable: boolean; allow_before_session_end: boolean;
  next_round_at?: string | null; round_awaiting_grading?: boolean; attempts_used?: number;
  retry_interval_minutes?: number; server_time?: string;
  question_count: number; other_courses: number; window_state: "open" | "upcoming" | "closed";
};
export type MaterialTiming = 'always' | 'before' | 'after' | 'outside';
export type MaterialState = 'open' | 'later' | 'during' | 'closed';
export type LinkMaterials = 'set' | MaterialTiming;
export type Material = {id: number; title: string; position: number; filename: string; size: number; url: string; download_url: string; view_url?: string; stream_url?: string; view_status_url?: string; kind?: 'file' | 'link'; access?: 'download' | 'view'; timing?: MaterialTiming; available?: boolean; state?: MaterialState; training?: string};
export type TrainingLink = {id: string; materials?: LinkMaterials; max_attempts: number; expires_at: string; revoked: boolean; created_at: string; state: 'active' | 'expired' | 'revoked'; participants: number; url: string | null};
export type GuestTraining = {kind: 'training'; title: string; description: string; recipient: string; expires_at: string; server_time: string; lessons: {state: MaterialState | 'none'; blocks: Block[]; interactive: boolean}; materials: Material[]; quizzes: Guest[]};
export type GradingPolicy = {
  name: string;
  visible: boolean;
  course_weight: number;
  exams: {id:number; weight:number}[];
  ranges: {label:string; minimum:number}[];
};
export type CourseSection = {title:string; completed:boolean; completed_at:string|null};
export type Course = {
  has_lessons?: boolean;
  modules?: (CourseSection & {id:string; end:number})[];
  can_duplicate?: boolean;
  record_id?: string;
  current_version?: number | null;
  content_timing?: MaterialTiming;
  lessons_state?: MaterialState;
  assessments: Assessment[];
  venue: "online" | "onsite";
  server_time: string;
  delivery_mode: 'self_paced' | 'scheduled';
  release_at: string | null;
  sessions: CourseSession[];
  requires_approval: boolean;
  hidden?: boolean;
  enrollment_opens_at?: string | null;
  enrollment_closes_at?: string | null;
  prerequisite?: number | null;
  prerequisite_title?: string;
  require_exam_pass?: boolean;
  enrollment_block?: 'early' | 'closed' | 'prerequisite' | 'passes' | null;
  can_learn: boolean;
  enrollment: Enrollment | null;
  can_manage: boolean;
  id: number;
  title: string;
  description: string;
  category: string;
  cover: string;
  duration_minutes: number;
  published: boolean;
  blocks: Block[];
  package: {
    id: string;
    version: string;
    title: string;
    has_source?: boolean;
  } | null;
  progress: number | null;
  progress_known?: boolean;
  enrolled_count: number;
  reminders?: boolean;
  created_at?: string;
};
export type Figure = { key: string; width: number; height: number; alt?: string; caption?: string };
export type QuestionPool = {name:string; count:number; points:number};
export type Attachment = {key: string; name: string; hidden: boolean; size: number};
export type Question = {
  attachments?: Attachment[];
  allow_file_upload?: boolean;
  pool?: string;
  partial_grading?: boolean;
  grading_guide?: string;
  explanation?: string;
  figure?: Figure | null;
  figure_alt?: string;
  figure_caption?: string;
  id?: number;
  description: string;
  type:
    | "single"
    | "multiple"
    | "short"
    | "essay"
    | "code"
    | "integer"
    | "numeric"
    | "ordering";
  options: string[];
  solution?: (number | string | Program)[];
  program?: PublicProgram;
  answer_tolerances?: string[];
  answer_matching?: TextMatchingMode[];
  points: number;
  position?: number;
};
export type TextMatchingMode = "normalized" | "lower" | "exact";
export type ExamStyle = "internal" | "standard";
export type Exam = {
  seb_required?: boolean;
  record_id?: string;
  current_version?: number | null;
  style?: ExamStyle;
  shuffle_questions: boolean;
  shuffle_options: boolean;
  questions_per_attempt: number | null;
  question_pools?: QuestionPool[];
  id: number;
  title: string;
  description: string;
  courses: number[];
  course_links: { id: number; title: string; can_remove: boolean; release?: 'required' }[];
  available_to_me: boolean;
  assignment_due_at: string | null;
  last_result: { id: string; status: string; score: number | null; passed: boolean | null } | null;
  has_passed: boolean;
  duration_minutes: number;
  max_attempts: number;
  retry_interval_minutes: number;
  attempt_reset_minutes: number;
  next_round_at: string | null;
  round_number: number;
  round_attempts_used: number;
  round_awaiting_grading: boolean;
  allow_skip: boolean;
  allow_response_review: boolean;
  practice_count?: number;
  practice_items?: { id: number; description: string }[];
  next_attempt_at: string | null;
  server_time: string;
  pass_score: number;
  published: boolean;
  starts_at: string | null;
  ends_at: string | null;
  questions?: Question[];
  question_count: number;
  attempts_used: number;
  effective_attempt_limit: number;
  extra_expires_at?: string | null;
  attempts_remaining: number;
  active_attempt_id: string | null;
  audience:
    | "all"
    | "course"
    | "employees"
    | "contractors"
    | "departments"
    | "people"
    | "groups"
    | "invitation";
  allowed_departments?: string[];
  allowed_users?: number[];
  allowed_groups?: number[];
  can_manage: boolean;
  can_view_results: boolean;
};
export type LeftAttempt = {id: string; exam_id: number; title: string; status: "in_progress"; left: true; code?: "run_expired"};
export type Attempt = {
  seb_required?: boolean;
  answer_files?: Record<string, {name: string; uploaded_at: string}>;
  style?: ExamStyle;
  run?: string;
  left?: false;
  reopen_count?: number;
  allow_skip: boolean;
  review_available: boolean;
  programs_pending?: boolean;
  code_results?: Record<string, CodeRun>;
  study_links?: {title: string; path: string}[];
  question_results?: Record<string, 'correct' | 'incorrect' | 'partial' | 'pending'>;
  question_count: number;
  answer_revision: number;
  grading_revision: number;
  id: string;
  exam_id: number;
  title: string;
  number: number;
  status: string;
  deadline: string | null;
  extra_time_minutes: number;
  preview_mode?: "learner" | "unrestricted";
  preview_expires_at?: string;
  server_time: string;
  answers: Record<string, string | number | number[]>;
  questions: Question[];
  score: number | null;
  passed: boolean | null;
  pass_score: number;
  manual_grades: Record<
    string,
    { points: number | null; feedback?: string; source?: string }
  >;
  person?: string;
};
export type Result = {
  can_view_results: boolean;
  id: string;
  exam: string;
  exam_id: number;
  person: string;
  department: string;
  number: number;
  status: string;
  score: number | null;
  passed: boolean | null;
  submitted_at: string | null;
};
export type Invitation = {
  general?: string | null;
  state:
    "active" | "resume_only" | "exhausted" | "revoked" | "expired" | "blocked";
  remaining_new_attempts: number;
  can_resume: boolean;
  batch: string | null;
  id: string;
  exam: number;
  exam_title: string;
  identity_key: string;
  max_attempts: number;
  used: number;
  expires_at: string | null;
  revoked: boolean;
  url?: string;
  require_email_verification: boolean;
  verification_email: string;
};
export type Dashboard = {
  people: number;
  courses: number;
  completion: number;
  enrollments: number;
  completed: number;
  pass_rate: number;
  average_score: number;
  graded_count: number;
  pending: number;
  employee_count: number;
  contractor_count: number;
  days: number;
  trend: { day: string; count: number; average: number }[];
  departments: { user__department: string; total: number; completed: number }[];
  distribution: number[];
};
export type Guest = {
  seb_required?: boolean;
  effective_attempt_limit?: number;
  round_attempts_used?: number;
  round_number?: number;
  materials?: Material[];
  training?: boolean;
  style?: ExamStyle;
  general?: boolean;
  starts_at: string | null;
  ends_at: string | null;
  last_result: Exam['last_result'];
  has_passed: boolean;
  attempt_reset_minutes: number;
  next_round_at: string | null;
  round_awaiting_grading: boolean;
  allow_skip: boolean;
  allow_response_review: boolean;
  verification_required?: false;
  exam_id: number;
  title: string;
  description: string;
  duration_minutes: number;
  retry_interval_minutes: number;
  next_attempt_at: string | null;
  server_time: string;
  active_attempt_id: string | null;
  remaining: number;
  invitation_remaining: number | null;
  recipient: string;
  expires_at: string | null;
};
export type GuestChallenge = {
  verification_required: true;
  email_hint: string;
  title: string;
};
export type GuestEmailEntry = {
  kind?: "training";
  email_required: true;
  title: string;
};
export type GeneralInvitation = {
  materials?: LinkMaterials | "none";
  id: string;
  exam: number;
  exam_title: string;
  max_attempts: number;
  own_rules: boolean;
  starts_at: string | null;
  ends_at: string | null;
  effective_ends_at: string | null;
  attempt_reset_minutes: number;
  retry_interval_minutes: number;
  revoked: boolean;
  created_at: string;
  state: "active" | "expired" | "revoked";
  participants: number;
  url: string | null;
};
export type ResultSummary = {
  total: number;
  graded: number;
  pending: number;
  in_progress: number;
  passed: number;
  average_score: number | null;
  pass_rate: number | null;
  participants: number;
};
export type ResultsPage = {
  results: Result[];
  count: number;
  page: number;
  pages: number;
  page_size: number;
  summary: ResultSummary;
};
export type ExamInsights = {
  exam: { id: number; title: string };
  summary: ResultSummary;
  distribution: { band: string; count: number }[];
  departments: {
    department: string | null;
    attempts: number;
    graded: number;
    passed: number;
    average: number | null;
  }[];
  questions: {
    variant: string;
    figure?: Figure | null;
    question_id: number;
    description: string;
    type: Question["type"];
    points: number;
    responses: number;
    answered: number;
    full_credit: number;
    average_points: number;
    full_credit_rate: number;
    answer_rate: number;
  }[];
};
