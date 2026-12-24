# Training System

Self-hosted training, course authoring and assessment for an organization.

**[Try the demo](https://teddashh.github.io/Training-System/demo/)** · Work with synthetic data. Changes stay in this tab for the day. Choose **Reset** to start over.

[繁體中文](docs/README.zh-TW.md) · [Español](docs/README.es.md)

## Take a SCORM 2004 course, then sit the exam

The work order says 120. The cart holds 108. In **The missing twelve**, move the counter, check the batch numbers and decide what the next shift can release. The other three cases let you compare payment instructions, fact-check an AI draft and recover a missing revision.

[The missing twelve](https://teddashh.github.io/Training-System/demo/?lang=en&course=handover) · [The 4 p.m. wire](https://teddashh.github.io/Training-System/demo/?lang=en&course=payments) · [Did we promise delivery?](https://teddashh.github.io/Training-System/demo/?lang=en&course=ai) · [Four copies, one deadline](https://teddashh.github.io/Training-System/demo/?lang=en&course=digital-tools)

![A shift lead checks the cart against the work order before releasing a shipment.](docs/screenshots/handover-en.png)

Work through three lessons and their examples, then review the job checklist. Try **Guided practice** for feedback or skip it. Practice has no grade. You can save and resume partway through.

Choose **Complete course** and **Save and close**. On the same card, select **Review exam rules**. The exam uses a different order, B62. This time, some units are on hold and others need rework. How many can ship? Each paper has five questions, a ten-minute limit and a pass mark of 80%. You have up to two attempts. The platform shuffles questions and choices.

As **Administrator**, use **Class activity** to leave feedback on a learner’s session. Check the exam result separately. **SCORM Course ZIP** downloads the lessons and optional practice in your chosen language. The package reports completion without a grade. If you upload it to another LMS, assign the exam there separately.

In **Course settings → Course assessment**, choose **Open this exam after course completion** for a self-paced course with a linked participant exam. New Taiwan and US drafts start with this setting. Existing links keep their previous timing. A separate assignment, invitation or another course can still grant access. [Configure exam release](docs/OPERATIONS.md#regional-courses-and-exams).

To try this in your own installation, download both files from one card as Administrator. Upload the **SCORM Course ZIP** as a self-paced course. In **Course assessment → Import an exam draft**, select **Sample exam with answers (JSON)** and confirm the title and question count. Review the questions, check the completion rule and publish the course and exam separately. The sample answers are public. Replace them before using the paper for a real assessment.

A card now lists every available paper with its own result and retry time. To change the selection, attach or detach exams in the course editor. The demo reads at most 21 matching sessions for a 20-row activity page. In a local test with 10,000 records, median first-page processing fell from 3.051 to 0.489 ms. [Import contract](docs/OPERATIONS.md#import-a-companion-exam) · [End-to-end audit in Traditional Chinese](docs/E2E-AUDIT.zh-TW.md)

In the handover course, reconcile the cart with the hold tag. In the other three courses, compare records before making a decision. Save the checklist as a standalone HTML file. The player remembers unfinished work. A missed practice decision takes you back to the example. After a graded gallery exam, use the lesson links above the answer review. Two mistakes on the same skill give you one link. A review bookmark leaves your original completion intact.

Open **Instructor resources** on the card for the public answer file. Write your own questions before using these examples for real qualification. On a self-hosted site, **Review lesson** takes a learner back to the required course after a failed attempt. If a manager replaces a package or another device starts the same single-SCO lesson, reopen it to continue from the current record. Previously awarded credit stays in place.

## Import the original library as drafts

The 60 courses contain 163 optional practice checks. The 20 papers contain 100 separate workplace decisions with explanations. In a new isolated installation, set the package directory, site URL, protected administrator session file (mode 600), new receipt path and administrator ID. Run from the repository root with the backend environment active.

```bash
python3 scripts/build_original_library.py --output "$PACKAGES"
python3 scripts/import_original_library.py --url "$TRAINING_URL" --auth "$AUTH_FILE" \
  --packages "$PACKAGES" --record "$RECEIPT" --expected-admin "$ADMIN_ID" --link-finals
```

With `--link-finals`, 17 papers open after the matching course is complete. Three developer papers cover several courses and remain independent. Omit the flag to keep all papers independent. To resume, reuse the original output, receipt and flag setting. Review and publish drafts separately. The importer does not enroll learners or send mail.

On the same build, deferring regional packs until the administrator selects Taiwan or the US reduced initial decoded JavaScript for the four cards from 593,003 to **509,436 bytes** (14.1%). We alternated builds in local Chromium after warm-up, seven fresh sessions per build, and compared the displayed text.

## Require a pass for training credit

For a self-paced course, select **Require a passing exam for training completion** when adding a Taiwan or US starter course or importing a sample paper. To use an existing draft, open **Course assessment → Make exam required**. The draft must belong to this course alone, use the course audience and have no invitations or attempts. Review the content and publish the course and exam separately.

Learners finish the lessons before starting the exam. A direct assignment or a guest link cannot skip study. If the first attempt fails, the assignment stays open. After all published required papers pass, **Progress and grades** shows **Qualified**. The learning record keeps the lesson completion date. The assignment records when the last requirement was met. Existing courses keep their previous settings.

In a local SQLite test with 120 papers, including 24 required papers, the median time to evaluate access fell from 21.09 to 15.23 ms. The two implementations returned identical results in 153 alternating comparisons. [Reproduce the workflow](docs/OPERATIONS.md#mandatory-training).

## What you can do

- Learn: take courses, resume SCORM lessons and track required training.
- Author: build lessons in Studio, import document text or upload SCORM packages.
- Run sessions: schedule training, register people and record attendance.
- Assess: create exams, reuse questions and review written answers.
- Report: view completion, exam results and question analysis; export records.
- Administer: manage people, roles, organization settings, sign-in and e-mail.

## Start with a workplace course and exam

[Open Settings in the demo](https://teddashh.github.io/Training-System/demo/?route=%2FTraining-System%2Fdemo%2Fsettings) and select **Browse courses**. In your own workspace, sign in as a super administrator and open **Settings → Settings → Browse courses**.

| Country | Content | Example decisions |
| --- | --- | --- |
| Taiwan | 12 courses in Traditional Chinese | Hand off a work order, quarantine a suspect lot or help a shopper use an e-invoice carrier |
| United States | 12 courses in English | Verify new ACH instructions, trace a shipment or correct a missed time punch |

Expand a course to review three lessons, five questions, answers and explanations. Select one or more courses and choose **Add drafts**. Each course gets a linked exam. Review local procedures, then publish the course and exam separately. Repeating the import preserves your edits.

The two packs include **72 lessons and 120 questions**. Switching country leaves the interface language unchanged. See the [catalogue screenshot](docs/screenshots/curriculum.png), [administrator API and upgrade steps](docs/OPERATIONS.md#regional-courses-and-exams) and [upstream changes](UPSTREAMS.md).

Studio now supports 33 block types, including Cards. In a local SQLite test with 400 versions, fetching version history took a median **16.2 ms**, down from **46.0 ms** with identical output. [Measurement details](UPSTREAMS.md#version-history-measurement)

## Run a training cycle

Set course prerequisites, open a registration window and assign an instructor. Combine native sections with SCORM lessons. In **Exams**, draw from question pools, preview the paper, monitor saved answers and review grades or grant another attempt. Safe Exam Browser profiles are optional. [Programming questions](docs/DEPLOYMENT.md#optional-program-grading) need a separate grader.

In local tests, repeating a 12-course import used **one query instead of 12**. For 501 simultaneous exam starts, the median fell from 29.530 s to 16.719 s. [Test conditions and report timings](UPSTREAMS.md#training-workloads)

## Quick start

Install Docker Engine and Compose v2. From the repository root:

```bash
cp .env.example .env
chmod 600 .env
```

Edit `.env`: replace `SECRET_KEY` and `POSTGRES_PASSWORD` with separate random values. Keep `DEBUG=true` for this local trial and set `DEMO_MODE=false`. Leave provider credentials empty.

```bash
docker compose up --build -d --wait
docker compose exec api python manage.py createsuperuser --username training-admin
docker compose exec api python manage.py shell -c "from training.models import User; u=User.objects.get(username='training-admin'); u.role='admin'; u.save(update_fields=['role'])"
```

Enter your administrator e-mail and password at the prompts. The last command grants the platform **Super administrator** role to that account.

Open <http://localhost:8080> and sign in. Open **Settings** in the sidebar, then the **Settings** tab, to set organization name/logo, interface languages, sign-in and e-mail. Save, then use **Send test email to me** if e-mail is enabled.

This is a local trial. Follow [Getting started](docs/GETTING-STARTED.md) for the first workflow and [Deployment](docs/DEPLOYMENT.md) for HTTPS and production setup.

## Make it yours

Set the organization name and upload a logo in Settings. Choose English, Traditional Chinese or Spanish as the allowed interface languages. Authored content keeps its original language.

Choose Microsoft Entra ID, Google Workspace, or local accounts with passwords and e-mail codes. Codes require working e-mail. Choose SMTP server, Microsoft 365 mailbox or Off for e-mail.

Switch optional features on or off under **Options** in Settings: video materials, Duplicate, AS/400 result files, what participants see during and after an exam, and the sign-in sheet layout. See [site options](docs/OPERATIONS.md#site-options).

Server-configured values show **Set by the server**. Use `BRAND` packs to change colors at build time; see [the brand guide](DESIGN.md#brand-packs).

![Organization settings](docs/screenshots/settings.png)
![Sign-in settings](docs/screenshots/settings-sign-in.png)

## Screens

[Courses](docs/screenshots/courses.png) · [Studio](docs/screenshots/studio.png) · [Sessions](docs/screenshots/sessions.png) · [Exam](docs/screenshots/exam.png) · [Insights](docs/screenshots/insights.png) · [Mobile](docs/screenshots/mobile.png)

## Documentation

| Guide | Use it to |
| --- | --- |
| [Getting started](docs/GETTING-STARTED.md) | Set up the first training workflow |
| [Deployment](docs/DEPLOYMENT.md) | Install, configure, back up and upgrade |
| [Operations](docs/OPERATIONS.md) | Manage people, courses, sessions, exams and reports |
| [Starter library](docs/course-library-sources.md) | Build and import 60 draft courses |
| [Integrations](docs/INTEGRATIONS.md) / [API](docs/SIMPLE-TRAINING-API.md) | Review source integration and API contracts |
| [Security](SECURITY.md) / [Design](DESIGN.md) | Review trust boundaries and brand packs |
| [Upstream audit](docs/UPSTREAM-AUDIT.md) | Check implemented features and remaining gaps |

## Development

Use Python 3.13 and Node.js 24:

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python scripts/pillow_backport.py
npm ci --prefix frontend
npm ci --prefix vendor/scormly
DEBUG=true .venv/bin/python backend/manage.py check
python3 scripts/check_upstream_audit.py
```

Linux builds need a C compiler and Python 3.13 headers for the verified Pillow patch. Docker builds include this step.

The [local development guide](docs/DEPLOYMENT.md#develop-locally) covers migrations and service startup. Checks include Django tests, both frontend builds, frontend unit tests and Studio tests. PostgreSQL is needed for concurrency checks; browser workflows need an isolated running test workspace.

## Status and limits

This is a single-organization workspace. Upstream feature parity is incomplete; the audit records the remaining work. Test sign-in, mail, restore and expected load in your deployment.

SCORM 1.2 and 2004 packages can contain multiple lessons. Supported 2004 sequences include prerequisites, chapter checkpoints, limited attempts, choice, backward navigation and retries. Review the [import limits](docs/INTEGRATIONS.md#scorm-navigation) before distribution. Full SCORM certification, cmi5 import, an xAPI LRS, webcam proctoring, file answers and OCR are outside this release.

## License

New code uses [BSD 3-Clause](LICENSE). Retained upstream source keeps its own license; see [Third-party notices](THIRD_PARTY_NOTICES.md).

[FOSSEE Yaksh](https://github.com/FOSSEE/online_test) provides the retained assessment source and migration foundation.

[Scormly](https://github.com/dmmat/Scormly) provides the integrated course editor and exported player.
