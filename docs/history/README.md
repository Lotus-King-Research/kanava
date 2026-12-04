# History

Dated change records and verification records, kept as they were written; only relative links were adjusted when they moved here on 4 December 2026. They describe Kanava at their date, and many designs in them were replaced later. For how Kanava works now, read the [living documents](../README.md). [evidence/](evidence/) holds the machine-readable evidence and screenshots they cite.

## September 2026: specification and the first workbench

- [REFERENCE-IMPLEMENTATIONS.md](REFERENCE-IMPLEMENTATIONS.md): 14 Sep. The reference implementations (Poise, Confab, Pairs, Padma, bophono, Codex CLI) inspected to inform SPEC.md.
- [APPEARANCE-VERIFICATION.md](APPEARANCE-VERIFICATION.md): 14 Sep. The appearance registry driving global, project, editor, reader and publication layers.
- [CLI-VERIFICATION.md](CLI-VERIFICATION.md): 14 Sep. The first live Codex CLI request, a word tokenization. Now: [TRANSLATION-WORKFLOW.md](../TRANSLATION-WORKFLOW.md#models).
- [DICTIONARY-VERIFICATION.md](DICTIONARY-VERIFICATION.md): 14 Sep. All 21 Padma dictionaries downloaded, verified against pinned blobs and indexed.
- [EDITOR-VERIFICATION.md](EDITOR-VERIFICATION.md): 14 Sep. The continuous paired editor and reader viewport.
- [PUBLICATION-VERIFICATION.md](PUBLICATION-VERIFICATION.md): 14 Sep. Publication capture as one immutable document, and its rendering.
- [READER-VERIFICATION.md](READER-VERIFICATION.md): 14 Sep. The continuous Reader with five layouts and Draft or Ready state.
- [BACKUP-VERIFICATION.md](BACKUP-VERIFICATION.md): 14 Sep, extended 3 Dec (#174). Portable backups, validated restore and automatic restore points. Now: [OPERATIONS.md](../OPERATIONS.md#backups).
- [ALIGNMENT-VERIFICATION.md](ALIGNMENT-VERIFICATION.md): 15 Sep. Human word-boundary snapshots and occurrence-specific counterpart highlighting.
- [MANUAL-REVIEW-VERIFICATION.md](MANUAL-REVIEW-VERIFICATION.md): 15 Sep. AI review queued atomically with each manually accepted revision.
- [PASSAGE-SEARCH-VERIFICATION.md](PASSAGE-SEARCH-VERIFICATION.md): 15 Sep. Search scopes, passage filters and unresolved navigation.
- [POLICY-DRAFT-VERIFICATION.md](POLICY-DRAFT-VERIFICATION.md): 15 Sep, wording updated 4 Dec (#239). Durable glossary and guideline drafts and explicit conflict merging.
- [POLICY-EDITING-VERIFICATION.md](POLICY-EDITING-VERIFICATION.md): 15 Sep. Rendered policy prose with undo.
- [POLICY-IMPORT-REVIEW-VERIFICATION.md](POLICY-IMPORT-REVIEW-VERIFICATION.md): 15 Sep, updated 4 Dec (#239). Glossary imports and the reviews a policy change queues.
- [POLICY-MANAGEMENT-VERIFICATION.md](POLICY-MANAGEMENT-VERIFICATION.md): 15 Sep. Shared, project and edition collections and their revisions.
- [REALIGNMENT-VERIFICATION.md](REALIGNMENT-VERIFICATION.md): 15 Sep. Automatic word-link proposals after saved edits.
- [SOURCE-EDITING-VERIFICATION.md](SOURCE-EDITING-VERIFICATION.md): 15 Sep, updated 4 Dec (#196). Source-edition drafts with split and join lineage.
- [WORD-ADOPTION-VERIFICATION.md](WORD-ADOPTION-VERIFICATION.md): 15 Sep. Adopting a preferred word grouping, and live review findings.
- [REFERENCE-COMPLETION.md](REFERENCE-COMPLETION.md): 15 Sep. The complete 146-passage reference machine run and its retained-data audit.
- [IMPLEMENTATION-HISTORY-20260915.md](IMPLEMENTATION-HISTORY-20260915.md): the development ledger through 15 Sep.
- [COMPLETION-VERIFICATION.md](COMPLETION-VERIFICATION.md): 19 Sep. The completion workbench: editorial notes and Pedurma, editions, project search, policy recovery, phonetic editing, publication tasks, with scale evidence.
- [COMPLETION-SUMMARY.md](COMPLETION-SUMMARY.md): 19 Sep. The handoff of that completion work.
- [IMPLEMENTATION.md](IMPLEMENTATION.md): the implementation ledger as last updated on 25 Sep. Open work is now tracked in GitHub issues ([../README.md](../README.md)).
- [PAIR-FLOW-20260919.md](PAIR-FLOW-20260919.md): 19 Sep. The continuous pair rows' action rail, word-boundary tools and spacing.
- [QC-20260919.md](QC-20260919.md): 19 Sep. QC of the completion build: draft and recovery races, note journals, annotation validation.
- [REFERENCE-REVIEW-20260919.md](REFERENCE-REVIEW-20260919.md): 19 Sep. An unapplied assistant review package for the reference text, not a human decision.
- [GLOSSARY-PANE-20260920.md](GLOSSARY-PANE-20260920.md): 20 Sep. The collection-first Glossary pane. Replaced by the one Glossary editor (#202): [PRODUCT.md](../PRODUCT.md#glossary-and-guidelines).
- [GLOSSARY-TABLE-20260920.md](GLOSSARY-TABLE-20260920.md): 20 Sep, note added 4 Dec (#202). The eight-column glossary tables.
- [PAIR-ANNOTATIONS-20260920.md](PAIR-ANNOTATIONS-20260920.md): 20 Sep. Pair annotations and the shared Notes system.
- [TWO-LEVEL-NAVIGATION-20260920.md](TWO-LEVEL-NAVIGATION-20260920.md): 20 Sep. Two rows instead of the sidebar. Replaced by the one bar and the structure of 4 Dec: [PRODUCT.md](../PRODUCT.md#levels).
- [NOTE-ASSIGNMENT-20260921.md](NOTE-ASSIGNMENT-20260921.md): 21 Sep. Optional reviewer and translator assignment of notes.
- [PAIR-CONTEXT-QC-20260921.md](PAIR-CONTEXT-QC-20260921.md): 21 Sep. QC of pair rows and context panes: saved-draft recovery, selection and pane state.
- [TRANSLATION-VERSIONS-20260921.md](TRANSLATION-VERSIONS-20260921.md): 21 Sep. Every saved translation version, autosaves included, in a timeline.
- [WORKBENCH-QC2-20260921.md](WORKBENCH-QC2-20260921.md): 21 Sep. Second workbench QC: reopened-form recovery, concurrent glossary edits, archived projects.

## The interface roadmap, 24–25 September 2026

Stages 1–6 of the UI roadmap (#4), then the polish pass. Their result is described in [PRODUCT.md](../PRODUCT.md); the structure of 4 December replaced their menus, dialogs and the inspector's Notes tab.

- [DESIGN-SYSTEM-20260924.md](DESIGN-SYSTEM-20260924.md): stage 1 (#5). One token layer and its Stylelint enforcement.
- [QUIET-ROWS-20260924.md](QUIET-ROWS-20260924.md): stage 2 (#6, #2). State glyphs in the gutter and tools that appear on hover.
- [PASSAGE-INSPECTOR-20260924.md](PASSAGE-INSPECTOR-20260924.md): stage 3 (#7, #1). The passage inspector and a fixed text measure.
- [COMMAND-LAYER-20260924.md](COMMAND-LAYER-20260924.md): stage 4 (#8, #3). The command registry, ⌘K, ⌘P, passage level and the find bar.
- [BAR-AND-DESK-20260924.md](BAR-AND-DESK-20260924.md): stage 5 (#9). One bar, the processing chip, one save state, the Contents rail and the Library as a desk.
- [HOME-COMFORTS-20260925.md](HOME-COMFORTS-20260925.md): stage 6 (#10). The installable window, Daylight, focus mode, Tibetan in the interface, one icon grid.
- [GUI-POLISH-20260925.md](GUI-POLISH-20260925.md): the polish pass (#17) and the gold accent.

## October–December 2026

- [API-FIRST-PROOF.md](API-FIRST-PROOF.md): 2 Oct. The native edition-to-translation proof on a Patrul Rinpoche text, through the agent CLI.
- [COMPLETED-PACKAGES.md](COMPLETED-PACKAGES.md): 5 Oct, last updated 4 Dec (#231). The Blazing Lamp migration contract, the three further packages and their verification. Now: [COMPLETED-WORK.md](../COMPLETED-WORK.md).
- [PASSAGE-CONVERSATION-20261119.md](PASSAGE-CONVERSATION-20261119.md): 19 Nov. The inspector's Review tab becomes the passage's conversation, and Notes folds into it.
- [STRUCTURE-20261204.md](STRUCTURE-20261204.md): 4 Dec (#191, #202). One structure: levels, one menu, one Settings, one name for each thing, and the one Glossary editor. Now: [PRODUCT.md](../PRODUCT.md).
- [TRANSLATION-MEMORY-20261204.md](TRANSLATION-MEMORY-20261204.md): 4 Dec (#196, #251). Carrying unchanged English across source corrections. Now: [TRANSLATION-WORKFLOW.md](../TRANSLATION-WORKFLOW.md#source-corrections-keep-unchanged-english).
