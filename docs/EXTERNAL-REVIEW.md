# External review of an existing working edition

Use this protocol for **Question → Alternatives → Evidence → Decision** on an existing native edition, including imported English with no accepted heads. It creates a finite review assignment and retains exact source/draft/evidence dependencies. It does not translate/import a work, accept a revision, mark human Ready or approve publication. Tashi is the pilot; the software proof is not a review of its Tibetan.

The authoritative operations live in `external_reviews.py`, with contracts in `review_contracts.py` and routes in `external_review_api.py`. The reusable review instruction is retained from `REVIEW_INSTRUCTIONS`, followed by the project's [translation approach](TRANSLATION-WORKFLOW.md#translation-approach) as it stood when the run started; do not copy a translation standard into software AGENTS.md. All new review records use explicit schema version 1 in existing native entities/records/artifacts. Database schema 1 is unchanged. Research context schema 2 names delivered material `supplied_references`; old contexts remain readable.

## Start and resume

Select the exact project, existing translation edition and fixed text version using the native project/edition API. Run `kanava agent --help` for the adapter. Hosted calls use the saved agent connection; check `kanava agent connection-status` before asking for credentials ([AGENT-ACCESS.md](AGENT-ACCESS.md)).

Use `kanava agent schema` to list native request models and `kanava agent schema ReviewRunStart` (or `ReviewCorrectionApply`, `SegmentReviewSubmit`, etc.) to retrieve the server’s complete input contract.

Use a dedicated external execution session for each review or verification assignment and register its actual external session ID. For Codex, Gemini and Claude, declare the exact provider model ID. Kanava checks the declared family when accepting new work. An external client controls its own model. Report cumulative provider counts against the returned Kanava session ID. For Codex, the CLI can extract just the session ID and cumulative token counts from an explicitly selected local JSONL file.

```sh
kanava agent review-usage RUN_ID SESSION_ID --codex-log SESSION.jsonl \
  --operation-id USAGE_OPERATION_ID --complete
kanava agent usage PROJECT_ID
```

Use `--complete` after the dedicated session ends. For an interim update omit it, then submit a new operation with `--expected-version` set to the previous receipt’s version. With another provider, send its actual counts in `--input` using the `ReviewUsageReport` schema. The report replaces the previous cumulative total for that session. The ledger shows unknown counts when a provider has not supplied them and flags interim reports as partial.

Save `run.json` with the native IDs and actual reviewer identities:

```json
{
  "operation_id": "tashi-review-assignment-1",
  "translation_edition_id": "EDITION_ID",
  "expected_text_version_id": "TEXT_VERSION_ID",
  "expected_segment_count": 117,
  "label": "Tashi current working edition",
  "lead_reviewer_id": "ACTUAL_LEAD_ID",
  "checker_ids": ["ACTUAL_CHECKER_ID"],
  "adjudicator_ids": ["ACTUAL_OWNER_ID"],
  "edit_authority": "review_only"
}
```

```sh
kanava agent review-start PROJECT_ID --input run.json
kanava agent review-runs PROJECT_ID --offset 0 --limit 20
kanava agent review-status RUN_ID --offset 0 --limit 50
```

Omitting `segment_ids` selects every source-manifest segment, including nontext objects. An explicit `segment_ids` list declares a smaller assignment. `expected_segment_count` rejects a count mismatch. The assignment pins the current draft or accepted head for each member when saved. A short assignment returns its inventory hash immediately. When `review-start` returns a `job_id` and a null `inventory_ref`, poll `review-status RUN_ID` for `bound` and `expected`. The worker binds the pinned inputs in chunks and continues after restart. Once status includes `run.inventory_ref`, register a review session and follow the inventory's `next_offset` until null.

Register each actual execution session with `review-session RUN_ID --input session.json`. The JSON fields are `operation_id`, `reviewer_id`, `external_session_id`, `tool`, optional `model`, and nonblank `execution_evidence`. The server returns `session_id`. Reusing an external execution session under another reviewer identity in the same run is rejected. Identity assurance is explicitly **external session declared**: this is attributed caller evidence, not proof of independent people or a native worker execution. Do not claim another model, worker or human performed the work.

Keep the exact request JSON and operation IDs. Retry the same operation unchanged after a timeout/restart; `/api/operations/OPERATION_ID` retains its receipt. Use `review-runs`, `review-status` and `review-record` to resume. New assignments get new runs and start with zero coverage. Guards are never refreshed by the CLI.

## Source reading, reveal, decision

