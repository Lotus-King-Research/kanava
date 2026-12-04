# Kanava

A local Tibetan translation workbench. A project holds one source text, its derived source editions, and independently editable translations. The product lineage is BuddhistCat → LopenLing → Pairs → Kanava.

**Implementation is in progress.** [SPEC.md](SPEC.md) defines the full scope; [the implementation ledger](docs/IMPLEMENTATION.md) records current evidence and remaining work. The complete product has not yet passed all acceptance gates.

## Completion workbench update

The **Library** has a List and a Table layout; New project, with its three ways in (a Tibetan text, a Golden Edition, completed work), is its own action in both. The Table separates text present, accepted translations, Ready, open notes, and processing issues; each row has Open and Project settings, and expands for edition counts, attributed token reporting and project details. Close with × or Escape to return to the same workbench position and selection. The [structure record](docs/STRUCTURE-20261204.md) describes the levels (bar, mode, place, dialog), the complete menu, the one Settings place and the names every surface shares.

Agents can read the same overview with `GET /api/library/desk?ids=PROJECT_ID,...&overview=true` (at most 40 project IDs per snapshot). Coverage uses current editions of the selected source and the editor's policy-aware Ready checks. Open threads include unresolved editorial and research roots across all project source versions, excluding replies. Per-project token totals remain available through `GET /api/projects/PROJECT_ID/token-usage`; missing reports remain unknown.

The [passage conversation record](docs/PASSAGE-CONVERSATION-20261119.md) turns the inspector's Review tab into the passage's conversation. A sentence says where the passage stands; a new thread starts at the top and asks the translator only when you say so; open threads follow, newest first, each saying whose turn it is. A review finding is a thread from the reviewer, with its suggested wording as the change it would make, and each earlier round is told from the finding to the revision and the next verdict. The editor's final pass arrives as its own threads, notes and their comments are threads, and resolved ones fold to a line. The foot says what is open by whose turn it is and what Ready acknowledges. Notes folds into Review, so the inspector has three tabs.

The [GUI polish record](docs/GUI-POLISH-20260925.md) goes over every screen after the six interface stages. The accent is now gold (`#B8913A`), with dark text on gold fills and gold text that reads in both themes. Rules, buttons and hovers inside dialogs, menus and popovers step from their own surface, so dividers there are visible again and daylight dialogs are lit rather than shaded. Labels, quiet buttons and icons line up on shared edges, and the current mode's and tab's marks lie on their rules. In a narrow window the inspector is a sheet under the bar again, and the Reader marks the passage you went to with the editor's band. The passage number starts level with the top of its Tibetan, the translation being edited has no rule under it, the Contents rail's map is a miniature of the text rather than a bar, the rail can be collapsed to its strip and brought back, and the bar is 4 px taller so its title has air under the window's edge.

The [home comforts record](docs/HOME-COMFORTS-20260925.md) makes Kanava a place of its own. It installs as its own window from Chrome, Edge or Safari, with a Dock icon (the letter ཀ in the palette's colours), and when its server is stopped the window says so and reconnects by itself. A daylight theme, derived from the same three colours, sits beside the dark default in Appearance, or follows the system. Focus mode (⌘.) hides the bar and the rail, holds the passage you are working on at one line and dims the rest, and every key still works inside it. Tibetan in labels, fields and mixed text is Noto Serif Tibetan at about 1.3× the Latin beside it, with no stack cut off, and every icon is on one 20-unit grid with one 1.5 px stroke. This is stage 6, the last stage of the interface roadmap.

The [bar and desk record](docs/BAR-AND-DESK-20260924.md) gives Kanava one 48 px bar. It names the text, its edition and how many passages are Ready; it holds Translate · Read · Publish; and it shows what the AI is doing, with Retry when work is blocked, and one save state. A left outline rail shows the headings, a map of every passage coloured by its state, and where you are. The Library opens with a Continue card and shows, for every text, both titles, progress per edition, when it was last edited and its processing. The Reader shows the text alone, with review state on hover or on demand, and verse grouped into stanzas. Edits save themselves, and hashes and IDs wait behind Details. This is stage 5 of the interface roadmap.

The [command layer record](docs/COMMAND-LAYER-20260924.md) makes Kanava keyboard-first. ⌘K lists every command with its keys, ⌘P goes to a passage, a text or a glossary term, and ⌘[ and ⌘] return across jumps. Esc in a translation lifts you to its passage, where single keys review it: F for its findings, R for Ready and ] for the next unresolved passage. F6 moves between the bar, the text and the inspector in one keystroke. ⌘F finds in the text with scope chips and counted filters, and an empty result offers the way back. Formatting appears over a selection, tooltips show their keys after half a second, and every form dialog opens on its first field. This is stage 4 of the interface roadmap.

