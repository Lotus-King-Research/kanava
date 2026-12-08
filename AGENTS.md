# Kanava development mandate

- Read this file before every task or handoff.
- Do the work yourself. Do not delegate tasks or spawn subagents.
- Product capabilities must be available through the supported local API, with browser-free verification.
- For hosted access, inspect the installed CLI's `agent connection-list` and `agent connection-status` before asking for credentials. Saved user profiles are independent of Chrome and projects; never display tokens. See `docs/AGENT-ACCESS.md`. Isolate tests from real profiles and use `--no-profile` for intentional local work.
- Keep business rules, authoritative state, validation and durable workflow execution in the backend.
- Frontend and agent adapters use the same application operations; do not duplicate rules or write storage directly.
- Preserve existing UX, capabilities, saved libraries, history, shortcuts, autosave, undo and recovery.
- Presentation-only changes do not require new API operations.
- Reuse existing services, contracts, persistence and queues before adding abstractions or dependencies.
- Implement against an actual user workflow; defer unrelated API coverage to the catalogue.
- The first agent workflow is a fixed Tibetan source edition through complete translation ready for human review.
- Install the selected glossary and guidelines before translation starts; retain their source and revision provenance.
- Ready for review is distinct from human Ready. Never attribute agent work or approval to a human.
- Require exact source coverage, accepted alignments (unless the project owner switched word matching off; see `docs/TRANSLATION-WORKFLOW.md#word-matching`), current policy checks and attributed AI review for completion.
- Check retries, resumption and cross-client visibility where the workflow requires them.
- Run focused checks during changes and bounded regression checks at integration; repeat only for a concrete reason.
- Report working outcomes, remaining blockers and evidence concisely. Do not claim completion from fixtures alone.
- Existing-draft external review uses the native `review-*` protocol: retain source-first reading, exact bindings, edit authority and separate verification; software fixtures never count as semantic coverage. See `docs/EXTERNAL-REVIEW.md`.
