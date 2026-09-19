# Historical implementation ledger — through 15 September 2026

This document is retained history. The current state is in [IMPLEMENTATION.md](IMPLEMENTATION.md).

# Implementation and completion evidence

The goal is the complete application described in SPEC.md. This ledger tracks evidence; in-progress items are not complete. No fixture substitutes for live model integration, resource validation or visual inspection.

| Work package | State | Evidence and remaining work |
| --- | --- | --- |
| Strict schemas, Unicode/partition/alignment contracts | In progress | Typed contracts and exported JSON schemas; exact UTF-8/scalar/partition/ownership fixtures pass. Complete linguistic fixture corpus still pending. |
| Immutable transactional storage, atomic revisions, concurrency | In progress | Immutable SQLite history; atomic two-edition acceptance, idempotency and concurrent-writer tests pass. Atomic crash/checkpoint reconciliation and actual subprocess-parent-death recovery tests pass. Backup graph/source/token/alignment audit and portable restore now pass; remaining publication and extended concurrency gates still apply. |
| Projects, source editions, language/translation editions, import | In progress | Paste and bounded Lotsawa extraction; exact original bytes; derived source editions and default/extra translation editions. Browser source-branch/import checks pass. The owner’s URL imported through the normal GUI; live segmentation produced 146 exact segments. Sixteen passages completed all machine stages before a controlled pause/restart; all 32 heads and completed executions survived unchanged. At the next checkpoint, 21 passages had completed and 42 heads survived restart. A recovered network notice was misclassified at passage 22; the CLI validator has been corrected and the same run resumed with 86 completed steps retained. The original run has now completed all 146 passages with 292 accepted translation pairs; extraction and semantic acceptance remain. |
| Durable drafts, exact suggestions, Ready/review | In progress | Durable CAS drafts, local browser recovery copies, exact scalar-range proposal batches, revision history and human Ready. Tests cover conflicts/repeated words/stale results. Browser tests also preserve typing that races suggestion acceptance and explicitly merge saved/local versions. Cross-passage typing/suggestion/alignment undo, rich recovery, explicit retries and two-window conflict merging now pass. Wider concurrency and platform cases remain. |
| Parametric WYSIWYG workbench, alignment, keyboard/IME | In progress | Dark paired editor, inline drafts, editable token mapping, inspector and reader. Render inspected at 1500×1000. The continuous reader uses measured virtual rows and preserves native selections and logical reading anchors; the 20,000-passage fixture passes. The editor now shares measured virtualization and retains focused/composing/dirty rows. Boundary navigation, undo and Chromium composition gates pass; remaining shortcuts and operating-system IME cases remain. |
| Glossaries/guidelines, policy impact/versioning | In progress | Versioned collection editor, empty default style, explicit precedence/conflicts, per-passage impact and policy freshness. Shared collection selection, scope/duplication/retirement, revision comparison/restoration, usage, expanded term/reference fields and browser recovery are implemented. CSV/TSV/JSON mapping and transactional import previews, term paging and automatic policy-driven review are implemented. Portable drafts, new-browser recovery, incomplete-entry autosave, exact acknowledgement replay and explicit three-way field conflicts are implemented. Rendered multiline policy prose and local undo across fields, terms, references, merged drafts and applied revisions are implemented. Presets, full glossary scale, recovery-history management and impact navigation remain. |
| AI research, Padma, corpus and translation memory | In progress | Five research operations connected; four use the retained CLI queue, Find examples uses exact local corpus/memory. Selection/policy/reference snapshots, exact proposals, note pinning and history; literal/approximate memory over draft history, accepted revisions and complete AI alternatives, with origins/readiness and explicit reuse. Backend and browser fixtures pass. All 21 pinned Padma sources acquired and indexed (948,967 rows); offline literal/Wylie lookup, source filters, local imports, retained versions and attributed research references tested. Large-corpus memory performance, complete source-version navigation, and live research acceptance remain. |
| Research/editorial/Pedurma annotations | In progress | Revisioned notes, exact anchors, witnesses/raw apparatus, stale-target detection; full bibliography/apparatus/editorial workflow UI remains. |
| Astra CLI and resumable pipeline | In progress | ChatGPT login, Astra xhigh catalog preflight and one live tokenization call verified ([evidence](CLI-VERIFICATION.md)); persistent worker with library ownership, schema/log/context checks, bounded retries, pause/resume and retained checkpoints. A process guardian terminates children if the parent dies. The original reference run completed all 146 passages, 292 translation pairs and AI reviews, and 146 KVP revisions. The complete retained-data audit passes; linguistic review, extraction and full application acceptance remain. |
| KVP phonetics | In progress | Vendored MIT-licensed bophono KVP engine/rules pinned to 0c7872d; all resource hashes retained. Source/output coverage, multiword exceptions, explicit unresolved stacks, deterministic reuse, protected human revisions and inspector editing. Full conformance corpus, exception/candidate GUI and inline autosave remain. |
| Reader and five HTML/DOCX/PDF publication layouts | In progress | Immutable document/output snapshots; all five HTML/DOCX/PDF/text/Markdown layouts; embedded fonts, rich marks, notes, Ready/policy checks and atomic output batches. Publish exposes selection, print typography/presets, retained previews, downloads and history. Continuous reader, five layouts, retained marks, exact review state, outline/jump and reading-position recovery pass. Live preview before capture, long-export cancellation and the remaining reader/search workflow gates remain. |
| Backup/restore, preference migration, offline resources | In progress | Bundled fonts/licenses/hashes; global appearance persistence and preserving migration. Dictionary and phonetic resources are retained offline. Consistent automatic/manual archive creation, directory/interval controls, full dependency validation and restore to a new library pass backend/browser and real-library checks. Layered appearance and named presets preserve versioned settings and retired controls. Future schema unit conversions and publication dependencies remain. |
| Full integration, visual, long-document and recovery gates | Pending | Foundation unit/integration/browser tests pass; full workflow is not yet certified. |

