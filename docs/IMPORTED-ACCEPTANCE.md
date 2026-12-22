# Imported English: accept without changing it

A completed-package import ([COMPLETED-WORK.md](COMPLETED-WORK.md)) keeps each book's reviewed English as uncommitted drafts: no word grouping, no phonetics and no accepted head. Every passage is therefore a draft forever. Ready needs an accepted head, so no passage can be marked Ready and Final publication is impossible. AI review and policy checks also read accepted heads.

This operation takes an imported English edition to accepted text without changing a character of the English, and without any model call:

1. **Words.** Tokenize the fixed source of every passage (the existing local word grouping).
2. **Phonetics.** Generate deterministic phonetics for every passage. A conflicting phonetic exception is recorded on the run and never blocks acceptance.
3. **Acceptance.** Commit every unchanged imported draft as it stands.

A whole book takes minutes and costs no model tokens.

## Supported operation

| | API | CLI |
| --- | --- | --- |
| What an imported edition still needs; no writes | `GET /api/editions/{edition_id}/imported-acceptance` | `kanava agent imported-status EDITION_ID` |
| Start one durable run | `POST /api/editions/{edition_id}/imported-acceptance` with `ImportedAcceptanceStart` `{operation_id}` | `kanava agent imported-accept EDITION_ID --operation-id ID` |
| Pause, resume, retry or cancel | `POST /api/jobs/{job_id}/control` | `kanava agent control JOB_ID ACTION` |

In the app, **Processing** shows an **Imported English** section for each imported edition: accepted, waiting and changed passages, and one action, **Accept imported English** (**Accept the remaining passages** once some are accepted), which calls the same operation. The run appears under Runs as **Imported English**, with the usual pause, resume and cancel. The passage conversation and History name the import as the source of the wording.

The run is one job owned by the pipeline worker, queued under the kind `alignment` with an `imported_acceptance` payload; its summary carries `imported: true`. A paused, interrupted or retried run resumes where it stopped: words, phonetics and passages already accepted are not repeated.

Only drafts that still hold exactly the imported English and marks qualify. A draft an editor changed after import, even during a run, is left for the editor and listed as changed. A run that leaves any draft ends at *some passages left as drafts*, never *imported English accepted*.

## Provenance

Each accepted revision is committed by an agent (`origin: agent`, change actor `agent`), never as `ai` and never with a translation request or attempt. Its lineage is an `imported_english_acceptance` record that names:

- the English as the imported package text, unchanged, with the package ID, package SHA-256, source commit, original pair ID, the import baseline and the payload hash;
- the run, its operation and who started it;
- `ai_review: not performed`, `human_ready: false`, and the delivered external review as evidence only.

Revisions accepted by an earlier run that linked words keep their `imported_english_alignment` lineage, and read the same way in History.

The imported draft stays reachable through draft ancestry. The original package export is unchanged. Delivered external review evidence and imported notes keep their original attribution.

The run never marks Ready (an agent cannot) and queues no AI review, even when the project's Auto-review is on. Running AI review afterwards is a separate decision. Ready becomes possible for a human on every accepted passage, with the usual acknowledgement of open findings.

## Imported English is never retranslated

A translation run never translates an imported edition, however it is started: **Translate untranslated passages** (hidden when every edition is imported), `POST /api/projects/{id}/process` (refused with `IMPORTED_ENGLISH` when only imported editions are requested; otherwise imported editions are dropped and `pipeline.imported_english_kept` is recorded on the project), a retry from Processing or Auto-translate. The worker drops imported editions from any queued run before translation and records `pipeline.imported_english_kept`. Passages left as drafts therefore stay exactly as imported.

## Verification

- `tests/test_imported_acceptance.py`: byte-identical commits with marks and truthful provenance, with no model call; changed drafts left alone, before and during a run; translation never retranslating imported English; start rules, idempotency and the CLI adapter; pause and resume; a shared editor reading the status while only the owner starts a run.
- `tests/browser/imported-acceptance.spec.ts`: the Processing section, the start action, progress, completion, the hidden Translate action, the conversation's attribution and an edit accepted at Ready afterwards.
- [`scripts/prove_imported_acceptance.py`](../scripts/prove_imported_acceptance.py): browser-free before/after evidence through the local API only.