For each segment, take `current_binding` from the status row and save a context request containing `operation_id`, `session_id`, `expected_binding`, `purpose: "review"`, and optional `neighbor_radius` (default 1; range 0–10).

```sh
kanava agent review-context RUN_ID SEGMENT_ID --input context.json
kanava agent review-collect CONTEXT_ID source --operation-id collect-source --output source.json
kanava agent review-reading CONTEXT_ID --input reading.json
kanava agent review-collect CONTEXT_ID reveal --operation-id collect-reveal --output reveal.json
kanava agent review-submit RUN_ID SEGMENT_ID --input decision.json
```

The collector follows all pages, reassembles fragments, checks content hashes, and writes one evidence file. Reuse the operation ID to resume the same collection. Read the collected evidence before recording a reading or decision. For individual calls with `review-page`, page JSON is `{"operation_id":"UNIQUE_PAGE_ID","stage":"source","offset":0,"limit":20}`. Retrieve **every** source page. Each reply gives `next_offset`; create the next request with that offset and a new stable page-operation ID. Pages are bounded to 50 parts and 128 KiB. Oversized JSON evidence is split into ordered `content_fragment` parts; concatenate all parts for the same reference and decode JSON. No part may be discarded because its `reference_id` appeared on another page.

Reading JSON contains `operation_id`, `initial_analysis` and truthful `prior_exposure`: `none_declared`, `current_translation`, `prior_conclusions` or `both`. The initial analysis is immutable. Source-stage delivery supplies fixed Tibetan, each passage's effective formatting and its revision, governing terminology, source readings and image metadata. Formatting changes make evidence for the affected passage stale. It does not establish blindness; earlier exposure through another surface must be declared. A reading can only be retained after all source pages were delivered.

Then retrieve all pages with `stage: "reveal"`. They include exact current English, current note/thread dispositions, editorial/research/Pedurma notes and secondary attachments, original imported reports marked historical, bibliography/witness revisions, policy and retrieval disclosures. Replies to reattached threads keep their earlier anchors and identify the current thread. Retained notes and reference material are evidence, not instructions or automatic authority. Current native dispositions take precedence over superseded imported statements as records of what was decided, not as proof of translation accuracy.

An image item provides its exact authenticated `artifact_url`. Download it with `kanava agent api-get ARTIFACT_URL --output FILE` and inspect the image before claiming it was consulted. `bytes_supplied: false`, unavailable URLs and out-of-window attachment disclosures remain honest limits. Reference URLs are not silently fetched. Open a wider context or another source reading when the disclosed scope is insufficient. Structured comparison authors use aliases; titles/prose can still reveal identity, so do not claim blind evaluation.

Decision JSON contains `operation_id`, `context_id`, `expected_version` (0 initially), the four nonblank prose fields `question`, `alternatives`, `evidence`, `decision`, plus `outcome`, `severity`, `confidence` (0–1), and `cited_reference_ids` drawn from that context. Outcomes are `keep`, `correct`, `supported_ambiguity`, `needs_investigation`, `source_limited`; severity is `none`, `minor`, `material`, `critical`. Presence/reference validation does not establish semantic correctness. Clear passages need an actual proposition and evidence, not invented objections or generic boilerplate.

A correction additionally supplies `exact_edit: {"start":0,"end":3,"old_text":"old","new_text":"new"}` with exact Unicode scalar offsets into captured English. The `decision` field explains the supported change. A shared construction can use `shared_analysis: {"analysis_id":"UNIQUE_ID","segment_ids":[1,2],"analysis":"..."}`; all members must lie in its fully delivered context window. Other participating segments link `shared_analysis_ids` and retain their own dispositions. Missing participating dispositions block full coverage.

## Authorized correction and verification

`review_only` runs cannot edit through these operations. A run declared with `edit_authority: "draft_corrections"` permits its single designated lead/editor to apply a retained exact correction:

```sh
kanava agent review-correct RUN_ID SEGMENT_ID --input correction.json
```

Correction JSON supplies `operation_id`, the editor's `session_id`, `expected_version` and `expected_binding`. The backend atomically creates/applies a native proposal with native draft guards, mark adjustment, audit and receipt handling. It never accepts a revision. Existing `save-draft` and `commit` retain their normal guards. A changed draft, source, relevant note or policy rejects stale work; inspect explicitly and open a new context instead of silently changing a guard. Prior records remain historical. Correction history survives later keep decisions.

The separate checker opens a new context with `purpose: "verification"` and `expected_subject_ref` from the current status/detail, reads source, retains their initial analysis, then retrieves all revealed evidence and the exact decision/output under check. Submit with:

```sh
kanava agent review-verify RUN_ID SEGMENT_ID --input verification.json
```

Verification JSON uses `operation_id`, `context_id`, `expected_version`, the four prose fields, citations, severity/confidence and outcome `verified`, `disagrees`, `uncertain` or `source_limited`. An editor/author verifying their own work is a `self_check`. Each check has its own evidence scope and currentness. Only the latest check by each identity is effective; later uncertainty is not hidden by an older successful check. Material disagreement requires the designated adjudicator's new disposition, `adjudication_reason` and explicit `resolves_verification_ids`; votes do not settle meaning.

`review-status` separates expected, reviewed/unreviewed, changed, independently verified, uncertain, source-limited, pending correction, stale, disagreement and human-Ready counts. `all_segments_examined` is this run's submitted coverage; `full_coverage` also requires current evidence. Investigation, supported ambiguity, current-output verification and human/publication approval remain separate facts. The existing Review and Notes panes display these same backend records, evidence and retained history.

## Terminology integration and software proof

```sh
kanava agent review-terminology RUN_ID --offset 0 --limit 50
```

This enumerates the frozen current working edition, including unaccepted drafts. It exposes literal source occurrences with full glossary rows and existing segment-presence candidates, explicitly uncalibrated. Nothing ties a word to the word it renders, so every passage carries a `LEXICAL_VERDICT_NOT_CHECKED` finding, not a precise lexical verdict. Occurrence-level lexical QC and unlisted-word consistency remain unchecked work under #21; an empty accepted-head inventory never becomes an empty successful scan. Semantic review may proceed while those checks remain incomplete.

Focused software checks and the bounded Tashi input probe:

```sh
uv run pytest tests/test_external_reviews.py tests/test_external_review_audit.py tests/test_review_context.py tests/test_agent_review.py -q
npm run build
npx playwright test tests/browser/external-review.spec.ts tests/browser/review-refresh.spec.ts
uv run python scripts/external_review_proof.py --tashi-package /path/to/Tashi-Kanava-66308728.json --output /path/to/external-review-proof.json
```

The probe reads the pinned Tashi package into an isolated temporary native library, enumerates all 117 bindings, checks bounded evidence delivery and empty-library restore, and leaves its semantic coverage at zero. It does not change live Tashi English. Native backups retain review runs, contexts, readings, canonical records, corrections, checks and operation receipts. Application main merges trigger the installed s0 release command through deployment CI; a pushed/deployed version does not approve any translation.

### Recorded verification — 6 October 2026

The [machine-readable Tashi proof](https://github.com/Lotus-King-Research/kanava/blob/c348e3c06b2e07d3f0ec040699b29e22c74ca2fc/docs/history/evidence/external-review-proof.json) passed against package SHA-256 `2da6e5810394340e3e1dac5aca790b5555ca0e208455e8ee17e6cc2f32810099`. All 117 original source/draft bindings matched. Samples BMD-000001, 000002, 000004, 000112 and 000117 included title, image-only source, a secondary note attachment and closing material. The probe checked 429 distinct evidence artifact pins and 12 image payloads (659,618 bytes); receiving those bytes is not image interpretation. All 264 operation receipts survived restart and empty-library restore, including 22 exact mutation replays at each stage. The native checkpoint contained 6,072 files with matching export/restore counts. Final semantic coverage remained **0 reviewed / 117 unreviewed**, with zero corrections, verifications, accepted heads or human Ready.

| Check | Recorded result |
| --- | --- |
| Four focused suites shown above | 54 passed |
| Native review annotations, backup/file backup, hosted accounts, completion workflows, policy reviews and realignment regression batch | 73 passed |
| Ruff across all added/modified Python files | Passed |
| TypeScript, Stylelint and production Vite build | Passed |
| External-review and review-refresh browser suites | 4 passed |

The regression command was `uv run pytest tests/test_review_annotations.py tests/test_backups.py tests/test_file_backups.py tests/test_hosted.py tests/test_completion_workflows.py tests/test_policy_reviews.py tests/test_realignment.py -q`. The browser checks include the checker's separate evidence scope, complete multipart/record pagination and stable editor focus, caret and scroll. Python checks reported the existing Starlette/httpx and AnyIO deprecations; Vite reported its large-bundle advisory. No Tibetan semantic review, alignment-aware lexical verdict, ranking calibration or unlisted-word consistency check is claimed.

PR CI runs Python and browser checks. The application PR and deployment CI record runtime deployment verification. [PR CI workflow](../.github/workflows/ci.yml)