Architecture: Python/FastAPI; SQLite transactions and immutable content-addressed BLOB artifacts; TypeScript/Vite with direct DOM editing/selection; bundled fonts; loopback browser interface. Model execution is a subprocess through Codex CLI, never a model SDK/API. Account credentials stay with Codex.

## Current verification

Latest full run: 314 Python tests and 95 Playwright browser tests passed. TypeScript, the Vite production build, Ruff and whitespace checks passed. The final 20,000-passage reader check measured 540.3 ms warm navigation and 99.8 ms literal search, with ten mounted rows.

- Python tests cover Unicode/source loss, token ownership, schema strictness, frozen boundaries, source editions, atomic generation, concurrent writers, durable drafts, stale/overlapping suggestions, Ready events, policy impact, annotation anchors, local HTTP boundaries and CLI protocol failures.
- Playwright covers inline save/reload, live and persisted Tibetan typography, source edition creation without original mutation, exact raw import, an initially empty style field, local examples, note pinning, literal memory search, exact research suggestion acceptance, persisted results, and concurrent typing with explicit conflict merge.
- The inspected browser render showed legible bundled Tibetan shaping and the intended serif pairing. Low-opacity row status text was identified and corrected.
- CLI protocol tests use explicitly identified test executables; they are separate from live execution evidence.

## Known unfinished integrity/UX work

