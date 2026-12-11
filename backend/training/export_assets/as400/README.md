> RETIRED DOWNLOAD FORMAT: the application now serves a seven-column passed-only CSV
> for `format=ibmi`. This document and sibling templates describe the old ZIP only;
> do not apply them to the current download. See `docs/integrations/as400/README.md`.

# Exam export → IBM i integration

This package contains authorized exam catalogs, definition version metadata and
submitted results. The SQL/CL files are **templates for a new integration staging
library**. They have not been executed on IBM i. The requested matching policy is
employee ID first, e-mail fallback. The corporate target table layout, target
library, IBM i release and connection have not been supplied.
Downloading or validating this ZIP does not connect to IBM i or write business data.

## Download and contents

An active user with result access can download all exams they may report on, or
one exam: `GET /api/exam-exports/?format=ibmi[&exam=24]`. The normal CSV report uses
`format=csv`. The existing `/api/results/export/` keeps its filters and first eight
columns, appending only Exam ID, Exam version, Employee ID and Employee e-mail.
The new all/single-exam CSV uses the same twelve columns and includes submitted
results only. Unattempted exam catalogs remain in the IBM i ZIP.

The exact spreadsheet order is: Exam, Participant, Attempts, Status, Score,
Passed, Submitted at, Department, Exam ID, Exam version, Employee ID, Employee
e-mail. The existing Exam column keeps the current title; unknown historical
versions say `Unknown`, and missing employee IDs remain blank.

| File | Rows / staging table |
| --- | --- |
| `exam_catalog.csv` | Every result-authorized exam, including unpublished/unattempted exams / `TRNEXAM` |
| `training_catalog.csv` | Current trainings linked to those exams / `TRNCOURSE` |
| `exam_versions.csv` | Recorded exam version metadata, without questions or solutions / `TRNEXVER` |
| `training_versions.csv` | Recorded training version metadata / `TRNCRVER` |
| `exam_training.csv` | Current many-to-many associations / `TRNLINK` |
| `results.csv` | Submitted graded/pending attempts with an employee ID or explicit stored-email fallback / `TRNRESULT` |
| `identity_rejects.csv` | Submitted attempts without either key, or with a malformed employee ID / `TRNREJECT` |
| `withdrawn_results.csv` | Reopened attempts currently in progress, to invalidate prior results / `TRNWITHDR` |
| `manifest.json` | Schema version, permission scope, snapshot time, counts and SHA-256 checksums |
| `schema.json`, `staging.sql` | Exact column order, UTF-8 byte capacities and proposed Db2 tables |
| `import.cl`, `merge.sql` | Reviewed staging load and idempotent current-result merge templates |
| `source-schema.md` | PostgreSQL source tables and version semantics |
| `validate_package.py` | Local standard-library validation; optional safe extraction |

All CSVs have invariant English machine headers, UTF-8 **without BOM**, comma
separators, double-quoted fields, doubled embedded quotes and CRLF record endings.
Empty values represent unknown/not applicable. Human text control characters
(including embedded CR/LF/tab) become spaces in this machine format, guaranteeing
one physical line per record. Quoting preserves commas and Unicode. IDs are never
silently rewritten. The separate spreadsheet CSV preserves multiline text, adds a
UTF-8 BOM and prefixes formula-like cells with an apostrophe; do not import that
spreadsheet variant into IBM i. Machine CSV does not add formula-escaping
apostrophes; inspect it using the validator or a text editor, not a spreadsheet.

## Keys, scores and history

Freeze a unique deployment namespace **before the first target import**. The
`EXAM_EXPORT_SOURCE_SYSTEM` application setting accepts 1–32 lowercase ASCII
letters/digits/dots/underscores/hyphens, starting with a letter/digit; its generic
default is `training-system`. No environment setting was changed for this feature.
If this default is already unique in your target, explicitly record that choice.
Changing the namespace after import requires a planned target-key migration.

Use `(source_system, attempt_uuid)` as the result upsert key, and
`(source_system, source_exam_id)` as the exam key. `EXAM-000024` derives from exam
PK 24, and `TRN-000087` from course PK 87; titles and links may change without
changing these IDs. They are stable within the same deployed database namespace,
not across manual PK remapping or independent database merges. Employee IDs are
strings from `User.employee_id`; `000123` must remain `000123`. If that field is
missing, stored e-mail is supplied as the user's requested fallback. Results
explicitly carry `employee_email`, `identity_key_type` (`employee_id` or `email`)
and `identity_key`. This last field is the chosen business matching value, never
the private `Identity.key` capability field. `employee_id` stays blank for email
fallbacks; no corporate employee number is invented.

For an account, e-mail comes only from `User.email`. For an external participant,
it comes only from the attempt's bound invitation's `verification_email`, with
matching exam and identity. That address was assigned by the organizer or stored
after the general/training-link email verification flow; it is not a claim of
current employment. Addresses are never inferred from labels, usernames,
capability keys or challenge records. If both keys are absent, the record goes
to `identity_rejects.csv`; a malformed nonempty employee ID is also quarantined
instead of silently replaced with email. Resolve it using the attempt/source-user
IDs and re-export. The receiving owner must verify a unique authorized employee
match for email fallbacks, and reject ambiguous/unmatched/nonemployee addresses.

