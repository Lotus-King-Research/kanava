# Translation versions — 21 September 2026

Implementation checkpoint: `ee5019b6375c715c399ec57c56a80121550a8f19`.

## Saved evolution, not only accepted revisions

The existing storage already retained each successful draft checkpoint as an immutable record. The earlier translation-history pane exposed only accepted revisions. The new Versions view reads both authorities: initial AI translations, draft autosaves, AI annotation changes, undo/redo, and acceptance checkpoints. Unapplied suggestions and unsaved keystrokes are not presented as saved versions.

A rebuildable, indexed `memory_versions` projection makes earlier retained history available without rewriting it. Stable per-pair ordinals and record cursors keep pages disjoint when newer saves arrive. Blank translations, exact Unicode, spaces and line endings remain visible and hashable. Duplicate request acknowledgement does not create a second version. The index is disposable, and its optional schema remains compatible with earlier archives.

Every entry shows its timestamp, full SHA-256 of the exact UTF-8 translated string, and attribution. This is a string hash, not the hash of the containing JSON record. Local-time display has the retained ISO timestamp on hover. Repeated hashes identify unchanged strings; formatting, alignment and acceptance checkpoints remain labelled rather than being silently discarded.

Text authorship and checkpoint attribution are separate. Translator means AI and Reviewer means human. Accepting or saving unchanged AI text does not relabel its authorship. A different checkpoint actor is shown explicitly. Older content whose provenance does not establish an author is labelled unrecorded, not guessed.

## Interaction and layout

A Versions icon sits in every editor pair's utility rail between Annotations and Ready; passage styling remains rightmost. It toggles a **left-side** pane bound to the exact pair and translation edition. This is an optional inspection surface, not a return of the permanent application sidebar.

The pane shows newest saves first, with paged access to the complete retained sequence. Entry-level icons copy the translated string or full hash and expand an exact previous/current comparison. Pane-level actions are help, refresh and close. Viewing, comparing and copying do not restore text, apply edits or mark a passage Ready.

The left drawer uses the existing measured, reversible 240 ms motion, with a short content fade when changing pairs. Reduced motion removes animation. Keyboard opening transfers focus into the pane; Escape/close returns it. Mouse opening preserves the translation selection. Late responses cannot reopen a dismissed pane or replace a different pair's history. A failed save during a pair switch keeps the previously displayed history and its icon attribution consistent.

At wide widths, Versions and Notes may remain open together. At narrower widths, an overlay drawer occupies the left edge and replaces a competing right overlay. The pair utility rail adapts to its actual column width so status text remains readable even with both panes open. No extra permanent header row is added.

History refreshes automatically while the latest entries are idle at the top. While inspecting an older entry, a comparison or selected text, new saves are offered through a refresh notice instead of moving the reading position or rebuilding focused controls.

## Verification

| Check | Result |
|---|---|
| Complete backend suite | 427 passed; two existing dependency deprecation warnings |
| Complete browser suite | 209 passed |
| Thirteen new version cases, repeated twice | 26 passed |
| Production build, TypeScript, project Ruff and whitespace | Passed |
| Running main: exact-pair history, hashes, help, close | Passed; no JavaScript errors |

Tests cover retained autosaves, empty strings, Unicode fidelity, unchanged-AI authorship across human acceptance, memory reuse, late responses, retry idempotency, rejection, previous-version comparison, complete pagination, index rebuild, backup/restore, mouse selection, keyboard navigation, composition-safe pane coexistence and resize.

The 1,001-version synthetic fixture reached every checkpoint exactly once in bounded pages. Its first index-and-page read took approximately 53 ms; five warm page reads took approximately 2–4 ms on the local machine. These are synthetic local measurements, not a promise about every library size or storage device.

Visual inspection covered 1800, 1500, 1024 and 740 pixel windows, including expanded comparisons and both side panes. It caught an overcompressed pair status when both panes were open; the utility rail now adapts to its actual available width. There is no document-level horizontal overflow at those checked widths.

Integration testing also exposed an older Glossary race: changing collections could erase search typed before the selection save responded. The response now preserves that newer query, with a delayed-response regression test. Appearance fixture checks now wait for completed preset saving and avoid expecting a network write for an unchanged value. Two additional interruption tests reproduced and fixed a disabled Older versions control after concurrent refresh, and a stale poll advertising already-loaded versions as new. Earlier failed development runs are not counted as final passing evidence.

## Data safety

A read-only validation on a separate database snapshot reached all 304 retained checkpoints across the 292 translated pairs and independently verified every string hash. The original reference database hash is unchanged. The active library's source passages, accepted translations, drafts, Ready decisions, annotations and glossary content match the pre-work fingerprint. Opening history may build its disposable index; it does not rewrite retained text or approval decisions. A local SQLite snapshot was retained before activation.

All edits and AI-worker checks used isolated fixtures. The running-main smoke check opened, compared hashes and closed history without editing the user's text or assigning any AI work. No live model request was initiated.

The [evidence index](evidence/translation-versions-20260921.json) pins the implementation checkpoint and hashes of the retained logs, synthetic screenshots, measurements and startup/data checks.