- Reader now uses lightweight source-order indexes, bounded content windows and measured virtual rows. It reads complete selected editions and preserves scalar-range anchors across reflow. The editor shares that continuous viewport, with pinned editing sessions and retained cross-passage undo. Edition-bound source/target/annotation search, passage status filters and previous/next unresolved now pass. Portable workspace/pane preferences, project-wide cross-edition search, exact match-range jumps and automatically refreshed filtered membership remain.
- Appearance preferences now inherit through global → project → editor/reader/publication layers. Named presets, portable imports/exports, override indicators, CAS conflicts, offline recovery, caret/selection/scroll retention and passage heading styles pass tests. HTML/PDF publication bindings now cover typography, margins, running headers/footers and page numbers. DOCX bindings now pass. The 100-project/20,000-passage reader fixture meets warm navigation, literal search and sampled typing/selection budgets. Exhaustive appearance extremes and larger memory/history queries remain. Continuous editor virtualization now passes the same long-corpus gate.
- Conflicting browser drafts have an in-session comparison/merge flow. Rich recovery, transport retries, cross-passage undo, accepted-alignment undo and a two-window conflict merge now pass. Wider cross-window and operating-system IME coverage remains.
- Automatic mapping proposals, explicit preferred-word adoption and independently refreshed review findings are implemented. Selection capture and late responses still need wider platform IME and project-switch testing; richer group navigation remains. Source-edition drafts retain explicit split/join lineage.
- The original reference run has completed all machine stages and passed retained-data validation. Live research acceptance, KVP conformance, semantic review, export/recovery and remaining performance gates remain required scope.
- Memory search exposes its 1,000-candidate bound and pagination; indexing, corpus retrieval and ranking must still meet the largest-library performance gate. Legacy drafts without policy references are labeled by their missing reference rather than assigned invented historical policy.
- Research and publication can include immutable references only when actually supplied/retained. Installed Padma entries retain exact data/version/row identities in research snapshots.

## Live reference checkpoint

See [the machine-readable checkpoint](evidence/live-reference-checkpoint.json) and [CLI verification](CLI-VERIFICATION.md). At 13:02:46 UTC on 14 September 2026, exact reconstruction of 6,843 source scalars and all 146 segments passed; four accepted pairs across two passages passed token/alignment validation; four AI review records and zero Ready marks existed. This is a progress checkpoint, not certification of the full text or full application.

## Remaining acceptance gates

| SPEC scenario | Current evidence | Remaining gate |
| --- | --- | --- |
| Owner’s Lotsawa URL | Normal GUI import, exact source reconstruction, live queue | Inspect extraction/headings/notes in the final workflow; all 146 passages have completed machine processing |
| Exact raw paste | Unicode/BOM/punctuation contracts and browser paste | Extend the linguistic fixture corpus |
| Automatic close/readable English | All 146 reference passages and 292 edition-specific pairs complete; retained-data audit passes | Inspect semantic findings and finish cancellation/failure UX |
| Additional language/English edition | Backend ownership and creation GUI | Duplication/archive UX and full independent publication/readiness scenario |
| Original source correction | Inline durable drafts, pinned layouts, splits/joins, paged preview, immutable correspondence, atomic new source/translation versions, historical notes and portable restore pass backend/browser checks | Full ancestor comparison, reuse presentation and live correction-to-retranslation review scenario |
| Boundary/token correction | Frozen manifests, inline source split/join preview, explicit source lineage, human token snapshots with draft/preference CAS, exact counterpart highlights, durable manual mapping and queued exact-base proposals | Richer in-text group navigation; source-order unresolved passage navigation is implemented |
| English/alignment edits | Continuous inline editor, exact formatting/selection offsets, durable rich drafts, cross-passage and accepted-alignment undo, Chromium composition and long-corpus checks | Remaining shortcuts, wider platform IME and typography extremes |
| Repeated-phrase suggestions | Exact-range backend tests | Repeated-phrase suggestions across broader editing races; occurrence highlights now pass repeated-word and distinct-edition scenarios |
| Intervening edits/project switches | Stale-result tests, concurrent-typing browser merge, rich failed-save recovery and explicit two-window conflict merge | Broaden concurrent project/edition switching and late-response scenarios |
| Policy changes during generation | Retained snapshots, per-passage impact | Presets and complete impact-navigation; shared selection, history/restoration, import mapping and an isolated live policy-driven review are implemented |
| AI and Padma lookup | All AI operations queued; attributed fixture results | Live AI research acceptance; Padma acquisition/cache/filter/search passes real-resource and browser checks |
| Unreviewed memory reuse | Historical drafts/AI alternatives searchable; lineage/fresh alignment tested | Full browser reuse-to-accepted-revision and large-history ranking gates |
| Notes/editorial/Pedurma | Durable anchors, exact research pinning, unresolved late target notes | Bibliography, witnesses, replies, reattachment and variant application GUI |
| Human Ready | Explicit human events, no machine Ready | Final policy/readiness integration with publication |
| Five publication layouts | Immutable complete documents and atomic output batches; five HTML/DOCX/PDF/text/Markdown layouts and publication GUI; offline font tests; nine fixture Chromium PDF pages and 13 native Word-rendered pages inspected; long PDF unit spans five pages without text loss | Remaining reader/search workflows, live typography preview before capture, large-export cancellation/recovery, rare-stack and extreme-typography fixtures |
| Parametric typography | 76 shared parameters; global/project/view/print inheritance; named and portable presets; conflict/offline recovery; caret/backwards selection/scroll and heading tests | Exhaustive extreme settings and long-document reflow; native Word bindings are implemented |
| Restart while working | Guardian death/recovery, checkpoint reconciliation, rich local drafts and failed-save recovery | Export cancellation/recovery and broader interrupted-action gates; the real reference pipeline pause/restart/resume preserved 32 heads and reused 66 completed steps |
| Portable restore | Automatic/manual backups; immutable graph/source/token/alignment validation; fonts and all 21 dictionary resources restored; GUI round trip with unsaved draft flush; crash/publish/race fixtures | Extend archive dependency coverage as publication/presets are implemented; opening a restored library currently uses the CLI library argument |
| Long-project responsiveness | Continuous reader and editor pass a 100-project/20,000-segment fixture with bounded rows, measured navigation, literal search, retained typing, undo and selection | Full search/history and appearance extremes; bounded processing-history queries and broader operating-system IME cases |
| Context overflow | Explicit adapter diagnostics/blocked state tests | Full GUI recovery scenario with oversized reference input |

