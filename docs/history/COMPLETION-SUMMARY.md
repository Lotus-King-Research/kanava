# Implementation handoff — 19 September 2026

Code checkpoint: `f11ba3b` on `completion/full-workbench-20260919`.
Worktree: `/Users/mikkokotila/dev/Kanava-completion-20260919`.
The original `main` checkout and reference database remain unchanged; no merge or push was performed.

## Verified result

The final run passed **366 Python tests, 117 browser tests and the separate 100,001-term browser scale test**. TypeScript, production build, Ruff and whitespace checks passed. The backend suite also exercises 302 pinned KVP conformance cases. Two dependency deprecation warnings remain; no failing automated test remains in these runs.

On the 20,000-passage synthetic corpus, warm reader navigation was 603 ms, editor navigation 931 ms, literal search 117 ms, and the highest sampled typing latency 8.8 ms. The 100,001-term collection searched in 24.3 ms with typing samples at or below 8 ms. Its complete durable save took 9.9 seconds; interactive responsiveness is not a claim of instant persistence. Reviewed/policy-bound history queries passed the repeated-query budget; first-use compilation/similarity costs remain explicitly reported.

The current code regenerated five layouts in HTML, DOCX, PDF, text and Markdown from a fresh copy of the 146-passage reference. **All 25 outputs passed ordered text coverage**. Re-extraction reproduced the exact retained source and manifest. Backup/restore preserved accepted heads, drafts, reviews and Ready state. Representative PDF pages and three boundary-typography browser profiles were visually inspected, not every possible page/style combination.

## Implemented scope

Editorial and Pedurma workflows now include bibliography, witnesses, replies, lifecycle, reattachment and variant-to-source drafts. Project/edition management includes copies and archive/restore; project search navigates exact cross-edition occurrences. Workspace preferences, guideline presets, policy impact and paginated recovery/history are portable. Phonetics have durable drafts, undo, candidates and exceptions. Publication has an unsaved preview and durable cancellable/retryable rendering. Rich policy prose retains validated emphasis/link ranges with exact-text undo. Guarded shortcuts and source-order mapping navigation are available through Keyboard shortcuts. Memory retrieval no longer hides an arbitrary 1,000-candidate product cap.

## Acceptance limits — not waived

Human editorial decisions remain unapplied, with **zero real Ready marks**. The [reference review package](REFERENCE-REVIEW-20260919.md) records proposals and uncertainty, not human approval. Fresh real CLI research remains blocked by an account `RATE_LIMITED` response; no successful result, fallback model or automatic retry is invented. Actual operating-system Tibetan IMEs, native Microsoft Word pagination, a broader independently reviewed linguistic corpus and every possible typography combination are not certified by these checks.

The software changes are committed and the tested paths pass. This handoff does **not** label the full specification or the reference translation completely accepted.

## Evidence

[Verification and reproduction](COMPLETION-VERIFICATION.md), [current implementation ledger](IMPLEMENTATION.md), and [machine-readable checks and log hashes](evidence/completion-verification.json) contain the detailed results. Raw terminal logs, source/translation identity checks, scale measurements and representative screenshots are retained under `docs/evidence/`.
