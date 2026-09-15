# Automatic mapping proposals and edit provenance

Saved translation text and source-word changes now queue an alignment proposal. This implements another acceptance gate; complete application acceptance remains open.

## Fixed text and exact applicability

A queued request pins the immutable saved target record, accepted revision, draft sequence, source version, source token snapshot, policy and CLI execution profile. Queue preparation does not duplicate the complete source into every keystroke operation: the full model context is materialized when the worker processes the retained request. It includes the entire exact source, selected passage, fixed source and target token occurrences, previous mapping, policies and KVP profile.

The response schema permits mapping groups, a reason and uncertainty. It has no replacement-text field. The response must identify the exact request, edition, source version, segment, word snapshot and target hash. Completed execution identity, profile, schema, response bytes and verified context are checked before retaining a result; all source and target occurrence ownership is structurally validated.

Saving a newer unaligned draft supersedes queued older work. A short scheduling delay coalesces typing and formatting; in-flight responses remain retained and become conflicted if their base changes. Research and alignment requests receive service between completed translation passages. Pause, cancellation, retry, interrupted-response reuse and per-library worker ownership use the existing durable CLI queue.

## Human decisions and provenance

Results appear beside the passage with previous and proposed mappings, exact occurrence labels, relationship declarations, uncertainty and Accept/Decline controls. Completion updates only the suggestion pane and does not change text, focus, caret or Ready state. Repeated words retain distinct token IDs and offsets.

Accept checks the current draft sequence, revision, source grouping, text hash and policy within the same transaction as the draft update. It saves the proposed mapping with unchanged words and marks. Structural checkpointing remains separate from human Ready. Decline changes only the recorded decision. A stale proposal can be inspected and declined, but requires a newly generated mapping before acceptance.

Human draft saves now retain explicit references to their preceding immutable draft and accepted pair, supplied operation provenance, client and action. Consequently, a human mapping edit after an accepted AI suggestion or memory reuse keeps that origin reachable in the accepted revision's causal graph. Human revisions do not fabricate model request identities. Mapping acceptance records the exact retained result and execution; subsequent manual edits preserve those references through draft ancestry.

## Verification

- `tests/test_realignment.py`: automatic coalescing and lazy exact context, non-mutating proposals, acceptance and idempotency, marks and provenance, intervening edits, malformed responses and executions, mapping-only conflicts, policy/source changes, rollback, cancellation/resume, memory/suggestion ancestry and portable restore.
- `tests/test_pipeline.py`: queued mapping requests run between completed translation passages without regenerating retained translations.
- `tests/browser/realignment.spec.ts`: automatic queue visibility, explicit acceptance, undo, stale/declined proposals, pause/retry/cancel and retained caret on completion.
- The mapping proposal view was visually inspected with the shared dark palette and typography parameters. All model responses in these checks are explicitly labeled structural fixtures, not live linguistic validation.

Full regression counts, scale observations and the controlled reference-library update are recorded in the implementation ledger. The reference pipeline resumed after a CLI usage-limit interruption; one live Astra mapping proposal is queued for integration verification. Queueing when initial tokens arrive after an already typed unbound draft, richer in-text mapping navigation, preferred-word-snapshot adoption, automatic review of manually accepted revisions and broader semantic/KVP acceptance remain open.
