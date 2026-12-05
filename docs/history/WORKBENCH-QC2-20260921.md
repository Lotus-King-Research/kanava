# Workbench QC, second pass — 21 September 2026

Baseline: `f2bbaf2`. Implementation checkpoint: `8e7183f568f1cc8dda93e76191733ae3b6f760f4`.

## Scope and method

Checked the current editor, pair/project annotations, glossary quick entry and table, AI assignment, recovery, and archive boundaries. The unmodified baseline passed 433 backend tests and 222 browser tests. New tests deliberately delay acknowledgements, leave and reopen forms during saves, and interleave changes from different editing sessions. All writes used isolated fixtures; the working reference library was inspected without posting, assigning or editing content.

## Reproduced defects and corrections

| Finding | Correction |
|---|---|
| A late quick-add acknowledgement from an obsolete glossary pane erased the newer quick-entry recovery copy. | Acknowledgements reconcile only their exact pending operation against the latest journal. The currently mounted form receives the reconciled state; later typing survives. |
| The same obsolete-instance problem could erase a newer unsent annotation after returning to its pair. | Notes use the same operation-bound recovery handoff. Duplicate responses cannot retire a different later post, and original-post edits retain their updated revision base. |
| Switching glossary collections during an addition left a new Add button disabled, or accepted typing into the old form while the dropdown already showed the new collection. | The handoff guards all collection-dependent controls, then synchronizes the current quick-entry state. Existing quick-entry text stays associated with its original collection. |
| Table undo could overwrite a newer same-cell decision received with an independent save. | Undo validates the exact cells affected by the historical action before changing anything. An obsolete step reports why it cannot be applied; current cells and unrelated changes are preserved. |
| Typing during an in-flight table save could silently overwrite a concurrent same-cell edit when the response was merged. | Subsequent patches retain the base the user actually edited, instead of treating newly received values as implicitly accepted. Competing changes enter the explicit comparison workflow. |
| Translator work could still write a draft after the whole project was archived, and new assignments could be queued for archived projects. | Assignment checks the project; queued work blocks before model execution when the project/edition is archived. Already-running output is retained as stale, without editing the translation or completing the thread. Restoring and explicitly resuming remains supported. |

Six new browser cases and six backend cases failed before their respective fixes. The other new checks verify existing delayed-comment protection, duplicate acknowledgement handling, and restoration after an archived queued task. No existing test assertion or performance budget was weakened.

A subsequent full run also exposed an intermittent process-group `PermissionError` during publication-renderer cancellation. Shutdown now rechecks process exit and, when group signalling is restricted but the owned process is still running, signals the owned guardian directly. Genuine permission failures still propagate; the code does not silently report a live process as stopped. Deterministic shutdown regressions and three repeated real-renderer/cancellation checks pass.

A later full-run check timed out while applying a completely empty shared collection. Such a save previously walked the review context of every project despite adding no translation instructions. The no-instruction case now avoids that scan, while removing previously nonempty instructions still performs review impact handling. A dedicated backend regression and five repeated scope/undo/application browser checks verify both behaviour and the existing save assertion, without increasing its timeout.

The combined browser checks also reproduced a first-comment click being lost while its disclosure was expanding. The reply composer now remains non-interactive until the initial load and current (including retargeted) animation settle. Delayed autofocus runs only when focus is still on the opening button. This preserves the smooth transition while avoiding clicks against shifting controls. The original posting/search regression remains unchanged. The initial guard used only an inert container; testing showed that the native textarea and send button also need their disabled state synchronized. Both now express the same availability, and the repeated posting checks pass.

## Verification

| Check | Final result |
|---|---|
| Complete backend suite | 441 passed; two existing deprecation warnings |
| Complete browser suite | 230 passed |
| Eighteen focused glossary/recovery cases, twice | 36 passed |
| Separate 100,001-term compatibility regression | Passed |
| Production build, TypeScript, project Ruff, whitespace | Passed |
| Running-main smoke and asset check | Passed; no content writes or JavaScript errors |

The first targeted fixed-build run found an additional collection-handoff timing problem: fields were still editable while the selected collection was being persisted. This was corrected rather than adding a wait that would mask the behaviour. A full-suite check also caught an over-broad first guard: read-only word search must remain usable during collection selection. The guard now protects collection-dependent editing without disabling search. The final repeated and complete runs use this corrected handoff. Development failures remain in the reproduction/targeted logs and are not counted as passing verification.

## Visual checks and data safety

Synthetic glossary panes were checked at 1500, 1024 and 740 pixels, and Notes with expanded comments at 1500 and 740 pixels. The table and quick-entry round trip preserves unsent text. The checked pages have no document-level horizontal overflow or JavaScript errors. Screenshots contain synthetic content.

A transactionally consistent snapshot of the working reference library passed the full artifact-hash, SQLite integrity, foreign-key and authority-edge audit: 40,957 artifacts and 19,091 retained records. The snapshot contains 292 accepted heads and three drafts. A separate snapshot is retained before deployment. Source segments, accepted translations, drafts, Ready decisions, annotations and glossary content are fingerprinted before and after the live smoke check. The original reference database is checked separately.

No live model requests were made. Automatic translator tests use the isolated deterministic execution fixture. A passing worker regression is not a linguistic assessment or a fresh account/CLI availability check. Native operating-system input methods, every browser engine and native Word pagination remain outside this pass. Two existing dependency deprecation warnings remain.

The evidence index pins the implementation and hashes the retained test logs, measurements, screenshots and data/startup checks. The running application uses the same reference-library copy as before; no test fixture replaces user data.

[Verification evidence](evidence/workbench-qc2-20260921.json).