The [passage inspector record](docs/PASSAGE-INSPECTOR-20260924.md) makes the right-hand pane an inspector of the selected passage: Review, Words, Notes and History tabs with counts, the passage and its translation in the header, and Ready in the footer. Glossary and guideline collections open full-screen, and Appearance, Processing, Backups, the dictionary catalogue and the project's notes open as dialogs. The text block keeps a fixed measure, so opening, closing or switching the inspector changes no line break. Words answers a selection at once with its counterpart, glossary terms, dictionary entries and earlier translations, looking an English selection up by its aligned Tibetan. This is stage 3 of the interface roadmap.

The [quiet pair rows record](docs/QUIET-ROWS-20260924.md) leaves the text as the only thing on the page. Each passage shows its state as a glyph in the gutter, told apart by shape, with marks for AI findings and notes, and its tools float above its first line only while it is hovered, focused or active. Lines of a stanza and items of a list sit close, one-line rows fall from 108 to 56 px, and word boundaries are edited on the Tibetan line itself. The editor and the Reader now name passage states alike. This is stage 2 of the interface roadmap.

The [design system record](docs/DESIGN-SYSTEM-20260924.md) derives every interface value from one token layer: four text steps and two display steps in whole pixels, a 4 px spacing grid, three control heights and one chrome height, so the bar, toolbar and pane headers share one rule. Stylelint rejects values outside the tokens. This is stage 1 of the interface roadmap.

The [latest QC pass](docs/WORKBENCH-QC2-20260921.md) fixes reopened-form recovery, concurrent glossary edits and archived-project translator work.

The [pair Versions timeline](docs/TRANSLATION-VERSIONS-20260921.md) exposes every saved translation, including autosaves, in a left-side pane with exact string hashes, timestamps and AI/human attribution.

The [pair annotation update](docs/PAIR-ANNOTATIONS-20260920.md) connects every pair to the shared Notes system, with threaded comments, reviewer/translator assignment, distinct completion and closure states, and automatic attributed AI drafts.

The [Glossary pane refinement](docs/GLOSSARY-PANE-20260920.md) puts project collection choice, quick word entry, table editing, attributed Padma reference search, and actionable recovery in one consistent pane. Icon tooltips now appear after half a second, with their keys.

The [glossary table editor](docs/GLOSSARY-TABLE-20260920.md) opens collections across the editor area, with eight deliberate columns, automatic saving, expanding spreadsheet paste, row undo and conflict recovery.

The [two-level navigation update](docs/TWO-LEVEL-NAVIGATION-20260920.md) replaces the sidebar with searchable Library navigation and an application menu. The editor has one icon toolbar; passage styling belongs to each pair.

The continuous editor now uses a quiet icon action rail, reversible word-boundary/alignment tools, compact pair spacing and reduced-motion-aware transitions. See the [pair-row refinement and verification record](docs/PAIR-FLOW-20260919.md).

The subsequent [QC pass](docs/QC-20260919.md) fixes draft/recovery races, independent note journals, annotation validation and pinned bibliography exports, with 373 backend and 131 browser tests passing.