## Dictionary verification

See [Padma verification](DICTIONARY-VERIFICATION.md) and [pinned resource evidence](evidence/padma-resources.json). The browser render was inspected after correcting long provenance wrapping and collapsing completed resource activity.

## Backup and restart verification

See [backup verification](BACKUP-VERIFICATION.md), [real archive evidence](evidence/backup-verification.json), and [live pipeline restart](evidence/live-restart.json). Backup/restore checks are distinct from full product certification. The large dictionary library restored all 40 distinct raw/index objects and identical lookup counts. The reference checkpoint restored 36 accepted heads, all 146 source segments, zero Ready marks, and the interrupted attempt logs; its copied pipeline was paused.

## Appearance verification

See [appearance verification](APPEARANCE-VERIFICATION.md) and [control/test evidence](evidence/appearance.json). These checks establish layered settings, presets and specific editing-selection behaviors; publication rendering and the full long-document acceptance corpus remain required.

## CLI transport recovery

See [the retained event replay](evidence/cli-reconnect-replay.json) and [resume checkpoint](evidence/cli-reconnect-resume.json). Known reconnect and WebSocket-to-HTTPS notices are compatible with successful completion of the same isolated turn. Other errors, multiple turns, tool/compaction events, invalid usage or disagreement between stream and response file still reject the result. Terminal network failures block with a distinct resumable diagnostic.

## Publication capture and rendering

See [publication verification](PUBLICATION-VERIFICATION.md) and [fixture output evidence](evidence/publication-rendering.json). The publication workbench and native DOCX renderer are now available in the running local app. The controlled restart preserved 64 accepted heads and 129 completed steps. A real-library draft preview retained all 146 source units exactly, with 32 translated units and zero human Ready marks at capture. See [DOCX rendering](evidence/docx-rendering.json), [workbench evidence](evidence/publication-workbench.json), and [restart checkpoint](evidence/publication-restart.json). Remaining reader/search workflows, live pre-capture preview, export cancellation and broader acceptance gates remain open.


## Continuous reader verification

[Reader verification](READER-VERIFICATION.md) records the synthetic scale corpus, local machine measurements, selection/recovery checks and the live reference inspection. The controlled application update retained 78 accepted heads, 155 completed steps, the complete source manifest and zero Ready marks. The live reader verified all 146 source ranges and five layouts; 40 passages had accepted translations at that checkpoint. The full pipeline remains active.

