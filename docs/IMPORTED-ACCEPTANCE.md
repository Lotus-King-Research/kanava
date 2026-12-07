# Imported English: align and accept without changing it

A completed-package import ([COMPLETED-WORK.md](COMPLETED-WORK.md)) keeps each book's reviewed English as uncommitted drafts: no word grouping, no phonetics, no fine alignment and no accepted head. Every passage is therefore a draft forever. Ready needs an accepted head, so no passage can be marked Ready and Final publication is impossible. AI review and policy checks also read accepted heads.

This operation takes an imported English edition to accepted text without changing a character of the English:

1. **Words.** Tokenize the fixed source of every passage (the existing local word grouping).
2. **Phonetics.** Generate deterministic phonetics for every passage. A conflicting phonetic exception is recorded on the run and never blocks acceptance.
3. **Alignment.** Ask the model catalogue's `alignment` role to map each unchanged imported draft to its source words, several passages per call.
4. **Acceptance.** Commit every imported draft whose mapping validates. A passage whose mapping cannot validate stays a draft, listed with its reason.

## Without word matching

When the project's owner has switched **word matching** off ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#word-matching)), the same operation asks no model. After the local words and phonetics, it commits every unchanged imported draft as it stands, without word links, in one pass: minutes for a whole book, at no model cost. The action reads **Accept imported English**, and the section says no AI is used. Each revision's lineage is an `imported_english_acceptance` record: the same package, source commit, pair ID, baseline and payload hash as below, `word_matching: off`, and no alignment. Switching word matching off during a run makes the rest of that run accept without model calls.

## Supported operation

| | API | CLI |
| --- | --- | --- |
| What an imported edition still needs; no writes | `GET /api/editions/{edition_id}/imported-acceptance` | `kanava agent imported-status EDITION_ID` |
| Start one durable run | `POST /api/editions/{edition_id}/imported-acceptance` with `ImportedAcceptanceStart` `{operation_id, batch_size?, parallel?}` | `kanava agent imported-accept EDITION_ID --operation-id ID [--batch-size 1–40] [--parallel 1–4]` |
| Pause, resume, retry or cancel | `POST /api/jobs/{job_id}/control` | `kanava agent control JOB_ID ACTION` |

In the app, **Processing** shows an **Imported English** section for each imported edition: accepted, waiting, needing attention and changed passages, and one action, **Align and accept imported English**, which calls the same operation. The run appears under Runs as an Alignment run with the usual pause, resume and cancel. The passage conversation and History name the import as the source of the wording.

The run is one `alignment` job owned by the pipeline worker. It reuses the existing per-passage alignment machinery: [`realignment.py`](../kanava/realignment.py) queues one retained mapping request per passage (the run owns it, so no per-passage job is added) and checks each answer against its retained execution, request and fixed token occurrences exactly as for an editor's request. [`batch_processing.py`](../kanava/batch_processing.py) sends several passages in one call, binds each answer back to its own request, and retries a passage it could not settle on its own with the batch diagnostics. Completed calls are retained: a paused, interrupted or retried run resumes from saved progress without repeating them. The run yields to queued research and thread replies.

Only drafts that still hold exactly the imported English and marks qualify. A draft an editor changed after import, even during a run, is never sent to the model: it is left for the editor and listed as changed. Passages that failed in the last run are listed with their reason and retried by the next run (**Retry the passages that need attention**). A run that leaves any draft ends at *some passages left as drafts*, never *imported English accepted*. While a run owns an edition, tokenization does not queue per-passage alignment jobs for it.

### Bounded requests

An editor's per-passage alignment request sends the whole source. A whole book cannot: Dra Thal Gyur's source (468 KB) and shared policy (321 KB) together exceed the model's context. A bulk run therefore sends each passage's `source_window`, the exact source passages around it (two on each side), with the complete retained glossary and guidelines, and says so in the instructions. A split batch or a single-passage repair keeps each passage's own window. A batch whose exact prompt would not fit the alignment model's context, by the CLI's own budget rule (which can use the model's extended window), is split before it is sent. A run resumed from requests retained before per-passage windows existed (before 4 December 2026) keeps the batch-wide window those requests were made with, so its calls can carry more than five passages of source.

## Provenance

Each accepted revision is committed by an agent (`origin: agent`, change actor `agent`), never as `ai` and never with a translation request or attempt. Its lineage is an `imported_english_alignment` record that names:

- the English as the imported package text, unchanged, with the package ID, package SHA-256, source commit, original pair ID, the import baseline and the payload hash;
- the alignment as the named model's: request, retained result, execution (and its batch execution), transport, model and reasoning;
- the run, its operation and who started it;
- `ai_review: not performed`, `human_ready: false`, and the delivered external review as evidence only.

The imported draft stays reachable through draft ancestry. The original package export is unchanged. Delivered external review evidence and imported notes keep their original attribution.

The run never marks Ready (an agent cannot) and queues no AI review, even when the project's Auto-review is on. Running AI review afterwards is a separate decision. Ready becomes possible for a human on every accepted passage, with the usual acknowledgement of open findings.

## Imported English is never retranslated

A translation run never translates an imported edition, however it is started: **Translate untranslated passages** (hidden when every edition is imported), `POST /api/projects/{id}/process` (refused with `IMPORTED_ENGLISH` when only imported editions are requested; otherwise imported editions are dropped and `pipeline.imported_english_kept` is recorded on the project), a retry from Processing or Auto-translate. The worker drops imported editions from any queued run before translation and records `pipeline.imported_english_kept`. Passages left as drafts therefore stay exactly as imported.

## Verification

- `tests/test_imported_acceptance.py`: byte-identical commits with marks and truthful provenance; batching, single-passage repair and a listed reason for a mapping that cannot validate; a later run retrying only what waits; changed drafts left alone; translation never retranslating imported English; tokenization outside a run still queueing per-passage alignment; start rules, idempotency and the CLI adapter; pause and resume reusing retained calls. Model responses there are structural fixtures, not live alignment.
- `tests/browser/imported-acceptance.spec.ts`: the Processing section, the start action, progress, completion, the hidden Translate action and the conversation's attribution.
- [`scripts/prove_imported_acceptance.py`](../scripts/prove_imported_acceptance.py): browser-free before/after evidence through the local API only.
- Live runs on the four owner packages in an isolated local library: [evidence](https://github.com/Lotus-King-Research/kanava/blob/c348e3c06b2e07d3f0ec040699b29e22c74ca2fc/docs/history/evidence/imported-acceptance-20261204.md).
