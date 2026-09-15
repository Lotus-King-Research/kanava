# Preferred word groupings and live review findings

A translation edition can compare its pinned Tibetan word grouping with the preferred grouping shared by its source passage. Adoption is an explicit human action. It retains the exact translation and rich formatting, pins the chosen immutable source-token snapshot, clears the draft mapping and queues an exact-base mapping proposal. Accepted translation history, the original source, other editions and the shared preference remain unchanged. Ready is cleared for the changed draft.

The adoption transaction checks the displayed draft sequence, accepted revision, current source-token binding, preferred snapshot identity and preference version. A concurrent text, formatting, mapping or preference change rejects the stale comparison. The same operation can be retried without creating duplicate drafts or mapping jobs. Queue failure rolls back the entire adoption. Causal history records both source snapshots and the preceding draft/pair. Undo restores the prior draft binding without deleting accepted history; portable backup/restore retains the complete dependency graph.

The alignment pane now refreshes AI/human review findings and exact before/after suggestions independently of manual mapping controls. Background arrival preserves the active text, caret, selected tokens and unfinished explanation. Decision callbacks retain the original edition and passage; late acceptance responses cannot replace a different edition. Conflicted suggestions offer decline, with a request for a fresh suggestion. Semantic findings remain attributed to their accepted revision; they never mark Ready.

These checks also exposed two existing interface defects. Returning focus to the same passage recreated the mapping pane and lost its unfinished controls. Edition switching briefly left outgoing text editable while replacement rows loaded. Same-passage focus now preserves the pane; outgoing rows become read-only during a switch, and disposed rows are removed before asynchronous loading.

## Evidence and limits

- `tests/test_word_adoption.py`: exact content/formatting retention, immutable provenance, automatic mapping queue, stale comparison rejection, idempotency, transactional rollback, Ready invalidation, restart and portable restore.
- `tests/browser/word-adoption.spec.ts`: visible comparison, adoption and undo, concurrent preferred grouping changes, and a response arriving after an edition switch.
- `tests/browser/review-refresh.spec.ts`: retained mapping inputs/caret during AI review arrival, exact suggestion acceptance and delayed response isolation.
- Existing token, realignment, manual-review and editor tests remain part of the regression suite. Browser model results are explicitly synthetic retained fixtures, not claims of live model quality.

Full semantic assessment of the reference translation, policy-driven re-review, richer unresolved navigation and the wider application acceptance gates remain open. See [the implementation ledger](IMPLEMENTATION.md), [restart evidence](evidence/word-adoption-restart.json), [reference inspection](evidence/reference-word-adoption.json) and [long-corpus measurements](evidence/word-adoption-scale.json).