The [19 September verification record](docs/COMPLETION-VERIFICATION.md) covers editorial notes and Pedurma, bibliography and witnesses, edition/archive management, cross-edition search, portable workspace choices, guideline presets and recovery history, phonetic drafts, unsaved publication previews and cancellable export tasks. Processing and translation histories use bounded pages. Rich policy prose retains bold, italic and link ranges with undo; keyboard commands guard composition and exact suggestion/Ready identities. Large-glossary editing and both literal and policy-aware approximate memory retrieval have measured scale evidence.

The [reference review package](docs/REFERENCE-REVIEW-20260919.md) contains unapplied editorial decisions. The original reference library was not edited. Human Ready decisions and successful fresh live research remain separate acceptance gates; the live research check encountered a CLI account usage limit. The ledger identifies other unverified specification work rather than declaring every gate complete.

## Run locally

Requires Python 3.12+, uv, and Node.js 20.19+ or 22.12+.

```sh
uv sync --extra dev
npm ci
npm run build
npx playwright install chromium
uv run kanava
```

Open [Kanava on this computer](http://127.0.0.1:8743). The default library is `~/.local/share/kanava`; use `uv run kanava --library /path/to/library --port 8743` to choose another library. The server binds to loopback only.

For interface development, run `uv run kanava` and `npm run dev` in separate terminals. Vite proxies local service requests from port 4173 to port 8743.

## Agent workflow

For hosted Kanava, establish a [persistent agent connection](docs/AGENT-ACCESS.md) once. The installed CLI then discovers the saved account and library profile in fresh sessions, across projects, without a browser login or per-command token exports. Start with `kanava agent connection-status` and `kanava agent api-get /api/projects`. Use `--no-profile` when intentionally working against a local server instead of a saved hosted default.

With Kanava running, the agent CLI uses the selected local or hosted HTTP API and writes the same native projects, policies, translations and reviews displayed by the interface:

```sh
uv run kanava agent translate --url https://www.lotsawahouse.org/bo/... --policy /path/to/policy.json --operation-id unique-import-id
uv run kanava agent start PROJECT_ID --policy /path/to/policy.json --operation-id unique-workflow-id
uv run kanava agent schema
uv run kanava agent schema DraftSave
uv run kanava agent status PROJECT_ID
uv run kanava agent wait PROJECT_ID --timeout 60
uv run kanava agent control JOB_ID pause
uv run kanava agent passage EDITION_ID SEGMENT_ID
uv run kanava agent save-draft EDITION_ID SEGMENT_ID --input /path/to/draft.json
uv run kanava agent accept-proposals PROPOSAL_ID --operation-id correction-id
uv run kanava agent alignments EDITION_ID SEGMENT_ID
uv run kanava agent accept-alignment REQUEST_ID --operation-id mapping-id
uv run kanava agent commit EDITION_ID SEGMENT_ID --operation-id commit-id --expected-sequence DRAFT_SEQUENCE --expected-parent-revision PARENT_REVISION --reason "Resolve selected review finding"
```

`translate` imports a new source. New projects generate the Readable translation by default. Pass `--word-translation` to `translate` or `prepare` during setup to include the Word translation. The project retains that choice. `start` uses the selected source and active translations of an existing project. Supply a native `PolicyInput` JSON file containing the exact glossary and full guidelines. The CLI retains that file, installs and selects its policy before processing, and excludes unrelated shared policies. Reuse the operation ID for a retry; changing its input is rejected. `control` also supports `resume`, `retry` and `cancel`.

For a review correction, inspect `passage` and explicitly choose proposal IDs. `accept-proposals` applies only those suggestions to the draft and queues alignment when needed. Inspect the resulting `alignments`, explicitly accept a suitable mapping, then `commit` the guarded draft to queue a fresh AI review. Each mutation takes its own operation ID for safe retry. These commands do not choose suggestions or grant human Ready. `commit` requires the exact draft sequence and accepted revision inspected by the caller; retries keep those same guards. `schema` lists the server’s native request models, and `schema NAME` returns a complete JSON Schema including nested definitions through the authenticated API. When a finding has no suitable proposal, `save-draft` accepts a native `DraftSave` JSON file containing `client_id`, `operation_id`, exact `expected_sequence` and `expected_parent_revision`, `text`, and the intended alignment, marks, source snapshot and provenance. It validates the contract and preserves those supplied guards; stale writes fail instead of refreshing the base. The JSON operation ID identifies the saved operation and its retries. An unaligned draft uses the same alignment and commit sequence.

Agent commands process four passages concurrently by default; `--parallel 1` through `--parallel 16` controls the bound. Existing interface and direct API defaults remain one passage at a time. Every passage retains its own validated translation, review, retry and cancellation checks.

Use `--batch-size PASSAGES` with `prepare`, `translate` or `start` to set the maximum group size. Projects set to batch processing also group compatible queued reviews. Compatible batches share identical source and policy content. The worker can split a batch when the complete request exceeds the context limit or times out, and retains valid passages before retrying invalid members.

`kanava agent usage [PROJECT_ID]` reports input, cached and uncached input, and output tokens by operation. Each model attempt counts once, including retries and batches. Totals show which counts the provider did not report. External review usage is attached to each [review or verification session](docs/EXTERNAL-REVIEW.md).

Commands return JSON and nonzero exit status for errors, an expired wait or `revision_required`. `status` reports accepted coverage, current AI reviews, phonetics, remaining work and findings. AI reviews retain the applicable editorial notes; changing a relevant note requires a fresh review through the existing process operation. A current attributed AI review with `changes_requested` blocks readiness and requires revision; `uncertain` readings or provisional-use flags may remain explicit for human review. `ready_for_review` means machine stages are complete without material defects requiring revision; it never grants human **Ready**. The [development mandate](AGENTS.md) applies to future changes; the [API catalogue](docs/API-FIRST-CATALOGUE.md) identifies remaining agent workflows.

### Run mechanical work directly

```sh
kanava agent prepare --text source.txt --policy policy.json --operation-id prepare-book
kanava agent status PROJECT_ID
kanava agent control JOB_ID resume --expected-state paused
kanava agent phonetics-generate SOURCE_EDITION_ID SEGMENT_ID
kanava agent api-get '/api/dictionaries/lookup?q=QUERY'
kanava agent api-get '/api/corpus?q=QUERY'
kanava agent export PROJECT_ID --input publication.json --format pdf --operation-id export-book --output book.pdf
```

Use `prepare --url` for a Lotsawa House source. `prepare` retains the source and installs its policy with translation paused. The explicit resume starts the model stages. `status` validates the retained manifest and reports exact coverage. Direct phonetics uses the existing Tibetan word snapshot and the bundled BoPhono Lotus King Translation (LKT) scheme. Saved phonetic revisions retain their scheme and provenance. Generating LKT over a human-corrected passage creates a comparison candidate.

Encode dictionary and corpus queries as URL parameters. For export, supply a native `PublicationRequest` JSON file with the source edition, layout, mode and translation edition when required. The CLI submits the native render task, checks the downloaded output hash and returns its identifiers. Repeat the same command after a timeout to resume the download. The final publication checks apply to CLI exports. Use `review-collect` to assemble [external review evidence](docs/EXTERNAL-REVIEW.md#source-reading-reveal-decision).

Use [Tibetan concordance](docs/CONCORDANCE.md) to compare wording and grammatical constructions across a locally indexed Dzogchen corpus. Agents can pin exact hits in a source-stage review context.

## Golden Edition

In **New project → Golden Edition**, enter a BDRC work ID or supply identified Unicode witnesses. Record the opening and closing readings when the digital copy includes material outside the work. A facsimile can stay as evidence or supply Unicode through its PDF text layer. Image-only facsimiles can be paired with a page-checked transcription.

Choose a faithful base, a base with documented exceptions, or an eclectic edition. The same preparation supports fully automated execution and editor checkpoints. The verifier records its witness checks, the reading agent selects attested readings, and a separate review checks the resulting choices before freezing. Use the existing Notes for passage discussion, including while agents run.

**Start translation project** activates the frozen Golden Edition in the same project. Its passage evidence includes exact witness slices, source locators, the recorded decisions and the original source Notes. **Source readings** opens that evidence in the editor. Native translation and review requests, and source-first external review, receive the same evidence for the translation's pinned source version. Install the selected glossary and guidelines before starting translation.

## Model execution

Use **Settings → Models** to refresh the library catalog from the installed providers or add model names and reasoning levels manually. Choose Primary, Secondary and Tertiary once, then assign each role to a slot. Codex accepts Sol only. Gemini accepts Hydrogen, Carbon and Neon for review. Claude Code is available to all roles except when signed out. Astra and Fable are excluded from discovery, manual choices and execution. Kanava resolves the slot before each new attempt, including retries and queued work. Completed attempts retain their original model evidence. A retired selection needs a replacement in Settings. The local API exposes the same controls through `GET/PUT /api/settings/models` and `POST /api/settings/models/refresh` with the current settings version.

Claude Code requires its own subscription sign-in on the Kanava host. See [hosted setup](docs/HOSTED-ACCOUNTS.md).

Kanava uses Codex CLI 0.166.0 or later with the existing ChatGPT login and delegation disabled. Source text and selected translation context are sent to the assigned provider. Model inputs, schemas, outputs, logs and validation results are retained in the library.

Import starts a persistent queue for model segmentation, offline Botok word tokenization, multi-edition translation/alignment, LKT phonetics, policy checks and AI review. Manually accepted revisions also queue their own attributed review. In **Review & suggestions**, **Fix with AI** queues one correction and a fresh review of the resulting passage. **Auto-fix** in New translation or Projects and editions repeats the cycle for passages whose current AI review requests changes, with a default of three rounds and a limit of one to five per passage and edition. It stops when the reviewer passes the correction, cannot give a definite result, or the limit is reached. Unresolved findings remain visible and human Ready stays explicit. Agents can use `kanava agent fix-passage` or enable the cycle at import with `--auto-fix [ROUNDS]`. Runs support pause, cancel and resume with retained attempts. Research commands and proposed alignment repairs share the queue and can run between completed translation passages. Saved text and word corrections schedule mapping proposals for explicit acceptance; they never rewrite the saved words. Find examples searches the local corpus and all retained translation versions without a model call.

The workbench includes attributed research history, exact suggestion decisions, translation memory, source examples and correction of phonetic revisions. Padma dictionaries support background acquisition, offline lookup, remembered source filters, retained versions and attributed AI research references. Automatic/manual portable backups and validated restore are available from the library sidebar. Publish selects source and translation editions, all five layouts, note inclusion, draft/final status, and publication typography. Saved previews and downloads retain immutable text, style and font snapshots. HTML, editable Word, PDF, text and Markdown are available. Reader presents the whole text continuously with five layouts, a heading outline, passage navigation, visible review state, and saved reading positions. The paired editor also presents continuous text, with retained passage positions, cross-passage undo/redo, rich recovery and Tibetan composition handling. Source correction opens a paired inline draft with its retained base, autosave/recovery, undo, split/join controls and a segment preview. Finishing advances a derived source edition, records exact source correspondence, and starts fresh translation editions; earlier translations remain bound to their original source version. Inline word-boundary corrections retain new human snapshots without changing source text. Other translation editions can compare and explicitly adopt the preferred word grouping, with automatic mapping proposals and retained undo. AI/human review findings and exact suggestions refresh without replacing active mapping inputs; late responses stay bound to their original edition. Tibetan/translation selections highlight their exact counterparts; relationship edits autosave as drafts and support undo, explicit transliteration tags and validated revision acceptance. The editor and reader search source, translation and anchored annotations, filter passages by review/draft/alignment/policy state, and navigate previous/next unresolved passages with retained search preferences. Initial translation uncertainties and structural notices are visible during review and Ready acknowledgement. Remaining acceptance work is tracked in the ledger.

Glossary and guideline collections can be shared across selected projects, scoped to a project or edition, duplicated, retired and exported. Their history supports comparison and restoration as a new revision. The panels expose term status, ordering, aliases, target language and references; unfinished edits autosave as portable library drafts, with IndexedDB journals and explicit recovery in a new browser. Conflicting policies compare the original, local and saved fields; independent edits combine while conflicts require a choice. The merged result remains a draft until a policy revision is saved. Definitions, contexts, rationales, reference passages and guidelines use rendered multiline prose. Undo/redo follows edits across fields and terms, preserves local history through reload, and turns reversal of a saved change into a draft for an explicit compensating revision. Committed revisions and shared-collection choices also belong to the portable library. CSV/TSV and JSON imports retain original inputs, expose field mapping and duplicate/conflict reports, and append or create a collection in one reviewed transaction. Applicable policy changes automatically queue revision-bound reviews; older review inputs remain visible, and resulting suggestions require an explicit acceptance decision.

## Persistence

SQLite transactions retain immutable source artifacts, text versions, segmentation manifests, token snapshots and accepted translation revisions. Original sources are never edited in place. Inline edits are durable drafts until alignment passes structural validation. Suggestion application uses exact edition/revision/range identities. Only an explicit human action marks a revision Ready.

Backups default to an hourly interval when the library has changed, in a sibling directory outside the live library. Automatic restore points share unchanged blocks in `automatic.kanava-store`. Manual backups and downloads remain standalone `.kanava` archives. See [offline recovery](docs/BACKUP-VERIFICATION.md) for recovery from the store alone. The Backups panel controls the directory and interval, shows failures, downloads portable archives, and restores to a new library. Restore preserves immutable history, pauses copied processing, and verifies source/translation integrity and all required resources. To open a restored library, launch Kanava with `--library /path/to/restored-library`.

Bundled Noto Serif Tibetan, Lora and EB Garamond fonts include their licenses and pinned acquisition hashes under `frontend/public/fonts`. Appearance controls and generated initial CSS share the registry in `kanava/appearance.py`; the interface derives its type scale, spacing, control heights, surfaces and motion from it in `frontend/src/styles/tokens.css`. Global preferences inherit into project settings and separate editor, reader, and publication overrides. The Appearance panel exposes inheritance, live previews, named presets, portable import/export, and conflict recovery. Publication HTML, DOCX and PDF rendering consume the same typography and physical-page controls. Editor and reader reflow preserve logical text anchors and native selections as these controls change.

## Verification

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npx playwright install chromium
npm run test:e2e
```

Browser tests run an isolated temporary library containing explicitly labeled fixtures. They do not add fixture translations to the user's library. Generated JSON schemas are under `schemas/`; regenerate them and initial CSS with `uv run python scripts/export_contracts.py`.

Completed-work migration: `kanava agent completed-inspect`, `completed-validate`,
`completed-import`, and `completed-export` operate through the native API. See the
[bounded Blazing Lamp contract and supervisor runbook](docs/COMPLETED-PACKAGES.md)
for exact input mapping, original-package export versus native backups, and remaining verification limits.

External review of existing drafts: `kanava agent review-*` retains four-part decisions, exact evidence, authorized corrections and separate verification in the existing Review/Notes panes. See the [external review runbook](docs/EXTERNAL-REVIEW.md). Human Ready and publication guards are unchanged.
