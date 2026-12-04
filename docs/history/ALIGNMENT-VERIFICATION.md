# Word boundaries and alignment verification

This increment adds explicit human word-boundary snapshots and occurrence-specific counterpart highlighting. It does not certify the complete application.

## Source word corrections

Word boundaries opens below the Tibetan passage. The user places the caret in the retained source to split a word, or selects adjacent words to join. A preview shows the proposed partition before saving, and an editorial reason is required. Proposed boundaries remain in local recovery across reload; a changed grouping requires explicit review of the recovered proposal.

Saving checks the exact edition, draft sequence, accepted revision, pinned source snapshot and shared source-token preference version in one transaction. It appends a human-attributed token snapshot with its profile, character classification and preceding snapshot references. The complete canonical source remains unchanged, including BOM, combining marks, astral characters and CRLF. The selected translation receives a durable unaligned draft with unchanged text and formatting; its Ready state is cleared. Other accepted editions remain bound to their own retained snapshots. They display a notice when a newer preferred grouping exists.

Interrupted or late generation cannot replace the corrected draft: it remains a conflicted proposal against its original source snapshot. Portable restore retains both the new word snapshot and the unaligned draft. Invalid boundaries, stale versions and a failed draft write leave no partial snapshot or preference update.

## Mapping and selection

Native Tibetan or target selection highlights the exact aligned occurrences in the opposite column using CSS highlight ranges. This adds no characters or markup to canonical text. Repeated target words are distinguished by scalar offsets, and each translation edition uses its own mapping. Dirty, composing, conflicted or mismatched text never uses an old mapping as current. Typing clears highlights and replaces a stale mapping pane with a refresh action.

The mapping pane seeds token choices from an exact captured text selection. Groups can be linked, removed, extended through Edit relationship, or assigned a declared relationship. Transliteration exposes name/mantra/unknown/untranslatable tags and pins the retained KVP profile. Incomplete group changes autosave through the same durable draft and recovery system as text edits; changing inspector panes does not lose them. Mapping edits participate in cross-passage undo/redo. Structural acceptance appends a revision and leaves Ready as an explicit human decision.

## Evidence and limits

- `tests/test_token_editing.py` checks source preservation, fresh snapshots, old-edition bindings, snapshot/draft CAS, rollback, required fresh alignment, historical restoration, tokenization arriving after an unbound draft, late generation, exact Unicode offsets and portable restore.
- `tests/browser/alignment.spec.ts` checks inline splitting and preview, stale-mapping removal, fresh acceptance and undo, repeated occurrences, edition-specific highlights, persisted incomplete mappings, local recovery and explicit conflict review, and retained transliteration profiles.
- Existing editor/appearance/browser tests cover rich text, selection preservation, native Chromium Tibetan composition, conflicts, source edition editing, publication and large-document behavior. New screenshots were visually inspected with the configured dark palette and bundled fonts.
- [Live reference inspection](evidence/reference-alignment.json) verifies exact source/target rows and counterpart ranges without editing the owner's words, source text or translations. [Restart evidence](evidence/alignment-restart.json) records preservation of the live processing checkpoint during the controlled update.
- [Scale evidence](evidence/alignment-scale.json) records the continuous editor after adding inline word controls; it is a synthetic browser measurement, not model throughput.

Automatic proposed realignment, richer in-text group manipulation and unresolved navigation, explicit adoption of another edition's preferred word snapshot, broader race/IME cases and semantic/KVP review integration remain required work. A structurally valid mapping is not a claim of semantic correctness or verified pronunciation. Final regression counts and the live checkpoint are recorded in the implementation ledger.
