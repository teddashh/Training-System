# Integrated sources

The [source inventory](docs/audit/upstream-features.json) pins the revisions. The [generated audit](docs/UPSTREAM-AUDIT.md) records coverage, exclusions and outstanding parity work. The source refresh on 2026-12-22 kept the existing roles of all four repositories.

| Source | Revision | Role in this build |
| --- | --- | --- |
| [Yaksh](https://github.com/FOSSEE/online_test/tree/aa2b7e02a9d067a67bec75d430db3ceec0082afe) | `aa2b7e02` | Assessment reference archive updated by 34 commits. Inventory includes 157 route declarations. The archived runner stays outside the active API. |
| [Scormly](https://github.com/dmmat/Scormly/tree/3853237dae8ff3e244d0b60cc11e698d677d8932) | `3853237d` | Studio updated by 42 commits. The inventory covers 416 retained files and 33 block types. |
| [SCORM LMS](https://github.com/dhodges47/SCORM-LearningManagementSystem/tree/87a57d9702aa5d9f3befb22b55444d026ba3be51) | `87a57d97` | Runtime reference, unchanged |
| [School dashboard](https://github.com/MariemMagdi/School-Management-Dashboard/tree/d249f7d7d3bfac7a652d3f54f5ed19d7b9bfe248) | `d249f7d7` | Workflow reference, unchanged |

In Studio, organize lessons into units, insert a Cards block and preview at different device sizes. **Content options → Projects… → Create content** starts a new project with the publication destination cleared. Select a course before publishing. The editor streams ZIP exports and supports SCORM 1.2, SCORM 2004 and cmi5 export. The player accepts [multi-SCO packages and a bounded SCORM 2004 sequencing profile](docs/INTEGRATIONS.md#scorm-navigation). See [operations](docs/OPERATIONS.md) for publication and access controls.

Run `python3 scripts/check_upstream_audit.py` to check the inventory, evidence links and file hashes. With the pinned reference checkouts available, add `--upstream-root /path/to/checkouts`. A passing inventory check does not certify every reference workflow.

## Version history measurement

The history query reads only the fields shown in the list. The full snapshots remain available for individual versions. On a local SQLite database, 400 versions each held a 10,000-character text field. Every seventh version had no actor. The old and new queries ran in alternating order for five warm-up pairs and 31 measured pairs. Each result matched the reference order, names and missing actors.

| Operation | Previous median | Current median |
| --- | ---: | ---: |
| List 400 versions | 45.961 ms | 16.158 ms |

The median fell by 64.8% in this fixture. This measures one metadata query and Python processing. Network latency and other workspace operations are outside the measurement.

## Training workloads

Local measurements compare the same inputs before and after each change. The two versions ran in alternating order. These results describe the test fixtures, not a service target.

| Operation | Previous median | Current median | Method |
| --- | ---: | ---: | --- |
| Reimport 12 existing courses | 5.631 ms | 0.458 ms | SQLite, five warm-up pairs and 31 measured pairs. Identical results, 12 reads reduced to one, zero writes. |
| Start 501 exams concurrently | 29.530 s | 16.719 s | PostgreSQL 17, HTTP, 12 WSGI workers. One warm-up pair and three measured pairs with equivalent attempt budgets. Median of the three p95 values fell from 63.6752 to 33.3976 s. |
| Load 20 rows from a 200-activity SCORM launch report | 23.102 ms | 7.068 ms | PostgreSQL 17, 200 launches. Five warm-up pairs and 20 measured pairs of three calls. Responses matched. |

## Pillow build

Linux builds use the [upstream ImageMath correction](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08) for Pillow 13.0.0. The build checks the source archive and patched C file, then tests the replacement in an isolated process before installing it. A version-only scanner still sees 13.0.0. The CI audit checks every pin and requires a review when a fixed release appears.