## Continuous editor verification

[Editor verification](EDITOR-VERIFICATION.md) covers the shared viewport, rich recovery, canonical scalar selections/marks, exact clipboard input, cross-passage and accepted-alignment undo, two-window conflicts and Chromium composition. Warm long-passage navigation and retained rows are recorded in [scale evidence](evidence/editor-scale.json). The current regression run passes 204 Python and 35 browser tests; TypeScript, the production build and Ruff pass. The live update preserved 114 accepted heads, 230 completed steps, the source manifest and zero Ready marks. All 146 editor rows matched stored text; 57 passages had translations. Live editor and restart evidence are linked from that verification record. Full application acceptance remains in progress.


## Source edition editing verification

[Source editing verification](SOURCE-EDITING-VERIFICATION.md) covers inline autosaved source drafts, exact clipboard text, native Chromium Tibetan composition, undo/recovery, split/join preview and immutable lineage, atomic checkpoints, edition policy copying, historical source notes and validated portable restore. Existing accepted translations and Ready events remain bound to their original source version. The editor uses the shared appearance controls and preserves Tibetan selections when they change.

The regression run passed 218 Python tests and 41 browser tests. After the final source navigation/appearance changes, the affected 33 backend and 17 browser tests passed, including one additional source typography case (42 browser cases overall). TypeScript, the production build, Ruff and whitespace checks pass. [Scale evidence](evidence/source-scale.json) records 49.5 ms warm navigation to passage 19,500, nine mounted rows and exact retained edits in a 20,000-passage, 2,039,998-scalar, 106-project fixture.

The controlled application update retained 218 accepted heads, 438 completed processing steps, all 146 source segments and zero Ready marks. The same pipeline resumed at passage 110 after 109 completed passages. [Reference inspection](evidence/reference-source-workbench.json) verified exact editor rows and source-edition controls without opening a source draft or changing any source text; [restart evidence](evidence/source-restart.json) records the checkpoint comparisons. Full application acceptance remains in progress.


## Word boundaries and alignment verification

[Alignment verification](ALIGNMENT-VERIFICATION.md) covers inline word-boundary preview and recovery, human source-token snapshots with draft/preference concurrency checks, preserved source text and edition bindings, exact counterpart highlighting, durable incomplete mapping edits, explicit transliteration relationships and undo. The regression run passed 226 Python and 49 browser tests; TypeScript, the production build, Ruff and whitespace checks pass. [Scale evidence](evidence/alignment-scale.json) records 468.2 ms warm passage navigation with 12 mounted rows in a 20,000-passage, 2,039,998-scalar, 109-project fixture.

The controlled update preserved 226 accepted heads, 451 completed steps, all 146 source segments and zero Ready marks. The CLI had reported `RATE_LIMITED` during the AI review of passage 113, after 112 fully processed passages; the run remains visibly blocked with its checkpoint retained. [Live inspection](evidence/reference-alignment.json) verified all 146 exact source/editor rows, 113 translated passages in the displayed edition, exact counterpart highlight ranges and available word/source controls without editing the reference library. [Restart evidence](evidence/alignment-restart.json) records identical retained state after shutdown and startup. Full application acceptance remains in progress.


## Automatic alignment proposals and causal edit history

[Realignment verification](REALIGNMENT-VERIFICATION.md) records fixed-text proposals, queued-edit coalescing, exact applicability checks, explicit decisions, interrupted-result reuse, retained marks and undo, and causal references through human edits after suggestions or memory reuse. The full backend run passed 241 tests; an additional queue-fairness test passed afterwards (242 backend cases). All 52 browser tests pass. TypeScript, the production build, Ruff and whitespace checks pass. Typography verification measures retained text coordinates rather than the surrounding row box; restore verification permits retained terminal job states while requiring active work to become paused. [Scale evidence](evidence/realignment-scale.json) records 436.3 ms warm editor navigation with 12 mounted rows in the 20,000-passage fixture.

