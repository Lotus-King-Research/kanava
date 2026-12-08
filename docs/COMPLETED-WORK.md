# Imported and completed work

A **completed work** is a translation finished outside Kanava, delivered as a package from its Git repository. Kanava imports it as a native project whose English stays exactly as delivered, then can take that English to accepted text without changing a character. Nothing here translates, reviews or marks anything Ready. Status of the owner's four books (Blazing Lamp, Tashi, Pearls and Dra Thal Gyur) is tracked in [#24](https://github.com/Lotus-King-Research/kanava/issues/24).

## Import a package

In the app: **New project → Completed work**, choose the package file, inspect it, import. Agents and the API use the same operations:

| Operation | API | CLI |
| --- | --- | --- |
| Inspect extraction and inventory; no writes | `POST /api/completed-packages/inspect` | `kanava agent completed-inspect --input package.json` |
| Validate bytes, mapping, content and dependencies; no writes | `POST /api/completed-packages/validate` | `kanava agent completed-validate --input package.json` |
| Atomic import | `POST /api/completed-packages/import` with `{operation_id, package}` | `kanava agent completed-import --input package.json --operation-id ID` |
| Native identities and provenance mapping | `GET /api/completed-packages/{package_id}` | `api-get` |
| The exact original package as portable JSON | `GET /api/completed-packages/{package_id}/export` | `kanava agent completed-export PACKAGE_ID --output FILE`; in the app, Processing → Imported English → Download the imported package |
| A retained original file or asset | `GET /api/completed-packages/{package_id}/files/{path}` | `api-get` |

`/openapi.json` and `schemas/CompletedPackage.json` describe the strict input. A package is at most 64 MiB. No filesystem path is accepted for backend input or retrieval, and an unrelated library cannot read another library's package IDs.

**Building a package.** `scripts/build_blazing_package.py` (Blazing Lamp) and `scripts/build_series_packages.py` (Tashi, Pearls and Dra Thal Gyur) read pinned commits of the source and policy repositories with `git show` and `ls-tree` only, and never open a library. The package's `adapter` names its mapping: `blazing-v1` (the default, omitted from serialization so existing package identities hold), `tashi-v1`, `pearls-v1` or `root-v1`. Each requires its exact reviewed commits. `scripts/prove_completed_package.py` and `scripts/prove_series_packages.py` reproduce an isolated API-only import, export, backup and restore proof.

## What an import creates

- **One project** with the source as native passages and **one English draft edition**, its passages holding the delivered English as durable drafts with import provenance: no accepted revision, no fine alignment, zero jobs, no Ready.
- **Three identities, kept apart.** Original files keep their exact bytes, path and SHA-256. Extracted payloads (source projection and English with its emphasis and note calls turned into native marks and attachments) have their own hashes. Ordered external pair IDs map explicitly to native passages, and external note IDs to native notes that may attach to several passages.
- **Typed source objects.** Passages can carry `source_content`: original pair ID, roles, chapter or part, a preceding wrapper heading, and hash-bound assets, of kind `text`, `image`, `empty`, `metadata` or `graphic`. Image-only source text is exactly empty, and only explicit nontext objects may have empty source. The editor and Reader show original IDs, roles and wrapper headings; image objects display inline.
- **Notes** keep their full original record and exact content, with editable `body` and `body_marks`, original status and import actor. Reviewed dispositions become completed notes; open flags stay open. Delivered external reviews are evidence, never native AI approval.
- **Policy.** The shared glossary, standard and operating context become one reusable global collection addressed by its source revision and file hashes, selected only by the projects that choose it (`selected_only`); optional local context files become a separate project policy. A changed shared collection conflicts rather than silently replacing the old one.

Assets are served through authenticated library routes and checked against their hashes; only signature-identified PNG, JPEG, GIF and WebP render, and HTML, SVG and other files download as attachments. Draft publication can use the imported English and notes at once, with essential figures embedded; Final publication needs accepted, Ready passages.

## Retry, edits, export and backups

An operation ID binds to the canonical manifest and every file hash: repeating it with changed input fails, a different operation ID for the identical package returns the existing mapping, and a different package for the same pinned work fails rather than creating a second book. Validation failures write nothing; the import is one transaction.

After import, the existing guarded draft operations edit the English. **Export returns the original package**, never later edits; current drafts, notes, policies, appearance and history travel in native backups ([OPERATIONS.md](OPERATIONS.md#backups)), whose audit also revalidates the package's dependencies, baselines, mapping and note identities. A revised paired-text export does not exist.

The CLI publishes the completed export atomically to a new file. If writing is interrupted before publication, retry at the same path.

Supported structures are the paired-text and golden-object contracts of the four adapters. Nested markup, unmapped links, embedded HTML, footnote definitions and other unknown or lossy structures are rejected explicitly; source text is never replaced to make an import fit.

## Accept imported English without changing it

Ready needs an accepted revision, and AI review and policy checks read accepted revisions, so imported drafts would stay drafts forever. One operation takes an imported edition to accepted text: words (local tokenization), phonetics (deterministic; a conflicting exception is recorded, not blocking), word alignment by the model catalogue's `alignment` role in batches, then commits of every unchanged draft whose mapping validates. A draft someone changed after import is never sent to the model and is listed as changed.

| | API | CLI |
| --- | --- | --- |
| What the edition still needs; no writes | `GET /api/editions/{edition_id}/imported-acceptance` | `kanava agent imported-status EDITION_ID` |
| Start one durable run | `POST /api/editions/{edition_id}/imported-acceptance` (`ImportedAcceptanceStart`) | `kanava agent imported-accept EDITION_ID --operation-id ID [--batch-size 1–40] [--parallel 1–4]` |

With [word matching](TRANSLATION-WORKFLOW.md#word-matching) switched off, the same operation asks no model: after words and phonetics it accepts every unchanged draft as it stands, without word links, in one pass (the action then reads **Accept imported English**).

In the app: Processing → **Imported English** → **Align and accept imported English**. Each accepted revision is committed as agent work, with lineage naming the package, the unchanged English and the alignment's model evidence, `ai_review: not performed` and `human_ready: false`. The run queues no AI review, even with Auto-review on; Ready becomes possible for a person on each accepted passage. [IMPORTED-ACCEPTANCE.md](IMPORTED-ACCEPTANCE.md) is the operation's full reference: bounded requests, provenance and verification.

Imported English is never retranslated by any translation run. A source correction carries imported working drafts into the new edition as drafts ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#source-corrections-keep-unchanged-english)).

## History

The original Blazing Lamp migration contract, the three additional packages and their 5 October 2026 verification are recorded in [history/COMPLETED-PACKAGES.md](https://github.com/Lotus-King-Research/kanava/blob/c348e3c06b2e07d3f0ec040699b29e22c74ca2fc/docs/history/COMPLETED-PACKAGES.md); the local acceptance runs on the four packages in [history/evidence/imported-acceptance-20261204.md](https://github.com/Lotus-King-Research/kanava/blob/c348e3c06b2e07d3f0ec040699b29e22c74ca2fc/docs/history/evidence/imported-acceptance-20261204.md).
