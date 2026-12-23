# Upstream integrations and migration

The [upstream feature audit](UPSTREAM-AUDIT.md) records the pinned source, active implementation, regression evidence and gaps for all four reference repositories. Full feature parity has not been achieved. The limitations below describe the current application; they do not remove the remaining workflows from the implementation plan.

## FOSSEE / online_test (Yaksh)

Source commit: `aa2b7e02a9d067a67bec75d430db3ceec0082afe`.

The repository retains Yaksh's source tree in `legacy/yaksh/`. The current model builds on question, quiz, question-paper, answer-paper and grading concepts, with optional course association and stable identities, attempt budgets and invitations. The archived Django 3.1 application and code-server are not started by the supported deployment; compatibility with all legacy APIs is not claimed.

Create a local `questions.json` from reviewed source data. For a synthetic example, save the following array outside the repository and pass its path to the command:

```json
[
  {
    "summary": "Security",
    "type": "mcq",
    "description": "What should you do with a suspicious email?",
    "points": 10,
    "testcase": [
      {"test_case_type": "mcqtestcase", "options": "Report it to IT", "correct": true},
      {"test_case_type": "mcqtestcase", "options": "Send your password", "correct": false}
    ]
  }
]
```

```bash
DEBUG=true .venv/bin/python backend/manage.py import_yaksh /tmp/questions.json \
  --owner training-admin --title 'Legacy question-bank review'
```

Yaksh's native YAML export can be converted to a JSON array with `list(yaml.safe_load_all(...))` in a controlled environment with PyYAML. Do not use unsafe YAML loading or execute legacy HookTestCase code. The adapter accepts `mcq`, `mcc`, `string`, `integer`, `float` and `arrange` with whole-number points, strips HTML display tags and validates all questions before creating the entire draft atomically. Unsupported types and fractional points fail the import. Attachments, users, courses and historical results require a separate mapped migration. Do not attach a legacy database directly to the new app.

