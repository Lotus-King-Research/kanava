# Pair rows and context panes: QC — 21 September 2026

Baseline: `305069e`. Tested implementation: `c25128c27462f9b307cec7da7bf4bf3a80fcf353`.

## Scope

Checked the continuous editor and its boundaries, alignment, annotations, Versions, Ready and paragraph-style controls as one workflow. Coverage includes the optional left Versions pane, right-side context panes, project/edition transitions, keyboard commands, selected text, rapid motion reversal, autosave recovery, AI incoming-draft protection, exact string hashes, and bounded history/passage navigation. The existing suite passed before this pass; additional adversarial checks exposed gaps.

## Findings and fixes

| Finding | Resolution |
|---|---|
| A translation save committed on the server but lost its response. Retry invented a new operation and produced a false conflict. | The exact payload, operation identity and sending client are journaled before transmission. Retry/reload reconcile that same checkpoint; later typing is saved separately. Definite rejections can still be corrected. |
| Independent windows edited the same pair into one shared local recovery slot. | Recovery keys now include library and browser-client identity. Separate copies remain inspectable. Successful recovery only removes the exact unchanged recovery copy, never newer local work. Legacy copies remain readable. |
| Changing projects left the previous project's Notes pane/composer visible beside the new text. | Project changes dismiss contextual panes before binding the next project. Unsent notes recover in their original project rather than appearing under another project. |
| Selecting text in the read-only Versions pane left Bold/Italic/Link aimed at the earlier live translation selection. | Selecting outside the text surface invalidates that editing target. History selections cannot format live translation text. The usual mouse/toolbar selection-preservation behaviour remains. |
| A new comment caused the unchanged original post to be rebuilt, destroying a selected passage or expanded reference. | Post bodies are updated only when their displayed content changes. Comment counts, assignment and activity can update without replacing the original post's text nodes. |
| An older response for the same pair could replace a newer alignment context. | Activation requests are generation-bound and checked against current saved draft/revision versions. A stale response cannot overwrite the latest context merely because its pair ID still matches. |

The annotation presence indicator was also hidden by the shared tooltip CSS. It now uses its own small pseudo-element, separate from the delayed tooltip, with a visible mark for existing/open annotations. The regression checks actual rendered style rather than only the data flag.

Recovery continues to require an explicit user action after reload. It does not automatically accept translations, mark Ready, or resolve genuine competing edits. Undo/redo saves and subsequent ordinary edits retain their respective action labels.

## Verification and evidence

| Check | Result |
|---|---|
| Complete backend suite | 433 passed; two existing dependency deprecation warnings |
| Complete browser suite | 222 passed |
| Nine new adversarial cases, repeated twice | 18 passed |
| Production build, TypeScript, project Ruff and whitespace | Passed |
| Running-main smoke | Pair controls, both panes, string hashes, selection guard and no content writes |

The complete browser suite includes pair rhythm and motion reversal, keyboard/IME guards, stale edition responses, per-pair styling, version pagination, source grouping, mapping adoption, annotation assignment/cancellation, and current/legacy recovery. Integration testing also caught a race in the first fix: boundaries and Alignment could compete for the shared active-state response, leaving a pressed boundary toggle without its editor. Boundaries now capture their own exact state; both the forced ordering and the original simultaneous-opening regression pass. The new tests separately exercise both retry and reload after an uncertain translation save. Reload may initiate an additional attempt on departure; all such attempts must preserve the same identity and must not add duplicate saved versions.

Synthetic screenshots were checked at 1800, 1500, 1024 and 740 pixels. Both panes coexist at wide widths; narrow layouts retain the focused Notes composer and avoid competing overlays. The settled screenshots have no document-level horizontal overflow. Existing 20,000-passage performance measurements are retained in the evidence directory.

The baseline suite also passed (213 cases). The new delayed-response and selection tests failed against the pre-fix behaviour and passed after the corrections. A separate reader test had reused a project whose reading position was saved by earlier tests; it now starts with an independent project and its original position/layout assertions remain intact. That test passed three consecutive runs. The expanded corpus also exceeded an older test's fixed twenty-page ceiling. That regression now follows the available pages until all four expected source occurrences are reached; the assertion itself is unchanged. Development failures are not counted as passing verification.

## Data and limitations

All adversarial edits used isolated fixtures. An independent database snapshot verified all 304 retained translation checkpoints across 292 pairs, including each exact UTF-8 string SHA-256. The snapshot also passed the complete artifact-hash, authority-edge, SQLite-integrity and foreign-key audit. A pre-activation SQLite snapshot was retained locally. The running-app smoke check only opened/closed context tools and selected read-only text; it did not edit or assign work.

The before/after fingerprint covers source segments, accepted translations, drafts, Ready decisions, annotations and glossary policies. The original reference database hash is checked separately. Screenshots committed here use synthetic content.

No live model request was initiated. The worker checks in the backend suite use isolated fixtures. This pass does not certify native operating-system input methods, every browser engine, linguistic correctness or Microsoft Word pagination.

The [evidence index](evidence/pair-context-qc-20260921.json) pins the implementation and retained log/screenshot hashes.