The controlled app update retained 226 heads, 451 completed steps, all 146 source segments and zero Ready marks. [Reference inspection](evidence/reference-realignment.json) checked exact source/editor rows, occurrence highlighting and the new mapping controls without editing any text. [Restart evidence](evidence/realignment-restart.json) records checkpoint equality. The reference pipeline initially remained blocked by a CLI usage limit; a subsequent single resume attempt, after desktop usage reported capacity, resumed review at passage 113. A live Astra mapping proposal for the retained first passage is queued for integration verification; it cannot change the accepted translation without a human decision.

Initial token arrival, preferred-source-snapshot adoption and automatic manual-revision review were subsequently implemented; see the later verification sections. Richer in-text/unresolved navigation and semantic assessment of live proposals remain. Full product acceptance is still in progress.


## Manual checkpoint review and live mapping acceptance path

[Manual-review verification](MANUAL-REVIEW-VERIFICATION.md) covers automatic revision-bound review, captured draft sequences, immutable historical attribution, queue/checkpoint atomicity, failure recovery, reuse of retained reviews, and initial tokenization arriving after a saved unbound draft. The mapping pane now gives each Tibetan/English relationship the full available width. Research browser checks use the existing edition filter instead of assuming a project appears on the first page of the expanded global history. The final regression run passes 249 Python and 53 browser tests; TypeScript, the production build, Ruff and whitespace checks pass. [Scale evidence](evidence/manual-review-scale.json) records 448.1 ms warm editor navigation and 12 mounted rows in the 20,000-passage fixture.

[The live CLI proposal](evidence/live-realignment.json) supplied the complete 6,843-scalar source, requested Astra 6 with xhigh reasoning, and returned seven structurally valid groups with two explicit uncertainties. Its accepted head, draft, source and Ready state remained unchanged. Requested configuration is distinct from effective configuration: the CLI does not expose the latter, so those fields remain null. The proposed mapping remains pending human acceptance.

The controlled application update retained 232 heads, 467 completed processing steps, all 146 source segments, the pending live proposal and zero Ready marks. [Restart evidence](evidence/manual-review-restart.json) records identical snapshots after shutdown and startup; the original pipeline resumed at passage 117 after 116 completed passages. [Reference inspection](evidence/reference-manual-review.json) verified all exact editor/source ranges and the retained proposal without making another request or editing the reference text.

Preferred-word-snapshot adoption and independently refreshed review findings were subsequently implemented; see the later verification section. Remaining work includes richer in-text/unresolved navigation, policy-driven re-review, and the other management, research, publication and comprehensive acceptance gates above. Full application acceptance remains in progress.


## Preferred word adoption and independently refreshed reviews

[Word-adoption verification](WORD-ADOPTION-VERIFICATION.md) covers explicit comparison/adoption of preferred Tibetan token snapshots, unchanged translation/formatting, immutable ancestry, automatic proposed mapping, preference/draft concurrency, transaction rollback, Ready invalidation, undo, restart and portable restore. The alignment pane refreshes revision-bound AI/human findings and exact suggestions without replacing selected manual tokens, unfinished explanations or the editor caret. Edition switching makes outgoing text read-only, removes disposed rows before loading, and clears stale inspector content; late adoption/suggestion responses remain attached to their original edition.

The final regression run passes 258 Python tests and 58 Playwright browser tests. TypeScript, the production build, Ruff and whitespace checks pass. Typography tests now wait for virtualized text to mount before measuring the same glyph anchor; the research pin test waits for its committed note before reading it. These waits preserve the original assertions. New control spacing and typography use the shared appearance parameters. [Scale evidence](evidence/word-adoption-scale.json) records 417.6 ms warm passage navigation and 12 mounted rows in the 20,000-passage fixture.

The controlled app update retained 238 accepted heads, 479 completed processing steps, all 146 source segments, the pending live mapping proposal and zero Ready marks. [Restart evidence](evidence/word-adoption-restart.json) records identical retained state after shutdown and startup; the original pipeline resumed at passage 120 after 119 completed passages. [Reference inspection](evidence/reference-word-adoption.json) verifies exact editor/source ranges, retained occurrence highlighting and visible review findings without editing text, adopting word groupings or requesting another model result.