String testcases preserve their `correct` text, including spaces, line breaks and literal angle brackets. Each requires an explicit `string_check` of `lower` or `exact`; missing/unsupported modes reject the import. Multiple alternatives may use different modes. See [text matching semantics](OPERATIONS.md#text-answer-matching). Example: `{"type":"string","description":"Release phrase","testcase":[{"correct":"Release\nReady","string_check":"exact"},{"correct":"Approved","string_check":"lower"}]}`.

Integer testcases provide alternative `correct` values. Float testcases provide a `correct` value and an individual `error_margin`; an absent or null margin becomes zero. Use strings to preserve exact decimal values through JSON conversion. The active numeric limits and grading rules are documented in [training operations](OPERATIONS.md#integer-numeric-and-ordering-questions).

```json
[
  {
    "type": "integer", "description": "Enter the batch count", "points": 5,
    "testcase": [{"correct": "42"}, {"correct": "43"}]
  },
  {
    "type": "float", "description": "Enter an allowed calibration value", "points": 10,
    "testcase": [
      {"correct": "12.5", "error_margin": "0.05"},
      {"correct": "-12.5", "error_margin": "0.01"}
    ]
  },
  {
    "type": "arrange", "description": "Order the safety procedure", "points": 10,
    "testcase": [{"options": "Maintain"}, {"options": "Isolate"}, {"options": "Verify"}],
    "correct_order": [1, 2, 0]
  }
]
```

Yaksh grades arrange answers by testcase ID order, but its native export omits those IDs and does not guarantee the testcase list order. An operator must review the original answer and add `correct_order` indexes referring to the supplied testcase array. The adapter refuses arrange records without that metadata. Review the resulting draft before publishing. Native YAML/ZIP round-trip and the remaining question evaluators are still incomplete.

## dhodges47 / SCORM-LearningManagementSystem

Source commit: `87a57d9702aa5d9f3befb22b55444d026ba3be51`.

The original `OutermostLMSV5.js` and MIT license remain in `vendor/scorm-reference/`. The modern runtime adapts its SCORM 1.2 `API` and SCORM 2004 `API_1484_11` initialize/get/set/commit/finish surface. Progress messages cross to the authenticated parent origin, which writes to Django. The old .NET Core 2.1/SQL Server application is not deployed.

The new integration adds ZIP path and expansion limits, signed launch tickets, package-scoped content cookies and an isolated content origin. Synchronous SCORM Commit accepts an in-memory buffer; the workspace reports a durable save only after server acknowledgement. Failure remains visible and sets a runtime general exception. Automatic commits run every 15 seconds.
### SCORM navigation

The four [workplace courses](../frontend/demo/README.md) are single-SCO SCORM 2004 packages. Each reports completion without setting a score or passing threshold. Optional practice interactions have zero weight. The demo platform checks the learner’s course completion before opening the separate exam. The exam and its grade stay outside the package. To reproduce the sequence in a self-hosted installation, [configure release after completion](OPERATIONS.md#regional-courses-and-exams) and use a separate paper.

The packages opt into a fresh attempt with `<adlcp:dataFromLMS>training:retry-on-completion</adlcp:dataFromLMS>` in the manifest item. The server applies this only after a normal exit with completed status. It starts the next attempt without the earlier practice answers and keeps session reports, elapsed time, learner preferences and instructor feedback. A suspended attempt resumes. Other packages and multi-activity sequences retain their existing launch policy. Third-party learning platforms control their own retake policies.

Upload a reviewed ZIP from the course editor and test it as an enrolled learner before publication. The runtime stores each SCO separately. For SCORM 2004, choices and jumps check the active attempt, completed prerequisites and permitted chapter exits on the server. A learner can revisit an unfinished lesson within a limited attempt when the package permits it. A mandatory retry takes precedence. A chapter checkpoint uses the selected activities’ aggregate results. A suspended attempt resumes without charging an extra start.

A bounded tree uses a root attempt limit of 1–999. Confirm that every checkpoint is reachable and each mapped prerequisite has an earlier writer. Unsupported controls and impossible checkpoints can prevent import. See [S21 and its test fixtures](UPSTREAM-AUDIT.md#s21) for the accepted profile. Studio can export cmi5 to an external system. This workspace does not host a cmi5 LRS.

## dmmat / Scormly

Source commit: `3853237dae8ff3e244d0b60cc11e698d677d8932`.

The audit covers 416 retained files in `vendor/scormly/`, built under `/studio/`, with integration changes recorded in the audit. `buildScormZip` and `PublishLms` send the selected SCORM 1.2 or 2004 package and editable project ZIP to a manageable course using the signed-in session and CSRF protection. Backups are restricted to the owning instructor/administrator, and older package files are retained. Source retention does not certify every block, storage backend or export workflow inside this LMS.

From **Training → Trainings**, choose **Edit content** to reopen a matching browser draft or the course's editable backup in **Training Content Studio**. The publish dialog keeps that course selected and preserves its package format. **Publish to course** uploads the package and editable backup; course visibility is a separate setting. Authors can also create a draft course from the publish dialog. Changing local projects clears the previous course association. **Download backup** / **Open backup** remain available for moving work between devices. This is not simultaneous collaborative editing or continuous server synchronization.

The platform and studio use the same English, Traditional Chinese and Spanish catalog. Existing upstream Ukrainian dictionaries are retained in source, while the language picker exposes the configured subset of English, Traditional Chinese and Spanish. Exported player text now includes Traditional Chinese, and automatic player language selection can use the LMS preference. Author-written content is preserved.

Scormly builds, upstream unit tests, locale coverage and browser checks for publication, isolated playback/save/resume in both SCORM versions, rich-text sanitation and language continuity run in CI. Imported/pasted HTML is sanitized before insertion into the authenticated editor; published packages use the isolated origin by default. See [trusted-content mode](../SECURITY.md#protect-content-and-identities) before changing that boundary. A separate audit check ensures feature evidence and retained-source inventories stay current; it is not a completeness certification.

## Visual references

[School-Management-Dashboard](https://github.com/MariemMagdi/School-Management-Dashboard/tree/d249f7d7d3bfac7a652d3f54f5ed19d7b9bfe248) informed the card, chart and table information structure. Its README claims MIT, but the referenced license file is absent at this revision; its code and images were not copied. The audit reviews its database, role pages, calendars, forms and actions, including incomplete writes and static charts. Current sessions, attendance and groups are implemented separately. The audit identifies remaining gaps for each upstream workflow.

The application uses shared brand packs and runtime organization identity. See [DESIGN.md](../DESIGN.md) for tokens, logo files and build settings.

After upload, **Make available to learners** explicitly releases a draft course
without leaving Studio. Existing enrollment approval rules remain in force.
**Assign training** opens the assignment form with that course selected; the
author still chooses recipients and submits. Content remains saved if the
visibility update fails, and the retry does not upload another package.
