# Completion workbench verification — 19 September 2026

This is the implementation and verification handoff for the three requested work groups: reference acceptance, missing workflows, and performance/recovery. It records working implementations and measured checks separately from human editorial approval and platform-specific certification.

Development is isolated on `completion/full-workbench-20260919`. The original checkout and reference library are not migration targets. Disposable copies contain the export and research verification records. The original source, accepted translations, drafts, policies, reviews and Ready decisions remain unchanged.

Final code checkpoint `f11ba3b`: **366 Python tests, 117 browser tests and the separate 100,001-term browser scale check passed**. TypeScript, production build, Ruff and whitespace checks passed. Two dependency deprecation warnings remain. [Handoff summary](COMPLETION-SUMMARY.md).

## Implemented workflows

| Area | Working implementation and verification |
| --- | --- |
| Editorial and Pedurma | Research/editorial/apparatus notes, bibliography and witnesses, replies, open/resolved/reopened state, exact revision history, explicit reattachment, and variant-to-derived-source drafts. Foreign project/source identities and stale revisions are rejected. |
| Projects and editions | Rename, archive/restore, independent edition duplication, additional language editions, source ancestor comparison, and portable workspace/pane/view preferences. Duplicated targets are drafts, not inherited human Ready decisions. |
| Search | Indexed project-wide source/target/annotation search, project-level notes, repeated Unicode occurrence ranges and exact edition navigation. Source corpus includes intermediate ancestral versions. Literal memory queries expose every retained match rather than truncating at 1,000 candidates. |
| Policy workflows | Portable guideline presets applied as unapplied drafts; exact policy-impact navigation; paginated retained draft/checkpoint recovery; field/term undo and acknowledgement race protection. Definitions, guidelines and references support validated bold/italic/link ranges; text and marks merge as one explicit conflict choice. Large-collection serialization and local journal work are moved off the editor thread. |
| Phonetics | Exact inline phonetic drafts with autosave, recovery and undo; explicit candidate acceptance and exception editing; source/translation histories remain unchanged. The vendored engine passes its pinned upstream KVP corpus. |
| Publication | Unsaved live preview, separate immutable capture, durable export tasks, cancellation and retry, subprocess-parent-death handling, atomic output batches and restore-safe paused tasks. All five real-reference layouts export in HTML, DOCX, PDF, text and Markdown. |
| Keyboard and mapping | Discoverable command help, composition/modal guards, focused-card suggestion decisions, edition-bound Ready activation, and source-ordered relationship navigation with exact counterpart highlighting. |
| Long histories | Processing lists and stage details load in bounded pages. Ordinary polling fetches summaries, not entire stage histories. Translation revision history is paginated and still restores historical text only through a new draft. |

The regression sources include `tests/test_completion_workflows.py`, `test_history_pages.py`, `test_phonetic_editing.py`, `test_policy_extras.py`, `test_publication_tasks.py`, and browser `completion.spec.ts` and `history-pages.spec.ts`. Existing editing, review, source, policy, appearance, publication and recovery cases remain in the full run.

## Integration defects closed during verification

The new portable workspace state changes what a fresh browser reopens. Source-conflict tests now wait for the source-draft choice to be durably acknowledged and require automatic recovery in the fresh browser before exercising the unchanged two-window conflict assertions. Polling tests observe the bounded endpoint while retaining the same two-cycle assertion. The failed-position recovery case owns a fresh 30-passage fixture, first acknowledges passage 1, then deliberately fails the move to passage 22. Reload starts only after the Reader transition is visible; exact passage recovery and the retry bound remain asserted. This avoids treating a prior run’s saved empty search or already-current passage as a new failed write.

A separate product race left an old import Accept button actionable while a new preview was in flight. Starting a preview now immediately removes the old acceptance surface; acceptance additionally verifies the exact current source, configuration and preview generation. The server still rejects stale collection snapshots. A deliberately delayed replacement-preview test checks that no old Accept action exists and that exactly one collection revision is imported. Neither timeout increases nor weaker acceptance checks were used to mask these failures.

## Measured performance

Measurements use the reference Mac's Apple M1 Max and 64 GB RAM, warm local storage, and explicitly synthetic fixtures. First acquisition/index construction is not charged to the interactive budget and is reported separately.

| Fixture / operation | Result |
| --- | --- |
| 20,000 passages: final reader / editor navigation | 603 ms / 931 ms |
| Final reader literal search / sampled typing | 117 ms / maximum 8.8 ms |
| 100,001-term glossary literal search | 24.3 ms |
| 100,001-term glossary sampled typing-to-frame | Maximum 8.0 ms; 50 ms limit unchanged |
| Full 100,001-term durable draft save | Approximately 9.9 seconds; this is not described as an instantaneous save |
| 22,000 retained translations: broad literal memory search | 114–117 ms across three trials |
| Same history: oldest result page | 135–140 ms; all 22,000 matches remain reachable |
| 20,000 passages: broad project search | 28–29 ms |
| Rare memory/project/source-corpus queries | Approximately 5–57 ms |

The glossary test edits and reloads the last entry, reloads undo history, and recovers after a forced save failure. Its long save is explicit: the durable library snapshot still contains the complete policy. Local journals use full checkpoints plus bounded delta chains, not a claim of constant storage across an unlimited editing lifetime.