Scores are percentages from 0 to 100, currently rounded to two decimal places.
Only `status=graded` carries a final score/pass flag (`1` or `0`). Pending review
has empty score/pass/graded-time fields. New unsubmitted attempts are omitted.
A reopened prior submission is absent from results and appears as `withdrawn`:
the consumer must clear its prior score/pass status until resubmission. The UUID
stays the same across reopening and regrading. No answers or answer keys are
present in any exported file.

Catalog fields and exam-training links describe the current state. Known attempt
versions use their frozen title and the attempt's frozen pass threshold; a blank
version with `legacy_unknown` means the original definition cannot be established,
and its exported title is explicitly the current title. Never infer a historical
version from today's catalog. `baseline` means observed at the version's
`recorded_at_utc`, not authored then. A training's version metadata is not proof
of enrollment, attendance, completion or the content actually studied.

## Reviewed import procedure

1. Agree the employee-key mapping, source namespace, IBM i release, target CCSID,
   privileges, scheduling, rejection workflow and corporate target schema with its
   owner. The supplied `TRNIMPORT.TRNCURRENT` is an integration-owned current-state
   table; it is **not** the unprovided corporate HR table. Map to HR separately.
2. Retain the original ZIP in an access-controlled batch archive. Validate locally:

   ```sh
   python3 validate_package.py all-exams.zip --source-system training-system --extract reviewed-batch
   ```

   Run the trusted repository copy of this script with its adjacent `schema.json`,
   or review the bundled script first. Checksums detect damage; they are not a
   digital signature. Validation checks file/header sets, checksums, row counts,
   UTF-8 byte widths, duplicate keys, UUIDs, timestamps, scores, version references
   and row revisions. It never prints participant records. The destination must
   not exist; extracted files are private. A zero-row file still has a header.
3. Have the IBM i owner review and execute `staging.sql` once in an isolated
   library. Text columns are nullable staging values, with no silent truncation;
   title capacity is 800 UTF-8 bytes (200 characters × 4), employee-ID capacity
   256 bytes (64 × 4), and email/matching-key capacity 1016 bytes (254 × 4).
   Transfer the validated files to the reviewed IFS directory
   **without character conversion**. Set their existing UTF-8 bytes' CCSID tag to
   1208 using `CHGATR`; tagging does not transcode bytes. [IBM CHGATR documentation](https://www.ibm.com/docs/en/i/7.5.0?topic=ssw_ibm_i_75%2Fcl%2Fchgatr.html)
4. For each batch, clear all eight staging tables. Run the corresponding
   `import.cl` copy only when its manifest row count is greater than zero. Do not
   reuse old staging rows for an empty file. The template uses `CPYFRMIMPF`,
   `FROMCCSID(*FILE)`, CRLF, double-quote escaping, no blank trimming, removal of
   the header and `ERRLVL(0)`. `STMFCCSID` belongs to `CPYFRMSTMF`; it is not a
   `CPYFRMIMPF` parameter. Reconcile every staging count with the manifest and
   stop on any copy error. [IBM CPYFRMIMPF documentation](https://www.ibm.com/docs/en/i/7.5.0?topic=ssw_ibm_i_75%2Fcl%2Fcpyfrmimpf.html), [delimited-file rules](https://www.ibm.com/docs/en/i/7.5.0?topic=systems-notes-delimited-import-file-cpyfrmimpf-command)
5. Validate against the authoritative HR employee table **before** the corporate
   write. Training knows the stored key, not whether that employee ID or fallback
   email maps to one authorized target employee. Review fallback matches and
   identity rejects. If a rejected attempt UUID
   already exists in `TRNCURRENT`, stop and resolve/quarantine its previous
   employee mapping so an old pass is not retained after the source key was
   removed. The first query in `merge.sql` detects this condition; the template
   deliberately does not guess a replacement.
6. Run `merge.sql` preflight queries; do not continue if they return rows. Then
   perform both MERGEs in the site's reviewed commitment/journaling procedure,
   serializing batches per source. Duplicate UUIDs must never enter a MERGE.
   Compare the resulting counts by status and sample synthetic records first.
   The template uses Db2's matched-update/unmatched-insert semantics.
   [IBM MERGE documentation](https://www.ibm.com/docs/en/i/7.5.0?topic=statements-merge)

The normal PostgreSQL request uses one read-only REPEATABLE READ transaction and
takes its UTC snapshot timestamp from the database before reading catalogs or
results. `grading_revision` and `reopen_count` must never decrease on the target.
`row_revision` is a SHA-256 content token, **not an increasing counter**. The merge
requires a newer snapshot timestamp plus nondecreasing revisions, and advances
the timestamp even if the hash is unchanged. This prevents an older, changed
batch from overwriting a newer observed state. Exact batch replays are no-ops;
equal-time/different-content, stale and lower-revision events require review.

Snapshot time is not a durable global sequence. Clock corrections, independent
source clones or parallel/out-of-order import orchestration require operator
reconciliation. Process retained batches serially, retain an import receipt and
last accepted source watermark, and do not claim strict ordering from timestamps
alone. Catalog/link files are scoped snapshots, never deletion instructions: a
single-exam or instructor export cannot authorize deleting absent target records.

Local checks cover permission scoping, read-only behavior, multiline/formula
handling, Unicode, leading zeros, missing identities, pending/withdrawn/regraded
states, checksums, validation and duplicate keys. **IBM i execution,
corporate employee-key matching and direct HR imports remain unverified** until
the receiving system's owner supplies and tests that interface.