Remaining work includes richer in-text/unresolved navigation, policy-driven re-review and management, extended research/editorial/Pedurma workflows, publication preview/cancellation, bounded history queries and comprehensive reference/semantic acceptance. This increment does not complete the application.


## Passage search, filters and unresolved navigation

[Passage-search verification](PASSAGE-SEARCH-VERIFICATION.md) covers literal source/translation/annotation scopes, seven attributed passage filters, exact human Ready authority, applicable-policy changes, initial translation uncertainties, latest revision-bound AI findings, and previous/next unresolved controls and shortcuts. Query/scope/filter preferences survive reload. Navigation flushes drafts, respects composition and ignores late responses for another edition. Explicit Refresh text rechecks membership. The Ready acknowledgement exposes initial translation uncertainties and structural validation notices.

The full regression run passes 275 Python and 64 Playwright browser tests; TypeScript, the production build, Ruff and whitespace checks pass. [Scale evidence](evidence/passage-search-scale.json) records 830.4 ms warm editor navigation with 11 mounted rows in the 20,000-passage, 2,039,998-scalar fixture on the reference machine. [Live inspection](evidence/reference-passage-search.json) verifies all 146 exact source/editor rows, 125 translated passages in the displayed edition, literal source filtering, unresolved navigation, zero Ready marks and the retained pending mapping proposal without editing text or requesting another model result.

The controlled update retained 250 accepted heads, 503 completed processing steps, the source manifest, the pending mapping proposal and zero Ready marks. [Restart evidence](evidence/passage-search-restart.json) records identical retained state after shutdown and startup; the original pipeline resumed after 125 completed passages.

Project-wide cross-edition search, unanchored project notes, exact match-range jumps, active-editor-safe automatic filter refresh, richer in-text mapping navigation and the other management/research/publication gates remain. Full application acceptance is still in progress.


## Shared collection selection and policy revision management

[Policy-management verification](POLICY-MANAGEMENT-VERIFICATION.md) covers explicit all/none/selected shared collections, library/project/edition scope, usage attribution, collection copies and retirement, target-language and reference editing, search/status/order controls, retained revision comparison and restoration. Restoration validates the exact current revision and commits its human provenance atomically. Existing translations and historical Ready evidence remain unchanged. Unsaved policy drafts survive panel changes and reloads in separate browser-session recovery namespaces; an uncertain save acknowledgement can be replayed without creating another revision. Delayed responses stay attached to their original panel/context.

The final regression passes 282 Python tests and 72 Playwright browser tests; TypeScript, the production build, Ruff and whitespace checks pass. [Scale evidence](evidence/policy-management-scale.json) records 864.3 ms warm editor navigation and 11 mounted rows in the 20,000-passage fixture.

The controlled update retained 258 accepted heads, 519 completed processing steps, all 146 source passages, the pending live mapping proposal and zero Ready marks. [Restart evidence](evidence/policy-management-restart.json) records identical retained state after shutdown and startup; the same translation run resumed after 129 completed passages. [Live inspection](evidence/reference-policy-management.json) checks exact source/editor rows, the new policy controls, an empty unspecified style and unchanged policy records. The dark guideline panel and revision-comparison dialog were visually inspected.

Import field mapping/preview, richer policy undo/conflict resolution, library-portable policy drafts, glossary scale, named guideline presets, impact-navigation and policy-driven re-review remain, alongside the earlier research, publication and comprehensive reference/semantic acceptance gates. This increment does not complete the application.


## Transactional glossary import and policy-driven re-review

[Import and review verification](POLICY-IMPORT-REVIEW-VERIFICATION.md) records retained UTF-8 CSV/TSV/JSON inputs, explicit field mapping, duplicate/conflict reports, all-row validation, stale-preview rejection, atomic collection/provenance/queue acceptance, bounded term rendering and exact review-policy attribution. Applicable changes automatically queue reviews without modifying translations or Ready history. Instructions changed during first translation are captured by the ensuing review; reselecting a superseded policy reactivates its retained review request. Queued superseded policy reviews remain recorded; active reviews retain their original inputs and receive visible freshness labels.

