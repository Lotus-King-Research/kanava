# Implementation and acceptance evidence

Latest interface pass: [GUI polish](GUI-POLISH-20260925.md), after the six stages: a gold accent (`#B8913A`) with dark text on its fills; rules, controls, hovers and muted text that step from the surface they sit on, so dividers in dialogs and menus show and daylight dialogs are lit; optical alignment of quiet buttons, header icons, the palette, the Library and the rail; marks that lie on their rules; fixes for the narrow-window inspector sheet and the Reader's current passage; and, after the owner's first look, passage numbers level with the top of their Tibetan, no rule under the translation being edited, the rail's map drawn as a miniature of the text, a toggle that collapses and restores the Contents rail, and a bar one 4 px step taller than the chrome under it.

Previous interface system: [home comforts](HOME-COMFORTS-20260925.md), stage 6 and the last of the interface roadmap: an installable window with an app icon and a service worker that explains a stopped server; a daylight theme derived from the three palette colours, with dark as the default; focus mode (⌘.) holding the active passage on one line; Tibetan inside the interface in Noto Serif Tibetan at about 1.3× with whole stacks in every field; and one 20-unit icon grid with a 1.5 px stroke. 455 backend tests passed, and all 304 browser tests passed on the final bundle.

Latest QC: [workbench recovery and concurrency checks](WORKBENCH-QC2-20260921.md): 441 backend tests and 230 browser tests passed.

Latest pair/context QC: [saved-draft recovery, selection and pane-state fixes](PAIR-CONTEXT-QC-20260921.md). Verified with 433 backend tests, 222 browser tests and 18 repeated adversarial checks.

Latest notes update: [optional assignment toggles](NOTE-ASSIGNMENT-20260921.md); 433 backend tests and 213 browser tests passed.

Latest pair history: [all saved translation versions](TRANSLATION-VERSIONS-20260921.md), with 427 backend tests, 209 browser tests and 26 repeated version cases passing.

Latest notes workflow: [pair annotations and shared Notes](PAIR-ANNOTATIONS-20260920.md). Verification: 416 backend tests, 196 browser tests and 28 repeated focused cases.

Latest glossary workflow: [collection-first Glossary pane](GLOSSARY-PANE-20260920.md). Verification records 397 backend tests, 182 browser tests, 18 focused repeated cases, and the separate 100,001-term compatibility test.

Latest glossary workflow: [autosaving eight-column collection tables](GLOSSARY-TABLE-20260920.md), with 387 backend tests, 173 browser tests, 28 repeated table cases and the retained 100,001-term regression passing.

Latest navigation: [sidebar-free two-level workbench](TWO-LEVEL-NAVIGATION-20260920.md), with 379 backend tests and 159 browser tests passing.

## Subsequent QC — 19 September 2026

The [QC pass](QC-20260919.md) fixes additional draft/recovery, multi-tab note, annotation and publication-reference defects. Its final verification passes 373 backend tests, 131 browser tests and the separate 100,001-term glossary test. The earlier completion evidence below remains historical; the QC report records the newer code checkpoint and measurements.

## Current state — 19 September 2026

The [continuous pair-row refinement](PAIR-FLOW-20260919.md) records the latest editor interaction and motion checks (373 backend tests; 147 browser tests).

The completion worktree implements the editorial, edition-management, project-search, policy-recovery, phonetic-editing, publication-task and bounded-history workflows described below. It has fresh automated, real-reference and scale evidence. **A passing implementation regression is not certification of the full product or human approval of a translation.**

[Completion verification](COMPLETION-VERIFICATION.md) is the current detailed record. [The earlier ledger](IMPLEMENTATION-HISTORY-20260915.md) preserves the development checkpoints through 15 September; its intermediate counts and outstanding-item descriptions are historical, not the current state.

The original checkout and retained reference data were left unchanged; the database SHA-256 matches its pre-work value. All acceptance exports, restores and the attempted live research used separate libraries. The final test counts and commands are retained in [machine-readable verification](evidence/completion-verification.json).

## Work packages

