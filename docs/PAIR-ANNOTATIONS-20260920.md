# Pair annotations and shared Notes — 20 September 2026

Subsequent update: [optional assignment toggles](NOTE-ASSIGNMENT-20260921.md) allow Unassigned and default new posts to Translator. The initial Reviewer default described below is historical.

Implementation checkpoint: `e51e0601fba2e66bae770834ed717465d0d044bd`. Verification uses isolated libraries and a deterministic AI fixture, never live requests against the user's translation.

## Interaction

Every editor pair has an Annotations icon between Alignment and Ready. It toggles the existing side pane, carries a quiet presence/open-work indicator, and exposes counts in its delayed tooltip. The table-style menu remains rightmost. No extra permanent header row is introduced.

The pane is explicitly labelled with its passage. The project Notes icon opens the same records across the project, with optional project-wide-only filtering. Pair notes are scoped to their exact source version, segment, and translation edition; source-only historical notes stay visible in the corresponding source context. Opening a note from another edition takes the user to that edition's pair and the same thread.

Original posts keep their revision history. Replies may target the original or another reply, with parent context and bounded comment pages. Search matches posts and comments while returning each original thread once. Existing research, references, variant readings, reattachment and bibliography workflows remain available under References & advanced.

Assignment and status have distinct, labelled icon groups. Reviewer is the default. Open means work remains; Completed means the request was addressed; Closed requires a reason explaining why it was not completed. Earlier `resolved` records read as Completed without rewriting their immutable history.

Draft messages are journaled per library, browser client, project, edition, passage and parent. Ctrl/Command+Enter posts; Shift+Enter/plain Enter remain text input. Native composition completes before pane departure. Posting and editing preserve operation identity across an uncertain response; later typing is not cleared by an earlier acknowledgement.

Comments, filters, help and translator activity use the same measured disclosure motion as the workbench. Icon tooltips use the established 1.1-second delay. Reduced motion is respected. Polling updates existing comments and visible history pages without reconstructing reply composers or losing their focus.

## Automatic translator assignments

Posting an open Translator-assigned original, assigning an open thread to Translator, reopening it, or adding a human comment to an open Translator thread queues automatic work in the existing pipeline. Reviewer notes never queue it merely by being viewed. The thread exposes queued/running/blocked/paused/failed activity and pause/retry controls.

Each request retains the full source, glossary/guidelines, whole thread and exact target revision/draft sequence. The AI must return structured, nonoverlapping scalar-offset edits with exact old text. Only the addressed pair's working translation may change. Changes retain AI provenance and before/after evidence, never mark Ready, and never overwrite a newer stored draft or changed policy context. The browser separately protects unsaved typing when an AI draft arrives.

The AI posts its response back into the same thread. `needs_review` remains Open. A successfully addressed, still-current request becomes Completed, independently of human translation approval. Changed/stale output stays inspectable but is not applied. Closing or reassigning a thread cancels its outstanding task; a late result cannot bypass that decision. AI replies do not requeue themselves.

Project-wide Translator notes may receive explanations, but cannot apply edits to an unspecified collection of passages. Source changes, glossary changes and unrelated actions are outside this bounded worker. Account/CLI availability and actual linguistic quality are not established by the synthetic worker tests.

## Final verification

| Check | Result |
|---|---|
| Complete backend suite | 416 passed; two existing dependency deprecation warnings |
| Complete browser suite | 196 passed |
| Fourteen focused annotation browser cases, repeated twice | 28 passed |
| Production build and TypeScript | Passed |
| Ruff on project code/tests/scripts and Git whitespace | Passed |
| Reconnected running-main smoke check | Passed; no JavaScript errors |

The final full browser run was restarted after the machine disconnected. The interrupted log is not counted as a passing run. Development-time failures led to fixes for comment pagination and refresh, filtered thread removal, composition during pane navigation, nested-reply context, and saved/local text races. The evidence above belongs to the completed runs.

## Visual and data checks

Synthetic notes were inspected at 1500, 1024 and 740 pixels, including expanded comments and the project view. The page does not overflow horizontally, and assignment/status controls fit a single rail in the inspected pane widths. Screenshots contain synthetic test text, not additional notes written to the user's project.

The real application was checked by opening and closing the pair icon, help, and project Notes without posting or assigning anything. Captured source passages, accepted translations, drafts, Ready decisions, glossary content and existing annotations are unchanged. The original reference database hash also remains unchanged. A database snapshot was retained locally before activation; no live model request was initiated during this pass.

Automatic translator work is implemented and tested through the existing queue and execution-verification pathway. A successful live account/CLI run and the linguistic correctness of future AI edits have not been certified. Any such edit remains a working draft; human acceptance and Ready decisions remain separate.

The [evidence index](evidence/pair-annotations-20260920.json) records the exact code checkpoint and SHA-256 hashes for the retained logs, startup/data checks and screenshots.