Memory ranking indexes immutable rank attributes once and pages plain literal results in SQL. A separate 25,008-record fixture adds 1,001 policy terms, 1,000 reviewed revisions and retained Ready history. Its seven query cases, including approximate and oldest-page retrieval, remain below 300 ms on repeated queries. First-use policy compilation and similarity work take about 1.0–1.3 seconds in the broad cases and are reported separately. Bounded caches contain only immutable policy/similarity results; current review/readiness is re-read on each query. Approximation is explicitly limited to retrieved literal trigrams, not a claim of exhaustive semantic search. See [policy/history scale](evidence/completion-policy-history-scale.json).

See [glossary scale](evidence/completion-policy-scale.json), [search/history scale](evidence/completion-search-scale.json), and [final regression record](evidence/completion-verification.json).

## Reference text, exports and restore

The original source remains 6,843 Unicode scalars in 146 passages. Re-extraction of its retained HTML exactly reproduces the source and extraction manifest. One retained h2 title and no extracted source notes were found. The body excludes the site's navigation and does not import the external English reference as source content.

The existing 292 accepted translation heads and 146 phonetic revisions were audited on a copy. Each of five layouts produced HTML, DOCX, PDF, text and Markdown: 25 ordered-component checks passed. The five PDFs have 39, 51, 78, 23 and 66 pages under the copied appearance settings and per-passage draft notices. These page counts are not a claim of finished publication design.

PDF text is checked with Poppler using the physical body area, excluding running headers/footers, and whitespace-only wrap comparison. Earlier pypdf extraction introduced null characters despite valid rendered text; that diagnostic is retained separately. HTML/DOCX/Markdown checks use their respective parsers. Visual inspection samples actual Tibetan stacks, Latin diacritics, component ordering, page boundaries and draft labels; it does not certify every page or every possible typography setting.

Backup and restore include the newly captured publications. The restored accepted heads, drafts, reviews and Ready records match the pre-export copy, and its retained-data audit passes. Final translated publication is rejected while included revisions lack human Ready marks. Every pre-work retained file, including the database, matches its original hash. Empty WAL/shared-memory sidecars were present before the final copy and are separately recorded; they contain no new persisted work.

See [reference verification](evidence/completion-reference.json), [visual record](evidence/completion-visual.json), and [the reference decision package](REFERENCE-REVIEW-20260919.md). All 146 Readable passages were examined by the assistant; Word review was limited to the existing flagged passages and title mapping. Sixteen exact-identity review entries are documentation for human decisions, not applied edits or fabricated human approvals.

## KVP conformance

The engine's upstream tests and data are pinned to `Esukhia/bophono` commit `0c7872d1f467f4306f4a9ee3416f2d0e85ad8e06`, with verified acquisition hashes and its MIT license. All 302 upstream tests pass against the vendored engine. The normal Python suite includes a wrapper that rechecks these files and runs the offline corpus. This establishes those particular engine conventions, not universal agreement among KVP guides or correctness of arbitrary model word segmentation. See [the manifest](../../fixtures/kvp-upstream/manifest.json).

## Live research and external blockers

The installed CLI preflight succeeded with ChatGPT authentication, `codex-cli 0.154.0`, and the requested Astra/xhigh configuration. A fresh keyword-research request on a disposable copy reached the CLI and received `RATE_LIMITED`. The retained copy now contains two failed attempts from explicit checks; no automatic retry or fallback model was used. The source, accepted heads, drafts, reviews and Ready records stayed unchanged. The blocked research remains resumable on that copy. Successful live research acceptance is therefore **not** claimed by this pass; the four model operations continue to have deterministic queue/identity coverage. See [the retained live-check result](evidence/completion-live-research.json).

Human choices also remain explicit: resolve the proposed terminology/title/readings and applicable mappings, then mark exact revisions Ready. The assistant's comparison report cannot replace those decisions. No final translated publication has been manufactured by marking work Ready programmatically.

## Validation boundaries

Chromium composition, recovery, selection and multi-window races are exercised. Actual operating-system Tibetan input methods on each supported platform and native Microsoft Word pagination were not exercised here; neither Microsoft Word nor LibreOffice was installed for this pass. DOCX contents and formatting structures were checked, but those checks are not native Word rendering.

The scale tests cover the specified editor/reader corpus, a 100,001-term collection, 22,000 unready translations and a separate 25,008-record reviewed/policy-bound history. Rich policy formatting and guarded shortcut/group navigation now have backend/browser regressions. Three typography boundary profiles exercise mixed Tibetan stacks, Latin diacritics, exact drafts, reader/editor transitions and reload. Visual inspection exposed long unbroken titles leaving the sidebar; titles now wrap and the tests assert bounded width. These samples do not certify every possible control combination or unlimited future history.

## Context-overflow recovery

The synthetic oversized-source fixture passes the production CLI budget check and pipeline failure path using an explicitly bounded test catalog. It retains the complete BOM/CRLF Tibetan source, stops before spawning an executable, survives reopening, allows exact draft editing, and exposes blocked/Resume controls after browser reload. No source shortening, substitute output, real model call or human Ready event occurs. See `tests/test_acceptance_edges.py` and `tests/browser/acceptance-edges.spec.ts`.

## Reproducing the checks

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test --config=playwright.policy-scale.config.ts
uv run python scripts/completion_scale.py --library /tmp/kanava-new-scale-library --evidence /tmp/kanava-scale.json
uv run python scripts/policy_history_scale.py --seed-from /tmp/kanava-new-scale-library --library /tmp/kanava-new-history-library --evidence /tmp/kanava-history-scale.json
```

The scale library path must not already exist. The default browser suite uses an isolated temporary library and disables model workers. The live-research script is deliberately excluded and requires `--allow-cli` plus an independent copy. Reference publication/restore checks likewise require separate original and copied library paths. Font assets remain in the application; they are not distributed with this report.