| Work package | Current evidence | Remaining acceptance boundary |
| --- | --- | --- |
| Immutable source, token, pair and operation contracts | Existing Unicode/partition/ownership, concurrent-write, idempotency, stale-result and recovery regressions remain. Fresh complete reference audits and backup/restore pass. | Structural validity cannot prove translation fidelity; broaden linguistic source fixtures independently. |
| Projects, editions and source branching | Rename/archive/restore, language/edition creation, independent duplication as drafts, ancestor comparison, source split/join lineage and portable view choices. | New live correction-to-retranslation acceptance requires available CLI capacity and review. |
| Continuous editor and reader | 20,000-passage fixtures, logical navigation, retained composition/selection, draft recovery and exact edition switching. Portable pane sizes, saved reader/editor choices, guarded keyboard commands and exact relationship navigation are implemented. | Three boundary typography profiles pass mixed-stack editing/reader checks. Actual operating-system IMEs and every possible control combination are not certified. |
| Glossaries and guidelines | Versioned shared/project/edition policies, presets as drafts, impact navigation, explicit three-way conflicts and portable recovery history. A 100,001-entry editing/recovery run passes interactive budgets; rich text, explicit merge choices and reload undo have regression coverage. | Full durable snapshots still take seconds at this scale; canonical prose and its presentation ranges are retained together. |
| Corpus, memory and project search | Indexed cross-edition/project-note search, exact repeated Unicode ranges, ancestral source retrieval and all-match literal memory ranking. 22,000 retained unready translations pass warm literal-query budgets. | A separate 25,008-record corpus with 1,001 policy terms and 1,000 reviewed revisions passes repeated literal/approximate query budgets. First-use compilation/similarity work is measured separately. |
| Editorial, bibliography and Pedurma | Note lifecycle/replies, bibliography, witnesses, exact history, reattachment and variant-to-derived-source drafts. Validation rejects foreign/stale identities. | A variant still requires an editorial source decision; the software does not establish witness authority. |
| CLI and research | Existing full 146-passage machine run and queue/identity fixtures remain. Fresh preflight succeeds; real research attempts retain explicit resumable usage-limit failures. Oversized-context rejection and GUI resume preserve exact source and drafts without launching a model. | Successful fresh live research is blocked by the CLI account limit, not replaced with fixture output. |
| KVP | Draft autosave/recovery/undo, explicit candidate and exception controls; all 302 tests from the exact pinned upstream KVP corpus pass offline. | This is the pinned engine convention, not an assertion that every published KVP guide or model grouping is equivalent. |
| Publication | Unsaved live preview, immutable capture, durable queued rendering, cancellation/retry, stale-attempt rejection and subprocess recovery. All 25 real-reference layout/format combinations pass ordered-text checks. | Native Microsoft Word pagination and human-approved translated final publication remain unverified. |
| Backups and preferences | Validated portable restore includes the new editorial/policy/phonetic/publication entities. Reference heads, drafts, reviews and Ready records match before and after restore. | Opening another library remains an explicit launch argument; no original library is overwritten. |
| Long histories | Processing lists, lazy stage details, translation revision history and policy comparison terms are paginated. Polling uses bounded summaries. | Paginated presentation is not a claim of constant total storage or constant-time ranking over unlimited future history. |

## Reference acceptance and explicit decisions

The reference machine run is complete: 146 source passages, 292 accepted edition-specific translations and 146 phonetic revisions. Current retained review evidence is 292 AI reviews and one human review; there are zero human Ready marks. Two pending title-mapping proposals remain unchanged and applicable to their captured bases.

The assistant examined all Readable passages and the flagged Word passages, rechecked extraction, and produced an [unapplied, exact-identity review package](REFERENCE-REVIEW-20260919.md). The terminology correction at Word passage 88, title consistency, and uncertain readings remain editorial decisions. No assistant action is mislabeled as human review. Draft exports and restore pass; final translated publication correctly remains gated on human Ready.

## What is not claimed complete

A successful live research result cannot be certified while the CLI account is rate-limited. The failed attempts, complete context and resumable blocked state are retained in an isolated copy; no automatic retry or fallback model was used.

Actual native operating-system IME behavior, Microsoft Word rendering, every typography combination and the larger independently reviewed linguistic fixture corpus are not certified by this handoff. Rich policy formatting, guarded keyboard/group navigation and reviewed/policy-heavy history queries now have explicit implementation and test evidence. These remain scope, not optional requirements waived by passing tests. The implementation is materially extended and verified, but the complete application and reference translation are **not** declared fully accepted.

## Evidence index

- [Final regression, commands and source state](evidence/completion-verification.json)
- [100,001-term interactive/durable recovery measurements](evidence/completion-policy-scale.json)
- [20,000-passage, 22,000-retained-translation search measurements](evidence/completion-search-scale.json)
- [Reviewed, policy-bound literal/approximate history measurements](evidence/completion-policy-history-scale.json)
- [Real reference extraction, 25 exports and portable restore](evidence/completion-reference.json)
- [Read-only reference browser inspection](evidence/completion-reference-browser.json)
- [Visual inspection and its sample limits](evidence/completion-visual.json)
- [Live research usage-limit evidence](evidence/completion-live-research.json)
- [Pinned KVP test corpus](../../fixtures/kvp-upstream/manifest.json)

Historical dictionary, CLI, integrity and earlier browser evidence remains linked from [the archived ledger](IMPLEMENTATION-HISTORY-20260915.md).
