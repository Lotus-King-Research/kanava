# Review after manual checkpoints

Manual revision acceptance now queues AI review atomically with the accepted revision. The queue pins the exact pair, source version, draft sequence and CLI execution profile. A failed queue write rolls back the checkpoint; retrying a committed operation cannot create duplicate revisions or jobs.

The review request contains the whole source, exact passage and source token snapshot, accepted translation and accepted policy snapshot. Review produces attributed findings and optional exact-range proposals. It cannot rewrite text, carry Ready to another revision, or mark a passage Ready. Historical revision reviews remain available when the user continues editing.

Review proposals now bind the draft sequence captured when their request was constructed. Later text, mapping or formatting saves cannot silently rebase a completed review to a new draft, even if the words happen to remain identical. Legacy retained requests without a draft binding use sequence zero conservatively.

The shared queue supports interruption, pause/resume and failure recovery. A review already retained for the same immutable pair and policy is reused; a manual review job and a project processing run do not need to call the model twice for that pair. Policy changes after acceptance remain a separate re-review management gate.

Initial source tokenization also schedules mapping repair for saved, nonempty drafts that did not yet have a word snapshot. Queueing leaves those words and their existing draft record unchanged. Accepting the resulting proposal binds the exact newly available snapshot. Already pinned translation editions are not silently moved to a different source grouping.

## Evidence

`tests/test_manual_review.py` covers automatic exact-revision review, immutable historical attribution, intervening same-text edits, checkpoint/queue rollback, blocked-run recovery, review reuse and initial-token arrival. `tests/browser/realignment.spec.ts` checks that manual mapping acceptance exposes its queued review and controls in Processing. Existing pipeline tests cover interactive queue fairness and retained stage replay.

The real CLI mapping check is recorded in [live proposal evidence](evidence/live-realignment.json). It supplied all 6,843 source scalars, requested `gpt-6-astra` with `xhigh`, and retained a structurally valid seven-group proposal with two explicit uncertainties. The accepted head, draft and source remained unchanged, with zero Ready marks. The CLI did not expose effective model/reasoning identities; those fields remain null rather than being inferred from the requested configuration. This is evidence of the live proposal path, not certification of semantic correctness or the complete application.

Final regression results and the application checkpoint are recorded in the implementation ledger. Remaining work includes richer mapping navigation, preferred-token adoption, policy-driven re-review workflows, wider editing races and full publication/research acceptance.
