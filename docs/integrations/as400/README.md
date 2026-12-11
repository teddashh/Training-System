# Passed only for AS/400

The AS/400 download in **Exams → Export all exams** and each exam's
**Export exam** now returns a seven-column passed-only CSV. It replaces the old
IBM i ZIP entirely. The regular twelve-column **CSV report** is unchanged.

`GET /api/exam-exports/?format=ibmi[&exam=<numeric exam PK>]`
returns `all-exams-passed-as400.csv` or `exam-<PK>-passed-as400.csv` with
`Content-Type: text/csv; charset=utf-8`. Existing automation expecting a ZIP from
`format=ibmi` must change to this CSV contract; there is no ZIP download option.

## Exact file contract

| Position | Column | Meaning |
| --- | --- | --- |
| 1 | Exam | Current exam title |
| 2 | Participant | Participant label; never an employee key |
| 3 | Passed | Literal `True` in every data row |
| 4 | Department | Account department, or `External participant` |
| 5 | Exam ID | Stable `EXAM-` code from the source exam ID |
| 6 | Employee ID | Primary employee matching key; textual, preserve leading zeros |
| 7 | Employee e-mail | Stored account/matching guest-invitation email; fallback if no employee ID |

Headers are invariant English. Encoding is UTF-8 **without BOM**, comma-separated,
CRLF, every field double quoted and embedded quotes doubled. Display-text control
characters become spaces so each row occupies one physical line. Authoritative
IDs are not trimmed or formula-escaped. This machine file is for a reviewed
AS/400 importer; use the regular CSV report for spreadsheet viewing. Do not apply
old ZIP staging templates or their `passed=1` assumption to this file.

Only submitted `graded` attempts whose **current** `passed=True` qualify. Pending,
failed, unsubmitted and reopened in-progress attempts are excluded. Group by
exam plus Employee ID; if absent, group by case-insensitive stored email. Keep the
latest passing submission, not the latest failed attempt. A newer failed attempt
does not erase another still-graded pass. Different exams remain separate rows.
An export without qualifying passes contains exactly the seven headers, no data.

Missing/invalid employee identities, overlap between an email-only identity and
an ID-backed identity in the same exam, or conflicting equally recent passing
rows stop the download with an actionable error. No silent partial file is sent.
Use the regular CSV report to resolve identities before retrying; no names or
capabilities are guessed. The receiver must verify a unique HR match for email
fallbacks. Download permissions remain the existing **results** scope.

Each request uses a read-only PostgreSQL repeatable-read snapshot. Response
headers `X-Exported-At` and `X-Export-Row-Count` provide batch metadata without
adding business columns. Downloads do not connect to or write to AS/400.

This seven-column summary has no attempt UUID, version, date, score or withdrawal
feed. It is not an automatic replication, certification or revocation feed.
No absent row or zero-row file authorizes deleting a prior HR record. Target
library/table, employee mapping, duplicate handling and correction policy belong
to the receiving integration. No production target schema has been identified.

## Source reference and retired format

[Source PostgreSQL schema](../../../backend/training/export_assets/as400/source-schema.md)
remains a useful application reference. Files under
`backend/training/export_assets/as400/` describe the **retired ZIP format** and are
retained only as historical references. They are no longer bundled or served by
this endpoint; their schemas/import scripts do not describe this seven-column CSV.
