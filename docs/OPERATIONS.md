# Run training and administer the workspace

Use [Getting started](GETTING-STARTED.md) for the first setup. Sidebar areas and tabs depend on your role. Routes below are relative to `APP_BASE_PATH`.

## Configure the organization

Open **Settings → Settings** (`/settings`). Choose **Change** next to Organization, Sign-in or Email.

Organization accepts a name up to 80 characters and a PNG, JPEG or WebP logo up to 2 MiB and 2048 pixels per side. The server re-encodes the image as PNG. Clearing the name or removing the logo restores the pack default.

Choose at least one interface language: English, Traditional Chinese or Spanish. Sign-in offers **None**, **Microsoft Entra ID** or **Google Workspace**. None keeps local password accounts; e-mail codes also need working e-mail. E-mail offers **Off**, **SMTP server** or **Microsoft 365 mailbox**.

Save before choosing **Send test email to me**. The test uses your own account address. Server-controlled sections show **Set by the server**. Ask the deployment operator to change those values. See [provider setup and environment rules](DEPLOYMENT.md#configure-environment-variables).

### Mandatory training

Choose the policy before publishing a self-paced course. The ordinary completion gate controls a single access route. A mandatory paper requires an approved enrollment and a recorded completion even if the learner also has a direct assignment. Guest exam links are unavailable. Existing links retain their policy on upgrade. Apply migrations through 0065 with the normal upgrade procedure.

1. In **Browse courses**, choose **Require a passing exam for training completion** before adding drafts. The same option is available when importing an instructor paper. Review the lessons, replace sample questions and confirm the passing score and retake rules.
2. To convert a dedicated course-audience draft, select **Make exam required**. Both course and exam management rights are required. To reverse the choice, use **Make exam optional** on the draft before issuing invitations or accepting attempts. A required paper cannot be detached or shared with another course.
3. Publish both items. Only published required papers count. After study, learners see the exam or its availability window. An ungraded response waits for review. An unsuccessful result keeps the course assignment open. Use the normal individual attempt grant if the budget runs out.
4. Check **Progress and grades**, the learning record and the assignments report. SCORM progress measures study. The grade policy still calculates a weighted score independently. A downstream prerequisite also requires all published mandatory exams to pass.

With an authenticated administrator session, send one of these JSON requests. Replace the numeric IDs with your course and exam IDs.

```http
POST /api/settings/curriculum/
Content-Type: application/json

{"country":"TW","ids":["shift-handover"],"required_training":true}
```

```http
PATCH /api/courses/42/assessments/
Content-Type: application/json

{"exam":17,"release":"required"}
```

Use `"release":"after_completion"` for an optional draft. On `POST /api/exams/` use `"required_training":true` in place of `"release_after_completion":true` in the draft example below. Repeat imports preserve existing pairs. On `GET /api/courses/42/grades/?mine=1`, `rows[].qualification` is `study`, `exam`, `review`, `retake` or `qualified`. Courses without a published requirement return null. Grade and assignment exports append a qualification column when applicable. Only a graded pass from a sitting started at or after the recorded lesson completion counts. Existing attempt limits still apply. Standard signed-in sittings already in progress keep their original admission.

### Regional courses and exams

A **Super administrator** opens **Settings → Settings → Browse courses**. Traditional Chinese starts with Taiwan. English and Spanish start with the United States. Changing the country clears the selection and loads the other catalogue. You can use both packs in one workspace. This does not translate existing lessons or change sign-in, branding or the enabled languages.

1. Expand a title. Read the three lessons, the source link and the five questions with answers and explanations. Compare escalation contacts, approval steps and examples with your own procedures.
2. Select individual courses or **Select all available**, then **Add drafts**. Each import creates a 15-minute native course and links a 10-minute standard exam that opens on course completion. Learners have up to two attempts. The platform shuffles questions and choices. Four correct answers earn 80 points and a pass.
3. Edit the drafts in **Trainings** and **Exams**. Preview the learner experience, then publish each item separately. Importing does not assign learners, schedule sessions or send mail. The [separate starter library](course-library-sources.md) still uses its existing build and import tools.

For a self-paced course, including an uploaded SCORM package, open **Course settings → Course assessment**. Create or attach a draft exam with the **Linked course participants only** audience. Select **Open this exam after course completion** before publication. The change saves immediately. Check the audience before publishing.

### Import a companion exam

1. Download the learner ZIP and the instructor JSON for the same course and language. The ZIP reports course progress. The separate public JSON contains the answer key and explanations. Keep production papers private.
2. Upload the ZIP to a self-paced course. With course management and exam authoring access, choose **Course settings → Course assessment → Import an exam draft**. Choose the JSON, check the proposed title and number of questions and click **Import draft**.
3. Verify the linked draft, preview the shuffled paper and replace public examples before any real assessment. Publish the two items separately. Neither file enrolls people or sends mail. Use a test learner without an independent exam grant to check the lock.

The editor accepts the single-choice profile generated by the gallery (`exam-bundle/1`, up to 1 MiB, 1–200 questions, 2–20 distinct options each, one zero-based answer index). Unsupported fields and media are rejected. For richer bundles use the existing server importer. It creates a standalone draft, so attach it to the course and set the release rule afterwards.

```sh
python backend/manage.py import_exam_bundle handover-en.exam.json --owner "$AUTHOR" --dry-run
```

For an API integration, convert a validated bundle to a standard exam creation request. Send the exam fields and the ordered questions at the top level. Use the authenticated author's normal session and CSRF protection.

```http
POST /api/exams/
Content-Type: application/json

{
  "title": "Shift review", "style": "standard", "audience": "course",
  "courses": [42], "published": false, "release_after_completion": true,
  "duration_minutes": 10, "max_attempts": 2, "pass_score": 80,
  "questions": [{"position": 0, "type": "single", "description": "The dispatch log lists 12 units. Two are on hold. How many can ship?", "options": ["10", "12"], "solution": [0], "points": 100}]
}
```

`release_after_completion` is an optional write-only creation field. Setting it to true requires one managed self-paced course, a participant audience, a nonempty paper and an unpublished draft. The transaction saves the release policy with the new link. Omit the field to retain existing creation behavior.

### Change the timing of an existing link

To set this on an existing link, use the course manager’s session and CSRF header. Substitute the actual course and exam IDs.

```http
PATCH /api/courses/42/assessments/
Content-Type: application/json

{"exam": 17, "release": "after_completion"}
```

The course grants access once that learner’s approved enrollment records completion. A progress estimate alone cannot unlock the exam. Set `release` to `immediate` to allow participation upon approval. Existing links keep their settings on upgrade. The scheduled `after_session` option remains separate.

Check other grants when completion must be mandatory. A direct assignment, invitation, broader audience or another linked course can grant independent access. For a strict sequence use a dedicated exam and omit those grants. Verify with a learner account before enrollment opens.

The administrator API uses the current session. Prefix these paths with the installation mount, for example `/training`. Include the normal same-origin CSRF header on writes. Keep the preview response private because it contains the answer key.

```http
GET /api/settings/curriculum/?country=TW
```

```http
POST /api/settings/curriculum/
Content-Type: application/json

{"country":"TW","ids":["shift-handover","quality-hold"]}
```

Use `{"country":"US","ids":["vendor-payments"]}` for a US example. Both methods return `items`, `installed` (IDs for that country) and `created` (a count). A first import of the two Taiwan examples returns `created: 2` on a new workspace. A retry returns `created: 0`. Invalid, unknown or repeated IDs in a request return HTTP 400. The server applies each selection in one transaction, in catalogue order. Parallel requests share the same unique course key. Renaming a course preserves that key. Duplicating it creates an independent draft.

**Upgrade**. Back up the database and media, deploy the matching application and run `python manage.py migrate --noinput` in the API container. Migration `0040` preserves result delivery for installations that already have a configured results account. Migration `0041` adds a nullable unique starter key. Older courses keep their contents. The catalogue is available immediately after upgrade and imports only on request.

The results worker checks the current AS/400 option before each changed file. Turning it off during a batch stops subsequent writes. Files already written remain on the share.

### Site options

A system administrator changes these switches under **Options** on the Settings page (`/settings`). Each change is saved at once and applies to everyone.

| Label | Default | Effect |
| --- | --- | --- |
| Video materials | On | On: managers may upload video materials. Off: video upload is hidden and video files are refused. Earlier videos still play. |
| Duplicate for courses and exams | On | On: courses and exams offer Duplicate. Off: the action is hidden and duplicate routes return 404. |
| AS/400 result files | Off | On: Passed only for AS/400 and Results folder are available. Off: both are hidden, folder routes return 404, the download format is refused, and nothing is written to a shared folder. |
| Result review lists every question | Off | On: review lists every question with the participant's answer and its result. Off: review lists only incorrectly answered questions. |
| Points beside question numbers | On | On: points appear beside each question number during an exam. Off: points are hidden. |
| Legend for answered and unanswered questions | Off | On: an answered and unanswered legend appears under the question numbers. Off: the legend is hidden. |
| Notice when answers cannot be reviewed | Off | On: participants are told when an exam does not allow answer review. Off: no notice appears. |
| E-mail address in place of employee ID | On | On: sign-in sheets print e-mail addresses. Off: they print employee IDs. |
| Empty rows up to the session capacity | On | On: sign-in sheets end with numbered empty rows up to the session capacity. Off: they list only registered people. |

## Choose roles

Only **Super administrator** manages system settings, people, groups, directory sync, mail and audit/readiness. Django data maintenance also requires `is_staff` and Django model permissions. A platform role does not grant those flags.

| Role | Courses | Exams and results | Other rights |
| --- | --- | --- | --- |
| Super administrator (`admin`) | All | All | Assign, invite, administer |
| Training administrator (`training_admin`) | All | All | Assign and invite |
| Course creator (`course_creator`) | Own | None | Assign owned courses |
| Exam administrator (`exam_admin`) | None | All | Assign exams and invite |
| Training scheduler (`training_scheduler`) | Own | Own exams, no scores/results | Schedule and see linked quiz pass status |
| Instructor (`instructor`, legacy) | Own | Own | Assign and invite for owned items |
| Learner (`learner`) | Personal access | Personal access | Take assigned or available training |

SCORM upload and editable-source access remain limited to super administrators and legacy instructors managing their own courses. Trusted same-origin mode permits uploads only by super administrators. Other course authors can use native lessons and document text imports. See [the role policy](../backend/training/access.py).

## Bulk onboarding

Open **People → Import participants**. Upload or paste UTF-8 CSV, up to 1 MB and 500 rows. Required header: `username`. Optional headers: `email,employee_id,display_name,department,employment`.

```csv
username,email,employee_id,display_name,department,employment
alex.rivera,alex@example.com,E1042,Alex Rivera,Operations,employee
morgan.lee,morgan@example.com,C102,Morgan Lee,Quality,contractor
```

Preview, correct errors, then import. Import creates the whole batch or none. It never overwrites people or accepts roles, passwords or directory subjects. New accounts are learners with unusable passwords. They can use e-mail codes after mail is configured. Use **Edit person** to set a local password if needed.

**Edit person** also changes display name, department, employment, role and active status. Login identifiers are not editable through this API. You cannot disable yourself or remove your own administrator role. Disabling an account also blocks linked guest access and preserves learning records.

The account menu's **Change password** requires the current local password. New passwords must meet Django validation, including at least 12 characters. It preserves the current session and invalidates other local sessions. Provider passwords remain managed by the identity provider. When the server sets `PASSWORD_SIGN_IN=false`, password sign-in, **Change password** and the password fields for people are absent: people use company sign-in or an e-mail code.

## Create and publish a course

Open **Training → Trainings → More → Create course**. Choose interactive content to open **Training Content Studio**, a text lesson, or **PDF / PowerPoint** text import. An administrator can also use the course menu's **Upload SCORM** for a ZIP package; once the course has content the item reads **Replace content**.

Document import accepts PDF/PPTX text, not slide layouts, images, animation or OCR. Limits are 20 MB, 50 pages, 20,000 characters per page and 500,000 overall. Review the extracted text before creating lessons. Import does not publish the course.

In Studio, use **Publish to course** to upload content and its editable backup. Use **Make available to learners** afterward, or **Publish course** in Training, to release the course. Uploading replacement content preserves its current visibility. **Download backup** keeps an editable copy; browser drafts alone do not move between devices.

Open a scheduled training by its title, then choose **Course settings** for category, duration, cover, enrollment approval and release time. Self-paced courses keep their settings dialog. Learners see published courses whose release time has arrived. The [starter library](course-library-sources.md) provides optional draft content.

## Schedule sessions and mark attendance

For an on-site event, choose **Training → New training**. Enter a title and one to ten future sessions with date, start, end and place. Add seats and people as needed. **Create and notify** appears when people are listed. Creation publishes the course and creates its registration link.

Paste e-mail addresses or employee IDs, use **Pick people**, or upload CSV/XLSX. **Download template** provides Email, Employee ID and Name columns. Each row uses Email when present, otherwise Employee ID; Name never identifies a person. Limits are 1 MiB per file, 2,000 input lines and 500 unique people per request. Resolve skipped lines before creating the event.

The training page has **Overview** and **People**. Overview contains the registration link, sessions, quiz state and **E-mail reminders**. People supports adding, moving, approving and removing participants. **Add people** adds participants directly; organizers with assignment rights also see **Assign training** for published trainings. A confirmed or pending registration reserves a seat. Learners can switch before their current session starts, subject to the destination window and capacity.

Changing a session's time or place e-mails the people registered for it; cancelling a session does too. A notice that is still waiting in the queue is checked again when it is sent: it is cancelled when the person was removed or moved, the session was cancelled, or the training is no longer open. The day-before reminder shows the place and meeting link as they are when it is sent.

For online sessions, select **Scheduled online sessions** in **Course settings** and save. Publish the scheduled course, then open the training page and choose **Add session** on Overview. Each session card has **Edit**: a session can be corrected in any state, also when the training is unpublished or the session has ended or was canceled. The card's menu holds **Cancel session** and, for a canceled session, **Delete session**. On-site courses require a place; scheduled sessions can have an HTTPS meeting link. Only managers and the learner's approved session expose that link.

From a session, choose **Attendance** after it starts. Mark **Present** or **Absent**; press the selected choice again to clear it. **Mark all present** marks the approved roster. Canceled sessions cannot be marked. Under **Sign-in sheet**, choose **PDF** for printing or **Excel** for the same roster as a spreadsheet. Attendance results are available from session start.

An on-site enrollment is completed when its session ends; roll call is optional. Marking **Present** completes it at once. Marking **Absent** keeps it not completed, also after the session has ended. Clearing a mark returns to the rule: completed once the session has ended, not completed before. Online content access within the learner's session provides automatic attendance evidence; manual marks override it. Online attendance does not itself complete the content. Moving sessions clears the old attendance evidence.

Add scheduled-course **Materials** as HTTPS links, PDF, PPTX, PPT, DOCX or XLSX files up to 100 MiB, or uploaded MP4 videos up to 2 GB. Use H.264 video with AAC audio for playback across browsers; files are not converted. Approved learners can access materials according to **Access** and **Available**. PDFs and videos support **View only**, which lets a reader view the material without a download option or a copy to keep. Videos always play in the page, including with **View and download**. A video-site link cannot enforce these controls; upload the video file instead. When the training has a quiz, **Available** offers any time, before the quiz, after the quiz, or before and after the quiz. Choose **Before and after the quiz** to close access during the reader's own quiz; **Before the quiz** also closes it after the result. **Any time** permits access during the quiz. **Lessons available** sets the same timing for lesson content. A quiz that was started counts as being taken until it has a result, also after the learner leaves an internal sitting; a left sitting stops counting only when its time is over and the quiz has closed. An open material viewer rechecks access every 15 seconds and when the page becomes visible, focused or online again, clearing its pages on refusal or after two consecutive checks without confirmation. File validation is not malware scanning. Back up material files with media.

## Course enrollment approval

Enable approval in **Course settings**. Learners request access, then see the decision. Open the training's **People** tab to approve, reject, remove or restore enrollment. A self-paced row's **People** opens its enrollment dialog after publication. Pending approval reserves a scheduled seat.

Removal blocks learning and SCORM files while preserving progress and completion history. Publication, release time and session timing still apply. Assignment does not bypass admission rules. Migration `0015_course_enrollment_approval` defaults old courses to open enrollment and old enrollments to approved.

Use **Duplicate** in a course’s action menu to create an independent draft owned by you, including its content, materials, SCORM packages and linked exam copies. You must be able to edit every linked exam. Sessions, registrations, learner records, assignments, sharing links and previous history are not copied. The copy opens in Course settings so you can change its title and dates; publish the course and exams separately when ready.

## Shareable course registration links

Use **Copy link** on the training page's Overview tab. **Open page** opens the same registration page in a new tab. The public page shows course/session facts and registration availability, not the participant roster. The recipient signs in to register. The link does not bypass capacity, approval or account checks.

Returning participants can use **Already registered? Sign in** to open My Training without changing their registration, even after registration closes.

Choose **Create new link** from the registration section's menu and confirm to replace the link. The old link stops working immediately. For self-paced courses, registration links remain under **Course settings → More options**. Numeric course links remain separate. See the [registration API](SIMPLE-TRAINING-API.md#request-and-response-contracts).

## Create an exam

Open **Exams → Exams → New exam**. Set the title, questions, duration, passing score, audience and **Exam style**. The default is **Internal training exam**; choose **Standard exam** to count at start and allow resumption. More options include timing, attempt rules and navigation/review policy. Save the draft, preview it, then publish it explicitly.

The standard types are single choice, multiple choice, short answer, essay, integer, numeric and ordering. [Programming](DEPLOYMENT.md#optional-program-grading) requires an isolated grading service. Essays require manual review. Multiple choice is all-or-nothing unless a manager imports a manual score. Managers can configure Safe Exam Browser profiles. Question attachments are reference material. Learners cannot upload answer files.

Use **Question bank** for reusable questions. Select a random subset or shuffle questions/options in an exam. Each sitting freezes a question paper. Starting an unsubmitted internal sitting again draws a new paper with current exam rules. Standard sittings and reopened submissions resume their frozen paper.

Use **Duplicate** in an exam’s action menu to create an independent draft owned by you with the same questions, audience and settings, including opening and closing times. Course links, attempts, results, invitations, assignments and previous history are not copied. The exam editor opens immediately so you can change its title and dates before publishing.

## Shared course assessments (0025)

Use **Course assessment** in course settings or **Linked courses** in the exam editor to attach an exam. One exam can serve several courses. Linking does not grant permission to edit the other item. Exam publication stays separate.

By default, approval in a released course grants access to its published exam. With [release after completion](#regional-courses-and-exams) the learner must also complete the course. Invitation-only exams still require an invitation or assignment. Course-only audience restricts access to course-derived admission. Other audience grants remain independent. Restarting an unsubmitted internal sitting, including conversion to standard, checks current admission again. A running standard sitting retains the old resumption rule after a course grant changes.

Choose **After the session** for a scheduled course to gate that course-derived access until the person's session ends. A person marked absent has no after-session grant through that enrollment. Unmarked participants retain access. A published exam with a broader audience can still admit someone through that other audience.

## Assign required training

Open **Training → Assignments → Assign training**. Choose a published course or exam, then people, departments, employment types or training groups. Add a due date and instructions under assignment options. Review the selected people before submitting.

The assignment is a snapshot, not a live directory rule. Learners see it in **My Training** or **My Exams**. Uncheck **Email the people I assign** to suppress assignment mail. Completion and overdue counts appear in the assignment report and CSV export.

Cancelling an assignment removes the requirement without deleting learning evidence. Reactivating it can enqueue a new notification. Changing group membership later does not rewrite existing assignments.

## Question bank and exam variation

Use **Exams → Question bank** to add and reuse questions. Copies are independent; exam edits do not change the bank.

## Text answer matching

Short answers accept several alternatives. Choose a rule for each:

| Rule | Comparison |
| --- | --- |
| Ignore case and extra spaces | Unicode case folding and trimmed surrounding whitespace; internal whitespace is preserved |
| Ignore case; preserve spacing | Yaksh `lower`, lowercase comparison with spaces and blank lines preserved |
| Match case and spacing | Yaksh `exact`, case and spacing preserved |

Yaksh modes treat CRLF and LF alike and ignore one final line break. An extra blank line matters. Empty answers earn zero. There is no regular-expression or substring matching. Explain required formatting in the question.

Attempts freeze alternatives and rules. Editing a question does not regrade earlier papers. API `answer_matching` aligns one rule per `solution` entry; omitted rules default to `normalized`. Yaksh imports require explicit `lower` or `exact` for every string testcase.

## Integer, numeric and ordering questions

**Integer answer** accepts 1-20 alternative whole numbers. Signs and surrounding spaces are allowed; decimal points and scientific notation are not. Values stay as strings to preserve large integers.

**Numeric answer** accepts 1-20 alternative values with individual nonnegative absolute tolerances. For example, 12.5 ± 0.05 accepts 12.45 through 12.55. Use a decimal point or scientific notation, not commas or expressions. Values use decimal arithmetic with at most 100 coefficient digits, normalized exponent -100 through 100 and 128 input characters.

**Ordering** accepts 2-20 distinct items entered in the correct order. Attempts shuffle them independently of choice-option settings. Learners reorder them or choose **Use this order**. Standard sittings and reopened submissions preserve the saved order. Restarting a never-submitted internal sitting draws a new paper.

All three auto-grade. A complete match earns full credit; incomplete or invalid submissions earn zero. API numeric solutions and tolerances are strings. Ordering answers use zero-based option indexes.

## Exam styles and submission rules (0031–0033)

Every exam has an organizer-selected **Exam style**. New exams default to **Internal training exam**; migration `0033_exam_style` gives every existing exam and attempt that style. An omitted import style also defaults to internal. Copies and exam API representations carry `style`.

**Internal training exam:** only an explicit submission before the deadline consumes an allowance. Reaching the deadline ends an unsubmitted sitting without grading or charging, even if its player is still open. Leaving before submission ends the sitting. Starting again reuses the same attempt row and number, clears answers, draws a new paper and resets the allowance plus extra minutes. Five minutes without activity signs the learner out (or ends the guest session), without submitting or charging. Returning after expiry starts over with empty answers and a fresh timer.

**Standard exam:** starting consumes one allowance from the participant budget and its invitation. Returning resumes the same answers, paper and running clock without another charge. The timer never pauses; saved answers submit at expiry even while the learner is away, including an untimed sitting's closing time. No inactivity sign-out applies. Finalization never charges again. General invitation links retain separate personal invitations and allowances for each person.

Changing the exam style applies to later sittings. A running standard sitting finishes under its stored standard rules even if the exam becomes internal. Restarting a never-submitted internal sitting after the exam becomes standard converts that same row: all new-standard-start checks apply before any change or charge; success resets the paper, answers and clock, stores standard style and charges once. Reopened submissions keep their style, saved answers and existing reopening rules in both styles, and never consume another allowance. Instructor previews are unchanged.

Migration `0031_attempt_run` added the database-defaulted run column; `0032_refund_unsubmitted_attempts` refunded old unsubmitted starts. `0033_exam_style` adds database-defaulted `Exam.style` and `Attempt.style` columns with no forward data rewrite. Its reverse runs before dropping the columns: it refunds each never-submitted standard start without taking budget usage below `round_start_used` or invitation usage below zero, and gives each a fresh 32-hex run. Internal, submitted and reopened attempts are untouched.

To roll back this style release to `ea758a12`, stop `api` and `scheduler`, run `manage.py migrate training 0032_refund_unsubmitted_attempts` **with this release's API image**, then start the previous images. Starting the previous images on the database still migrated to `0033` would count a running standard attempt twice: once at start and again at its first finalization. Do not reverse `0032` for this rollback. A further rollback to `a5cd2055` requires reversing `0032` and `0031` to `0030_general_invitation` before starting those older images.

Deploy the matching backend and player together. Internal never-submitted starts alone return a run id, kept only in player memory and sent as `X-Attempt-Run` on detail/save/submit/heartbeat calls. Missing or stale runs yield the minimal `left` GET or `409 run_ended` on writes; writes at or after the deadline return `409 run_expired`; an expired run GET returns `left` with that code. The player closes the questions and offers Start again. Standard attempts ignore run headers and return full payloads. All attempt descriptions include `style`, except the unchanged minimal `left` response; start responses also include `run` (empty for standard or reopened). Monitors, inspection, reports and scheduled expiry finalize expired standard sittings and reopened submissions, and leave unsubmitted internal sittings alone. `POST /api/guest/end/` flushes the guest session and requires CSRF protection.

## Live exam monitoring and extra time

Open an exam's **Monitor** from **Exams → Exams**. Monitoring, grading and answer inspection require result access for that exam. Training schedulers do not have that access. The monitor excludes private previews and refreshes every five seconds while visible.

Filter by participant, attempt number and status. Progress means saved answers, not correctness. **Recent contact** means a start, heartbeat or accepted write arrived within 60 seconds. The player sends a heartbeat every 15 seconds while visible. Contact is not evidence of attention, attendance or cheating.

Choose **Time extensions** and **Grant extra time** for an active, unexpired attempt. Enter 1-240 whole minutes and a reason. Combined extensions and reopenings are limited to 1,440 extra minutes. History records the actor and deadline change.

If the response is lost, use **Retry extension request** in the same tab. It reuses the stored request and does not add time twice. A new request ID means a separate grant.

**Inspect saved answers** is read-only. It shows the frozen paper and server-saved answers, not unsaved typing. **Review submission** opens grading after submission.

**Reopen & history → Reopen submission** reopens only the latest submitted attempt for that identity/exam, with no newer submitted, reopened or standard attempt and no other active standard sitting. A never-submitted internal attempt and its extension history are discarded when reopening is granted. Enter 1-240 minutes and a reason. The exam, linked account and original invitation must remain eligible.

Reopening keeps the attempt number, questions, saved answers and quota usage. It preserves the previous submission as read-only evidence, then clears the current result until resubmission and grading. Essays need fresh grading. Other passing attempts can still satisfy a requirement.

Use **Retry reopening request** after a lost response. Reload stale learner/review tabs. Reopening does not send mail. Extra time can extend an active attempt beyond the exam closing window, but does not extend guest-link validity. After closing, a never-submitted internal sitting can restart under internal rules only while its own extended deadline is ahead, keeping that deadline. A running standard sitting with time left resumes; converting an internal sitting to standard requires an open new-start window.

## Instructor exam previews

Use an exam's preview actions to inspect its paper, run a timed learner simulation or test a draft without a timer. Preview sessions belong to their creator and do not consume participant attempts, affect reports or complete assignments.

Previews support saving, resume and test grading. Each creator can retain at most 20 preview sessions per exam; they expire after seven days. Use a real synthetic participant in a test deployment to verify actual admission and reporting.

## Navigation and completed-response review

Exam settings can require sequential answers and control completed-response review. In sequential mode, the server releases later questions after earlier answers are saved. Manual submission requires answers. Standard timeouts finalize the last saved state whenever noticed; unsubmitted internal timeouts never submit.

Navigation rules are frozen for each sitting. Restarting a never-submitted internal sitting draws current rules; standard sittings and reopened submissions retain their frozen rules. Completed-response visibility is a live exam policy, so an organizer can release review later without changing grades. Result-authorized managers retain review access.

## Exams without a time limit

Set **Minutes allowed** to 0 in the exam editor for no time limit. The exam card, start dialog, player and monitor then read **No time limit**. Style, attempt rounds and retry interval rules work as for a timed exam: internal sittings restart and count at submission; standard sittings resume and count at start. Reopened submissions resume in both styles.

An untimed sitting stays in progress until submission or its closing deadline. **Closes at** is its deadline, including when that time is set, moved or removed after the sitting starts. A deadline more than 24 hours away appears as **Deadline** with date/time, then counts down during its last 24 hours. Set **Closes at** to end open untimed standard sittings: saved answers submit when any player or background expiry path notices that deadline, even while the learner is away. An unsubmitted internal sitting closes at its deadline without submitting or consuming an attempt. Background expiry also finalizes reopened submissions in both styles. A later closing time does not revive an expired deadline. Changing **Minutes allowed** leaves an existing sitting unchanged; an internal restart uses the current allowance.

**Time extensions** are not offered for an attempt without a time limit. Reopening a submitted attempt still grants 1-240 minutes, and the reopened attempt has that deadline. An attempt that was extended or reopened keeps its own deadline when the closing time changes.

## Waiting periods between exam attempts

A retry interval is measured from the start of the newest submitted, reopened or standard attempt for the same identity/exam. Account access and every invitation share it. Extra allowance or a new link does not bypass the wait. Never-submitted internal attempts create no wait and restart under internal rules without budget or round checks. Converting one to standard checks budget, round and waiting period, ignoring that internal row. Running standard sittings and eligible reopened submissions resume without another charge.

Failed rounds can renew after all attempts in the round are graded and failed, followed by the configured wait. Pending manual grading delays renewal. The interface shows the next permitted time and remaining wait; the server checks again on start.

## Assessment results and insights

Open **Reports → Results** to filter by exam, participant, department, status, outcome or period. Export uses the same filters. **Reports → Insights** shows score distribution, departments and question analysis from frozen attempt snapshots.

Use **Review submission** for essay scores and participant-visible feedback. A final grade waits until all essays are reviewed. Feedback follows the exam's completed-response visibility rule.

### Marks CSV imports

Open an exam's **Monitor → Import marks**. This requires result access for that exam. **Download marks template** follows the monitor filters and includes submitted account/guest papers, excluding previews and active attempts.

Keep `attempt_id`, `question_id`, `answer_revision` and `grading_revision` unchanged. These identify the exact frozen question and revisions. Required headers also include `points` and `feedback`. Reference columns do not change identity or score limits.

Edit `points` to a finite value from zero to the question maximum, with at most six decimal places. Blank retains the current grade. All seven question types can receive explicit manual scores. `feedback` allows up to 5,000 characters; blank retains it. To remove feedback, use `clear_feedback=true` with blank feedback.

Limits are 256 KiB, 500 question rows and 100 attempts per file. Duplicate/unknown headers, changed revisions, invalid scores or wrong question IDs reject the preview. Use normal CSV quoting for commas and line breaks.

Enter a reason, choose **Preview mark changes**, review the proposed outcomes, then **Apply reviewed marks**. A preview expires after 30 minutes. Only its creator can apply it while still authorized. Any stale paper rejects the whole batch. Answers, submission times and quotas stay unchanged.

After a lost response, use **Retry saved import** or **Refresh import status**. The same import ID returns its original receipt without grading twice. Applied receipts are retained. There is no automatic undo; create a new reviewed correction.

Each manager can hold 20 unexpired pending previews per exam. The scheduler removes unapplied previews seven days after expiry. Imports do not send notification mail. A changed pass result can change assignment completion; another passing attempt can still satisfy it.

### Reporting API compatibility

`GET /api/results/?page=1&page_size=25` returns `{results,count,page,pages,page_size,summary}`. Maximum page size is 100. Omitting `page` keeps the legacy array response, capped at 1,000 records. New clients should use pagination.

Results and CSV export share `exam`, `search`, `department`, `status`, `outcome` and `days`. Supported periods are `all`, `7`, `30`, `90` and `365`. Insights use `GET /api/exams/{id}/insights/?days=90`; add `export=csv` for question analysis.

Review writes should send both answer and grading revisions. After the first grading revision, omitting it returns a conflict. Reload the paper before retrying a stale review.

## Answer saving and learner feedback

The player sends one answer save at a time. Submission waits for pending saves and includes the latest answers. Connection failures keep the tab draft in memory and retry. **Retry saving** requests another save. Leaving or reloading ends an unsubmitted internal sitting; starting again clears its answers and resets time. Standard sittings resume saved answers and retain their running deadline.

Restarting an internal sitting invalidates the earlier tab run. A newer answer revision causes a conflict in both styles. Copy local text before **Reload saved answers** replaces the draft. The timer continues through network failures. At expiry, standard sittings and previously submitted work reopened by staff retain their existing finalization behavior. A never-submitted internal sitting ends without submission or charge. Its saved answers are cleared on the next start.

Use the current `answer_revision` with API saves and submissions. Stale writes return HTTP 409 with `answer_conflict`. Repeating a completed submission returns the existing result. Never-submitted internal sittings also require the current `X-Attempt-Run`; standard sittings ignore it. Reopened writes require a revision and no run header in both styles.

When **Show incorrect answers after submission** is enabled, learners see only incorrect or partially correct questions, their submitted answers and any recorded feedback. Original exam question numbers are preserved. Correct responses and written responses awaiting grading are omitted; if no questions qualify, the review section is omitted. Avoid placing confidential answer keys in participant-visible feedback.

## Closing SCORM lessons

Use **Save and close**. The player waits for server acknowledgment before closing. If persistence fails, it stays open for another try. **Close without saving** becomes available after failure and can lose recent progress.

A browser crash or shutdown cannot guarantee a final save. Reopening restores the last confirmed state. Progress comes from package completion/progress evidence, not from an exam score.

## Read reports

Open **Reports → Overview** for training totals and trends. **Results** filters attempts and exports the same selection to CSV. **Insights** shows exam score distributions, departments and question analysis. Managers see only records allowed by their result scope. Training schedulers see linked quiz pass status in the training page, without scores or answer details.

Use the assignment report for required-training completion and overdue status. Learners see their own results under **My Training → Results**. A pending essay keeps the final result awaiting review.

## Passed results in a shared folder

First, a system administrator must switch on **AS/400 result files** under **Settings → Options**.

A system administrator can save one Windows service account (for example `EXAMPLE\svc-training`)
and one UNC folder per exam (for example `\\files.example.test\Share\Records`). The password is
encrypted in the separate `ResultsFolderAccount` database row with the same encryption key as
Settings. Preserve that key with database backups. Only system
administrators can read or change the account, folders or delivery state.

This feature is available only when `ENVIRONMENT_LABEL` is empty. A labeled development or test
copy returns 404 for every results-folder route and never attempts delivery or changes saved rules.

The existing scheduler checks once per tick. When an exam's passed list changes, it writes exactly
the bytes of that exam's manual **Passed only for AS/400** CSV. An empty passed list writes nothing;
missing or conflicting employee identities must be resolved first. The normal file is
`exam-<id>-passed-as400.csv`, replaced with exclusive access. If that file cannot be replaced because
of its permissions or a lock, a new `exam-<id>-passed-as400-<YYYYMMDD>-<HHMMSS>.csv` is created beside
it (UTC, never overwriting an existing second name). The folder must already exist. Delivery never
reads, deletes or renames files. Removing a rule leaves files already written in place.

Failures wait 2, 4, 8, 16, 32, then at most 60 minutes between attempts. A rejected sign-in sets
`refused` for the whole site and stops all automatic sign-ins until an administrator saves the
account again (an empty password retains the saved password) or a folder test succeeds. Saving
the account clears all retry delays; a successful test clears `refused` but keeps rule retry times.
**Write again** clears the saved content hash and retry delay; the next tick performs delivery.
Only a folder test connects during a request. Tests are limited to one per ten seconds for the
site and create an empty `training-test-<8 hex>.tmp` with server-side deletion on close.

The application signs in with NTLM over SMB 2 or 3 on TCP 445 with signing required; Kerberos is not
used, so the file server must accept NTLM for this account. One sign-in with its file work is cut off
after 30 seconds and reported as not reached: a file server that stops answering cannot hold up the
scheduler's other duties. If the encryption key changes, the saved password can no longer be read and
Settings asks for it again.

Migration `0039_results_folders` only creates the two new tables; it does not alter existing tables
or copy data. The optional integration test in `training.test_results_folder.RealSMBTests` is for an
owner-run throwaway server only: set `SMB_TEST_FOLDER`, `SMB_TEST_ACCOUNT` and `SMB_TEST_PASSWORD`.
It leaves CSV files, tests a locked primary file, and deliberately makes one rejected sign-in.

## Guest invitation cohorts

Open **Exams → Guest invitations → Create invitation batch**. Choose a published exam and paste/upload UTF-8 CSV with required `key` and optional `verification_email` headers. A batch accepts 1-200 recipients and up to 256 KB. Set a per-link limit of 1-100 attempts and validity of 1-90 days.

```csv
key,verification_email
E1042,alex@example.com
morgan@example.com,
```

Choose **Validate recipients**, then issue the batch. Aliases resolve to the same retained identity; duplicate or invalid recipients reject the batch. Unknown keys create guest identities, not login accounts. Account and guest attempts share the identity's exam budget; the link also has its own cap.

Recipient e-mail verification is on by default in the organizer forms. Without it, anyone holding the link can use the named identity. Verification requires working e-mail. The system does not automatically send invitation links; distribute them through your approved channel.

**Download invitation links CSV** before closing. Full links live in the dialog's memory; history retains metadata. If the response is lost, **Retry batch request** can recover the same request within ten minutes. Keep the dialog open. Reissuing links never resets attempt budgets.

History supports search, filters and pagination. **Disable** rejects later guest requests, including saves from an active attempt. It retains answers and used attempts. Treat downloaded links as credentials.

A general invitation is one link an organizer can share with a group.
Each person verifies their own e-mail address. The link follows the exam's rules by default, or carries its own rules;
attempt budgets remain per exam and identity. After verification, each link visitor has a personal API request
allowance like a signed-in user.
Disabling the general link stops everyone who entered through it, including active guest sessions.
Each address can receive at most five code mails per ten minutes across all general links.
The site-wide sign-in allowance `AUTH_NETWORK_LIMIT` also counts these code requests and verifications in the
bundled deployment; see the group sizing below.
General invitations require outgoing mail.

## Shared-office sign-in limits

Password login and code requests/verification share 20 requests per account per ten minutes. Username, e-mail and employee ID aliases share the counter. Guest verification uses an invitation counter. The separate direct-peer limit defaults to 300 per ten minutes, controlled by `AUTH_NETWORK_LIMIT`. HTTP 429 includes `Retry-After`.

The bundled Nginx peer is shared by users, so `AUTH_NETWORK_LIMIT` is a site-wide allowance. Each e-mail code sign-in
and each link verification counts two requests: request and verify. Size it for the largest group signing in within
ten minutes; the default of 300 covers about 150 people. Enforce real client-IP limits at the trusted outer proxy.
General API throttles separately allow 600 requests per minute per signed-in user or verified link visitor;
unverified anonymous requests share the direct-peer allowance (6,000 per minute with `DEBUG=true`).
These are traffic controls, not a capacity promise.

Sign-in codes have six digits, expire after ten minutes, allow at most five incorrect entries and are consumed on success. Unknown addresses receive the same response. Mail failures do not prove whether an account exists.

## Directory provisioning operators

Configure [the directory app](DEPLOYMENT.md#microsoft-entra-directory-provisioning), then open **People → Sync from Microsoft Entra**. Preview counts and samples before applying. Apply fetches a new complete listing. CLI dry-run and apply are also available:

```bash
DEBUG=true .venv/bin/python backend/manage.py sync_directory --help
```

In a deployment, run `python manage.py sync_directory` inside the API container for a dry run. Add `--apply` to write. `--from-file` accepts a complete Graph-shaped JSON listing with no next-page link. Never use a partial export: absence can mean a leaver.

Eligibility requires Member, enabled status, a usable mail address or UPN, a license by default, and an allowed domain when configured. New people are learners with unusable passwords. Existing roles/employment remain. Nonempty directory fields can update linked profiles; blank values do not erase local values.

Identifier collisions are reported, not merged. Directory subjects link identities; matching e-mail alone does not. Keep retained identities and learning evidence while resolving conflicts.

Only explicit disablement or absence from a complete listing deactivates a linked account. Local, other-tenant, admin, staff and superuser accounts are protected. A local enable/disable clears directory ownership so sync cannot undo a local suspension.

If deactivation candidates exceed `max(20, 10% of active linked accounts)`, no deactivations apply. Other safe changes can proceed. The CLI-only `--allow-mass-deactivation` override needs a reviewed complete source. Failed scheduled runs wait at least an hour; manual preview remains available.

### Email codes for selected domains

`EMAIL_CODE_DOMAINS` lists exact domains, such as `example.com`. With the global Entra code override false, only active directory-linked learners without staff/superuser flags can use this exception.

For an unknown address in that list, an exact Graph mail lookup can create a learner only if one enabled Member matches and no identity collision exists. Bulk-sync license/domain filters do not govern this lookup. Explicit disablement or removal still affects these accounts.

Empty the domain list to disable the exception. Previously issued codes for those directory users can no longer be verified. Their accounts and history remain.

## Outside-company profile refresh at sign-in

Members outside `DIRECTORY_EMAIL_DOMAINS` can refresh directory profile fields during Entra or e-mail-code sign-in. Refresh is limited to once per 24 hours with a 4.5-second deadline. E-mail comes from `mail`, not an external-guest UPN. Conflicting identifiers are skipped.

Explicitly disabled Members cannot sign in. Guest objects are unchanged. Graph errors in profile refresh do not block sign-in. This does not widen bulk synchronization or pre-create outside-domain people.

## Training groups

Under **People**, manage groups and their members. Use manual groups for a selected roster. Course/exam assignments take a snapshot of the active members at assignment time. Groups can also define an exam audience, where current membership governs new access.

System administrators can link a group to Microsoft Entra using a reviewed preview. Configure `GroupMember.Read.All` in addition to `User.Read.All`. Transitive user membership includes nested groups; devices, contacts and service principals are excluded. Unknown users are not created by group sync. Provision people separately.

Linked memberships are read-only locally. Unlinking retains the current members and makes the group manual. A preview expires after 15 minutes and is rechecked on apply. Automatic sync refuses removals exceeding half of a group with at least ten members; use a fresh reviewed Sync now preview to resolve it. See [the group implementation](../backend/training/entra_groups.py).

## Email notifications and delivery log

Open **Settings → Email** (`/email`) for sender status, queued/failed counts and delivery history. **Send test email to me** allows three requests per rolling ten minutes, including failures. It sends only to your own address. Accepted means the service accepted the message, not that it reached the inbox.

Notifications are English text/HTML with organization identity, event facts, an action link and a plain fallback URL. Meeting links appear only for approved recipients. The sender comes from the effective e-mail settings.

Website session times show the configured venue time first, with an event-date abbreviation in parentheses (CST/CDT, EST/EDT, etc.). The computer's time appears on a second line only when either endpoint differs; equivalent zones do not create duplicate rows. There are no Venue/System or Central/Eastern headings. Without a configured venue zone, the website shows computer time only. Notification subjects/bodies use venue time first and add the saved recipient zone only when different; mail cannot detect the recipient's current device. Unknown recipients get only venue time, falling back to NOTIFICATION_TIME_ZONE only if no venue or recipient zone exists. This covers cancellations, confirmations, changes, assignment deadlines and quiz notices. Event-date daylight-saving conversion, cross-date ranges, stored UTC schedules and date-entry interpretation are preserved. Sent mail remains a historical snapshot; changing the display does not resend it.

Assignment, enrollment decisions, scheduled registration, pending requests, participant cancellation, session changes and session cancellation can enqueue mail. New one-step training enables reminders. Existing courses keep reminders off until enabled. Publication, grading and invitation-link creation do not send those links or results automatically.

**E-mail reminders** controls session-tomorrow, quiz-ready and one quiz reminder. The quiz reminder is due 72 hours after the ready batch was produced and only for eligible people who have not passed. A person marked absent receives no after-session quiz mail. Disabling reminders cancels eligibility for queued reminders too. See [the exact reminder windows](SIMPLE-TRAINING-API.md).

The training's **All e-mails** rows are a read-only schedule/status view. The reminders switch applies to all three automatic reminder types across that training's sessions; there are no per-type or per-session switches, template editors, or independent send-time fields. Session reminders are planned 24 hours before session start, no earlier than course release. Quiz-ready mail waits until session end, exam opening and course release have all been reached, even if quiz access itself allows an earlier start. The 72-hour follow-up is measured from ready-batch production, so its displayed date can move if production is delayed. Subjects and message text are currently defined in `backend/training/notifications.py`. Delivery-log **Cancel** applies to an already queued recipient message, not a future **Scheduled** row or an entire notification rule. Turning reminders off does not turn off registration confirmations or session-change notifications.

The scheduler claims messages before network I/O. Event keys prevent duplicate enqueueing. Messages use event-time address/content snapshots, and delivery rechecks recipient activity. Directory synchronization itself sends no mail.

Mailbox rejection pauses the whole queue, including later additions. HTTP 429/503 can use Retry-After, clamped to one minute through one hour. Other retry pauses grow through 1, 2, 4, 8 and 15 minutes. A successful send, including a test, clears the pause. Queued mail resumes on a later scheduler tick.

Ambiguous failures, including timeouts and HTTP 500/502/504, fail without automatic resend. The message may already have arrived. Review before choosing **Retry**. **Cancel** applies only to queued rows. Codes and test messages cannot be retried from this queue.

The daily limit counts accepted platform messages in a rolling 24 hours. Codes and tests count but bypass the limit. Mail sent outside the platform is not counted. `EMAIL_NOTIFICATIONS_ENABLED=false` pauses delivery and preserves existing queued rows; new events while disabled are not queued. Synchronous codes/tests remain separate.

`EMAIL_ALLOWED_DOMAINS` restricts all mail to exact recipient domains (comma-separated, case-insensitive; empty allows any domain). Subdomains must be listed separately; refused mail is cancelled without affecting mailbox health. A guest who enters another address is told at once which addresses are accepted, and no code is made.
`ENVIRONMENT_LABEL`, when set, prefixes outgoing subjects with `[label] `; delivery logs retain their composed subjects.

Queue snapshots contain personal information. Define retention and restrict access to the delivery log and backups. Logs use sanitized reasons, not raw provider responses or credentials.

## Cancel training or delete courses and exams

Use the training menu's **Cancel training** to cancel unfinished sessions while preserving enrollment and attendance history. **Cancel session** affects one session and uses the existing cancellation notices.

**Delete course** previews affected records and requires the exact title. It deletes course learning records but preserves linked exams/results. It does not physically purge all retained media files.

**Delete exam** also requires the title. Any participant attempt, even in progress, blocks deletion. Unpublish the exam instead. Private previews alone do not block deletion. Unpublishing preserves results and attempt budgets.

## Question figures and exam bundles

Question figures support PNG, JPEG and WebP uploads. Use the question editor to upload and preview them. Figures travel with frozen attempt snapshots; do not replace historical evidence by editing a live file.

The `import_exam_bundle` management command imports reviewed exam-bundle/1 JSON files as draft exams. Inspect its options before use:

```bash
DEBUG=true .venv/bin/python backend/manage.py import_exam_bundle --help
```

The exam API read/create representation carries `style` for copies and exports; include it in the bundle exam settings to preserve the choice. `import_exam_bundle` accepts `internal` or `standard`, defaulting to internal when omitted. The question-only `import_yaksh` command also accepts `--style internal|standard`, defaulting to internal.

Keep source bundles outside public assets when they contain answer keys. Review all questions and figures before publishing.

## Operator checks and recovery

Open **Settings → Settings → Advanced maintenance → Deployment readiness**, or run `python manage.py check_deployment --strict` in the API container. The checks report local configuration, not live provider acceptance. Email **Off** is listed as Off and does not fail the strict check.

Use [the backup and restore procedure](DEPLOYMENT.md#back-up-and-restore). Keep database, media and effective encryption keys together in the recovery plan. Restore into a fresh isolated project before routing traffic.

## Migrations and rollback

Deploy matching web, API, content and scheduler images. Keep the previous environment, images and consistent database/media backup. The [migration files](../backend/training/migrations/) are the schema record.

| Migration | Upgrade or rollback concern |
| --- | --- |
| `0005` answer revision | Reload old attempt tabs after deployment. Saves use revisions to avoid overwriting another tab. |
| `0007` numeric questions | Adds numeric tolerances without rewriting existing results. Old clients cannot author the new types. |
| `0008` retry interval | Existing exams default to zero wait. |
| `0009` text matching | Preserves existing matching defaults and frozen attempt rules. |
| `0010` navigation/review | Existing behavior remains; new attempts freeze navigation rules. Review visibility stays a live policy. |
| `0011` previews | Private preview state is separate from participant evidence. Keep it during image rollback. |
| `0012` monitoring, `0013` reopening | Preserve extension and submission history. Deploy matching player/API/worker code and reload old tabs. |
| `0014` grading revision/imports | Adds grading revisions and protected import receipts. Reload review tabs. Preserve applied receipts. |
| `0015` enrollment approval | Existing courses stay open, enrollments approved. Upgrade content service with API; reopen SCORM to replace old participant-bound content cookies. |
| `0016` covers/progress, `0017` rounds/sessions | Preserve covers, progress, rounds and session records. Old images cannot enforce the new session/round behavior. |
| `0018` outbound e-mail | Migrate before starting the scheduler. No old assignments/enrollments are backfilled. |
| `0019` directory/groups | Check case-equivalent subjects before the unique constraint. Disable scheduling for image rollback; keep people and schema. |
| `0020` question figures | Keep schema applied. Before pre-feature image rollback, remove frozen grading guides as described below to avoid exposing them. |
| `0021` linked groups | Leave applied for image rollback. Old images can modify memberships without respecting links; pause those operations. Reversing to `0020` drops link metadata but keeps groups/members. |
| `0022` roles | Field-choice change with no SQL schema change. Before old-image rollback, record and map new role values to learner, or block their sign-in. Old dashboard behavior can expose aggregates to unknown roles. |
| `0023` on-site courses | Keep migration applied. Old images hide material/attendance controls and cannot enforce venue rules. Do not edit those records through old code. |
| `0024` registration keys | Keep migration applied. Old images ignore public registration keys; unrotated keys work again after redeployment. |
| `0025` shared assessments | Keep migration applied. Old images see only the earliest surviving `Exam.course` link. Reversing to `0024` discards extra links. Avoid link edits through old images. |
| `0026` course audience | Old images do not understand course-only audience. Review affected exams before rollback. |
| `0027` simple training | Existing rows keep reminders off and immediate quiz release. Keep additive schema during image rollback. Old code ignores after-session gating and reminder revocation. Pause queue delivery and unpublish affected quizzes before rollback if early access must stay blocked. |
| `0028` settings | Adds optional settings and nullable unique Google subject. Keep schema and encryption key; old images do not use saved provider settings. Restore environment configuration before reverting. |
| `0033` exam styles | Defaults existing exams/attempts to internal. Stop API/scheduler and reverse to `0032_refund_unsubmitted_attempts` with this release image before starting the preceding images; see exam-style rollback above. |

Do not reverse migrations as a routine image rollback. Reversal can discard evidence or metadata. See [deployment recovery](DEPLOYMENT.md#upgrade-and-roll-back).

### Roll back question figures safely

Before returning to images from before `0020_question_figures`, pause incoming requests and attempt creation. Back up and verify the database. While the current image is still running:

```bash
docker compose exec -T api python manage.py remove_snapshot_grading_guides --dry-run
docker compose exec -T api python manage.py remove_snapshot_grading_guides
```

Then restore the old images, leave 0020 applied and resume traffic. The command removes only frozen `grading_guide` keys from active/finished attempt snapshots. Answers, figure references and question order remain. Question and bank guides stay stored. Staff lose frozen guides on those attempts.

Reversing 0020 drops stored figures and grading-guide columns but does not scrub historical snapshot JSON. It is not a substitute for the command. Use reversal only when deliberately removing the feature, with a verified backup.

### Guest invitations and quiz preflight (2026-11-30)

The exam menu's **Invite guest** carries that exam into personal, general and batch invitation forms. An invalid
or unavailable exam in the URL never falls back silently to another exam. Confirm the exam in the form before
creating a link; previously issued links retain their original exam and can be disabled and replaced.

Account and guest preflight show the number of graded failures per round and the configured renewal delay,
measured from the last grade in that round. Personal overrides use the effective limit. The invitation's own
attempt cap and expiry still apply independently; a renewed exam round does not refill an exhausted link.

Personal exam invitations allow access to materials belonging to linked, published and released scheduled
trainings. Each material's availability and view-only setting are enforced on list and file requests. General
links keep their explicitly configured Materials policy (including None); training links keep their own scope.
No unpublished/unrelated training is exposed. Materials appear on the invitation page before starting and when
returning after a result. This applies to uploaded Materials; interactive lesson packages still require the
existing company sign-in route.

Learner response review lists only incorrect or partially correct questions, computed from the frozen
attempt snapshot and the existing scoring function, including manual grades. Correct questions and written
responses awaiting grading are omitted entirely, including their answers and feedback. A written response
appears after grading only when it earns less than full credit. No solution, accepted answer, tolerance/matching
rule or grading guide is included. **Show incorrect answers after submission** controls visibility through the
existing `allow_response_review` setting. With it disabled, no responses are listed. The question count stays
the total for the attempt. Active attempts receive no correctness feedback; staff grading and preview
**Inspect test result** retain the full paper and answers.

Exam editors show Opens at / Closes at in the main Exam schedule section, with the reader's time zone. The
exam list, training overview and guest preflight show the dates even when the opening time is in the past.
Training session gates are displayed separately; creating an assignment is not the exam's opening date.
The existing scheduled-course gate applies only to course-audience exams with after-session release and
early access disabled. Invitation links still respect the exam's own opening and closing dates.
