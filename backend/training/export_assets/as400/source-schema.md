# PostgreSQL source schema and record meanings

Derived from `backend/training/models.py` and migration
`0037_definition_versions`. This describes application tables; it is not a command
to create or modify the live Training database. PostgreSQL uses Django BigAutoField
(`bigint` identity PK), `jsonb`, `uuid` and `timestamp with time zone`. Display
`record_id` and `current_version` are computed properties, not stored columns.

## Exam and training catalog

`training_exam` has the following columns. Foreign keys store `_id` values.
Positive integer fields carry nonnegative checks; the application also validates
its enumerations and business ranges.

| Columns | PostgreSQL types / meaning |
| --- | --- |
| `id` | bigint PK; `EXAM-{id:06d}` is its readable code |
| `title`, `description` | varchar(200), text |
| `owner_id` | bigint FK → training_user; authoring and result scopes are independent |
| `course_id` | nullable bigint FK → training_course, rollback compatibility only; use CourseAssessment for current links |
| `style` | varchar(16): internal / standard |
| `duration_minutes` | integer; 0 is untimed |
| `max_attempts` | smallint, at least 1 |
| `retry_interval_minutes`, `attempt_reset_minutes` | integer, each bounded to 525600 |
| `allow_skip`, `allow_response_review`, `published` | boolean |
| `pass_score` | smallint, 0–100 |
| `audience` | varchar(20); all, course, employees, contractors, departments, people, groups or invitation |
| `allowed_departments` | jsonb; not exported |
| `starts_at`, `ends_at` | nullable timestamptz |
| `created_at` | timestamptz |
| `shuffle_questions`, `shuffle_options` | boolean |
| `questions_per_attempt` | nullable smallint |

Allowed users/groups use Django many-to-many join tables
`training_exam_allowed_users` / `training_exam_allowed_groups`. Questions live in
`training_question` with an exam FK, content, answer rules, weights and figures.
No questions, solutions, answers, guides or audience membership are exported.

`training_course` is the training master: `id` bigint PK (`TRN-{id:06d}`),
`title` varchar(200), `description` text, `category` varchar(50), `cover`
varchar(80), `duration_minutes` integer, `published` boolean, `requires_approval`
boolean, nullable `release_at` timestamptz, `delivery_mode` varchar(16),
`venue` varchar(10), `content_timing` varchar(8), `reminders` boolean,
`owner_id` bigint FK, `blocks` jsonb and `created_at` timestamptz.
Its nullable unique `registration_key` varchar(64) is a capability and is excluded.
The export contains only the explicit catalog metadata listed in `schema.json`.

`training_courseassessment`: `id` bigint PK, `course_id` and `exam_id` bigint FKs,
`created_at` timestamptz, nullable `created_by_id` bigint FK, `release` varchar(16)
and `allow_before_session_end` boolean. `(course_id, exam_id)` is unique. The
export's mapping is current association metadata, not a historical enrollment join.

## Definition history

| Table | Parent FK | Other columns / constraints |
| --- | --- | --- |
| `training_examversion` | `exam_id` → training_exam | `id` bigint PK; `number` integer ≥1; unique `(exam_id, number)` |
| `training_courseversion` | `course_id` → training_course | `id` bigint PK; `number` integer ≥1; unique `(course_id, number)` |

Both tables also contain `created_at` timestamptz (recording time), nullable
`actor_id` bigint FK → training_user, `snapshot` jsonb, `content_hash` varchar(64)
and `baseline` boolean. Audited application definition writes append a new version
when the canonical content hash changes. Read endpoints do not create history.
Snapshots are internal and can contain protected content; exports select only
title, pass threshold and version metadata. Baselines capture what was observed
when tracking began, not a reconstruction of earlier revisions. The migration
does not attach old attempts or enrollments to today's baseline.

Exam and training versions are independent; an exam edit does not increment its
linked training's version. Audited application/admin/import workflows capture
history; raw SQL, bulk writes and external scripts must use the version helpers
explicitly. Skipped intermediate writes cannot be reconstructed. Media snapshots
contain references/metadata, not preserved file bytes or a guaranteed full restore.

## Attempt result evidence

`training_attempt` has UUID PK `id`, protected FKs `exam_id` and `identity_id`,
nullable `exam_version_id` FK → training_examversion, nullable `invitation_id`,
`number` integer and unique `(exam_id, identity_id, number)`.

| Columns | PostgreSQL types / meaning |
| --- | --- |
| `style`, `run`, `status` | varchar(16), varchar(32), varchar(20) |
| `pass_score` | smallint frozen at start |
| `score`, `passed` | nullable double precision percentage / boolean; final only if graded |
| `answer_revision`, `grading_revision`, `reopen_count` | nonnegative integers; grading revision changes on grade/reopen workflows |
| `started_at`, `deadline` | timestamptz |
| `submitted_at`, `graded_at`, `last_seen_at`, `last_saved_at` | nullable timestamptz |
| `extra_time_minutes` | smallint, bounded to 1440 |
| `allow_skip`, `unlocked_question_count` | boolean / smallint (1–200) |
| `snapshot`, `answers`, `manual_grades` | jsonb; never exported |

New attempts bind a definition version at start. Regrade/reopen preserves the
UUID and bound version; retakes have separate UUIDs. Historical null version
means unknown and must stay null. A submission time alone is insufficient:
`status=in_progress` after reopening is no longer a final submitted result.
The ZIP therefore exports submitted statuses `graded` / `pending_review` and a
separate withdrawal feed for reopened in-progress attempts.

`training_identity` has UUID PK and nullable one-to-one `user_id` protected FK to
`training_user`. The export reads employee IDs only through that FK. Identity
capability keys and invitation identifiers are excluded. `training_user.employee_id`
is nullable unique varchar(64), not a numeric field; leading zeros matter.
`training_user.email` is varchar(254). The employee ID has priority; a missing ID
uses the stored account email as an explicitly tagged fallback, leaving the ID
blank. For an identity without an account, only the attempt's matching invitation
can supply `training_invitation.verification_email` (varchar(254)). That assigned
or verified address is a matching candidate, not evidence of employment. Labels,
private identity keys and verification challenge records are never parsed.
Missing both keys or malformed employee IDs go to the rejection file. The machine
columns `identity_key_type` and `identity_key` are export values, not new columns
on the source identity table.

`training_enrollment.course_version_id` is a nullable protected FK to
`training_courseversion`. It records the definition bound to a newly created
enrollment, not a guarantee of the content eventually completed. Old enrollments
retain null. Enrollment/attendance/completion records are outside this exam export.

## Exact schema inspection in an authorized development database

This read-only query can verify deployed column types after migration without
selecting business records. Do not expose private identity/capability values.

```sql
SELECT table_name, ordinal_position, column_name, data_type,
       character_maximum_length, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN ('training_exam', 'training_course',
    'training_courseassessment', 'training_examversion', 'training_courseversion',
    'training_attempt', 'training_enrollment')
ORDER BY table_name, ordinal_position;
```