[A 100,001-entry import](evidence/policy-import-scale.json) retained the final entry without a product cap. [The isolated real CLI review](evidence/live-policy-review.json) verified the new policy, complete reference source, unchanged accepted work and backup integrity. The working reference library's glossary and style were untouched.

The initial controlled update and isolated verification preserved [264 accepted heads](evidence/policy-import-restart.json). The final update preserved 270 accepted heads, 541 completed processing steps, the complete source manifest, the pending mapping proposal and zero Ready marks. [Final restart evidence](evidence/policy-generation-restart.json) records identical retained state; the original run resumed after 134 completed passages. [Read-only live inspection](evidence/reference-policy-import.json) checks every source/editor row and the new controls without changing glossary, style or text.

The regression passes 306 Python tests and 77 Playwright browser tests; TypeScript, production build, Ruff and whitespace checks pass. [Editor scale evidence](evidence/policy-import-editor-scale.json) records 967.6 ms warm passage navigation with 11 mounted rows in the 20,000-passage corpus.

Portable policy drafts and browser-session recovery, richer undo/conflict merging, full large-glossary editing performance, guideline presets and complete impact-navigation remain required. Other application gates remain as listed above; this increment does not certify the complete product.

## Portable policy drafts and explicit conflict merging

[Policy-draft verification](POLICY-DRAFT-VERIFICATION.md) covers library autosave of unfinished glossary/guideline content, IndexedDB journals, new-browser recovery, legacy migration, exact retry identities, duplicated browser clients, composition-safe navigation and reviewed three-way field merging. Applying a complete policy commits its revision, review queue and draft completion atomically. Drafts and merge previews preserve their original bases and belong to validated portable backups.

The full regression passes 314 Python and 85 browser tests, with eight policy-draft browser cases repeated after the final recovery-acknowledgement fix. [A 100,001-entry unfinished draft](evidence/policy-draft-scale.json) saved and restored every field without applying a policy revision. [The editor scale check](evidence/policy-draft-editor-scale.json) records 943.4 ms warm navigation with 11 mounted rows.

The controlled application update preserved 284 accepted translations, 571 completed steps, the complete source manifest, pending mapping proposal and zero Ready marks. [Restart evidence](evidence/policy-draft-restart.json) records identical retained state; the original pipeline resumed after 142 completed passages. [Live inspection](evidence/reference-policy-draft.json) checks all source/editor rows and recovery controls without changing policy collections, drafts, style or text.

Full large-glossary GUI performance/indexing, richer recovery-history management, guideline presets and complete impact navigation remain. Other application gates above remain open.


## Rendered policy editing and complete reference processing

[Policy-editing verification](POLICY-EDITING-VERIFICATION.md) records multiline Unicode prose and local undo/redo across fields, references, term lifecycle, conflict merges and saved revisions. Undo restores the appropriate panel, paged term and Unicode selection. Applied changes are reversed through drafts and explicit compensating revisions. Browser-client undo history persists through reload and is kept separate from externally changed policy revisions. The full portable draft content remains in the library; portable undo stacks and recovery-history browsing remain separate work.

[Reference completion](REFERENCE-COMPLETION.md) records all 146 original passages, 292 accepted pairs, 292 AI reviews and 146 KVP revisions. All 585 consumed CLI executions requested Astra/xhigh with the complete source retained. The audit validates immutable source/token/alignment relationships and every artifact hash. Eight AI findings remain for review; zero passages are human Ready and the existing mapping proposal remains pending. Final linguistic, extraction and publication acceptance remains open.

The long-document regression now also requires the late editor passage to remain in the viewport before switching. View transitions finish in sequence; target centering uses measured logical positions instead of native scrolling at very large offsets. [Reader timing evidence](evidence/policy-editing-reader-scale.json) retains the unchanged navigation, search and input/selection budgets.
