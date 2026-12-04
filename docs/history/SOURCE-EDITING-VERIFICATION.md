# Source edition editing verification

This increment implements durable source-edition drafts and explicit segment correspondence. It does not certify the complete Kanava specification.

## Behavior

The source-edition menu opens a paired inline editor. The left column edits Tibetan directly; the right retains the exact base source. Opening a new correction from a passage starts at that passage. The source editor uses the editor appearance layer, including when opened from Reader. Original source versions never advance.

The first content or boundary edit on an original creates a derived branch. Sparse edits, edition name, editorial reason and proposed boundaries autosave with a revision check; an independent IndexedDB journal retains failed saves. Reload resumes the draft. Undo/redo spans passages and respects Tibetan composition. Two windows must resolve conflicting source drafts explicitly. Abandoning a new draft archives its uncommitted branch while retaining its history.

Split-at-caret uses Unicode scalar offsets. Joining adjacent passages preserves intervening separators. A paged preview shows resulting source passages and their parent identities. Checkpointing atomically writes the exact UTF-8 source, freezes an explicitly supplied layout, advances the derived branch, records immutable split/merge/edit/removal correspondence and creates new translation editions. Existing target revisions, reviews and human Ready events remain bound to their original source version. The new editions start from translation memory: passages the lineage proves unchanged receive carried revisions or drafts with explicit provenance, while changed passages and their neighbours are translated again ([translation memory](TRANSLATION-MEMORY-20261204.md)). Human Ready is never copied. Edition policy collections are copied with provenance.

A draft pins the segmentation layout it opened with. An unsegmented import remains one editing surface even if background segmentation arrives later. If the user has not supplied boundaries, finishing leaves the new version awaiting automatic segmentation; the temporary editing block is not represented as an authoritative parent segment.

Source edition controls expose renaming, switching to the original, and earlier translation-bound source versions. Notes on intermediate historical source versions remain editable with their original anchors. Portable restore retains open drafts and completed correspondence and checks the correspondence's source identities, coverage, relation and dependencies.

## Verification

- Backend tests cover exact BOM/combining-mark/emoji/CRLF text, split/merge/removal lineage, duplicate occurrences, stale writes, restart, abandon, idempotent checkpoints, atomic rollback, policy inheritance, unchanged accepted heads/Ready, historical annotation ownership, pinned unsegmented drafts, bounded windows, positions, backup/restore, invalid backup lineage and 20,000 independent lineage entries.
- Browser tests cover direct editing, autosave/reload, split/join preview, new translation bindings, cross-passage undo, native Chromium Tibetan composition, clipboard recovery after failed transport, two-window conflict resolution, successive checkpoints, earlier/original source navigation, inherited typography and selection preservation.
- [Scale evidence](evidence/source-scale.json) uses a synthetic 20,000-passage, 2,039,998-scalar text in a library containing at least 100 projects. The viewport retains a bounded set of rows, preserves edits across recycling and aligns the requested Tibetan glyph below the sticky toolbar. The recorded navigation time starts after the initial source editor has loaded; it is not a cold-start or model-throughput measurement.
- [Reference inspection](evidence/reference-source-workbench.json) verifies the real 146-passage source, exact displayed translations, navigation and the source-edition controls. It opens no source draft and changes no source text.
- [Restart evidence](evidence/source-restart.json) verifies preservation of accepted heads, completed processing steps, source manifests and Ready state across the controlled application update.

Screenshots of the source editor, segment preview and long source workspace were visually inspected at 1500×1000. Regression counts and the live checkpoint are recorded in the implementation ledger.

## Remaining scope

Inline token-boundary correction and realignment, full source-ancestor comparison, broader concurrent-action/operating-system IME cases and exhaustive typography extremes remain in the implementation ledger. The adjacent source comparison shows the draft's immediate base; earlier versions and the original are accessed through source editions. Undo is retained for the editing session; persisted immutable draft history is retained separately. The browser can preserve clipboard text it receives, not bytes already changed by the operating system.
