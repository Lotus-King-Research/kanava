# Glossary pane — 20 September 2026

The pane now centres on the project’s glossary rather than the underlying combined policy-draft machinery. Navigation and pane heading both say **Glossary**. The existing eight-column table remains the main editing workspace.

## Main workflow

The selected collection and its project-use status lead the pane. Choosing a project or shared glossary persists a project-level choice. A new collection, or a duplicate including incomplete rows, is created and selected in one atomic, replay-safe operation. Existing edition-specific overrides remain supported; guidelines are not replaced by changing the glossary.

Quick entry initially shows only Tibetan and English. Enter or the plus icon adds the word. The other six supplied columns are behind a smoothly reversible disclosure. Unsubmitted input stays in browser recovery; confirmed additions are immediately saved in the glossary. A lost acknowledgement reuses its exact operation identity rather than adding a duplicate. Input typed during an earlier addition remains available for the next explicit addition.

The prominent table control opens the full editor-area table, which still autosaves. Search-result table icons open the exact entry, not an arbitrary first row. Closing the table restores the translation editor.

## Search and Padma

The pane searches this collection or all collections by literal, Unicode case-insensitive matches in the eight columns. Incomplete glossary rows are included. Results identify their source collection and are returned in bounded pages.

All 21 entries in the retained Padma catalog appear in a separately labelled reference group. Installed sources support Tibetan, Wylie and definition search with retained resource hashes and entry identities. Missing sources are labelled, not silently skipped or treated as empty dictionaries. The download icon queues that exact source; reference management remains available.

Selecting a Padma reference does **not** replace the project glossary or enforce dictionary prose as a preferred rendering. Copying a reference prepares quick entry with its Tibetan, definition and provenance; English is left for an explicit translation decision. No Padma download or live model request was made during this implementation pass.

## Recovery and advanced settings

The unfinished-draft notice is a recovery link. The older draft application path now saves complete terms and keeps unfinished rows in the collection table. Empty Tibetan or English cells no longer invalidate the entire collection. Earlier immutable draft records, local recovery and conflict checks are retained. A stale revision still requires comparison; it is not silently overwritten.

Advanced is collapsed by default and groups collection management separately from history/recovery. Earlier settings and draft editing remain in an explicitly secondary section, with compact icon commands retaining their accessible names and existing behaviour.

## Help, motion and accessibility

The information icon next to **Glossary** switches only the pane content to an explanation of its premise and workflow. The normal form stays mounted, so quick-entry text survives the round trip. The information control remains available to switch back, and the previous pane scroll position is restored.

Icon controls use consistent delayed tooltips: 1,100 ms before showing, followed by a small opacity transition. Pointer activation, scrolling and Escape dismiss the tooltip. Labels are retained for keyboard and assistive-technology users; existing pair icons use the same timing rather than their older, faster pseudo-element tooltip. Reduced-motion preferences are respected.

The optional quick-entry fields and Advanced sections use measured reversible disclosures rather than abrupt hide/show. Collection, word, management, and history actions have separate labelled groups.

## Verification discipline

Regression tests cover project selection and its optimistic lock, literal cross-collection search, installed synthetic Padma references and immutable attribution, empty-row recovery, quick-entry interruption/replay, exact table-row navigation, keyboard entry, tooltip timing, and atomic duplication including incomplete rows. Existing metadata/draft tests navigate deliberately into Advanced; content, conflict and undo assertions remain intact.

The prior test expecting blank-row application to fail was changed to assert the new required behaviour: the collection applies without incomplete terms gaining authority, and the exact unfinished row remains editable. Repeated cross-project search fixtures use distinct words or explicit project identity so the tests do not mistake valid matches in another fixture for duplicate writes.

The full regression checkpoint is recorded in the evidence manifest. Subsequent singular/plural word-count copy and create-dialog handoff corrections are recorded separately and checked by the focused navigation suite and final build. The create dialog now closes only after the selected collection is rendered. Two pre-existing dependency deprecation warnings remain. An early renderer process-cleanup test failed transiently; its targeted rerun and subsequent complete backend run passed without a renderer-code change.

## Existing work

The original reference database is not an edit target. Tests and visual checks use isolated synthetic libraries or an independent reference copy. No existing glossary term, translation, source passage, Ready decision, or unfinished user draft is automatically applied, discarded, or rewritten by this UI update. Browsing Padma sources does not download them or change glossary authority.

Private reference screenshots remain outside Git. Committed screenshots contain only an explicitly synthetic fixture. The 100,001-term compatibility test is separate from the new pane’s ordinary workflow checks; it does not certify arbitrary all-dictionary search latency.

## Recorded results

397 backend tests and 182 browser tests passed. The nine new pane tests passed twice (18 cases). The separate 100,001-term compatibility regression passed. Ruff, TypeScript, the production build and whitespace checks passed.

See [machine-readable verification](evidence/glossary-pane-20260920.json) and [retained logs and synthetic screenshots](evidence/glossary-pane-20260920/).

The final running-app check preserved all 222 Dzogchen Glossary entries and the captured source, translation, draft and Ready state. The original reference database hash also remains unchanged.
