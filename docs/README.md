# Kanava documentation

These documents describe Kanava as it is on `main`. Each area has one living document.

| Area | Living document |
| --- | --- |
| Product structure and UX | [PRODUCT.md](PRODUCT.md) |
| Translation workflow: pipeline, Auto-fix, AI review, Ready for review and Ready | [TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md) |
| Agent access and API | [AGENT-ACCESS.md](AGENT-ACCESS.md) |
| Imported and completed work | [COMPLETED-WORK.md](COMPLETED-WORK.md) |
| Operations: hosting, backups, storage | [OPERATIONS.md](OPERATIONS.md) |

Detailed references that the living documents link to:

- [EXTERNAL-REVIEW.md](EXTERNAL-REVIEW.md): the `review-*` protocol for reviewing existing drafts (required by AGENTS.md).
- [API-FIRST-CATALOGUE.md](API-FIRST-CATALOGUE.md): what the agent interface covers and what remains.
- [CONCORDANCE.md](CONCORDANCE.md): the Tibetan concordance corpus and its queries.
- [IMPORTED-ACCEPTANCE.md](IMPORTED-ACCEPTANCE.md): the operation that accepts imported English without changing it.

For a current overview of Kanava, see the [product guide](PRODUCT.md).

See the [open issues on GitHub](https://github.com/Lotus-King-Research/kanava/issues?q=is%3Aissue+is%3Aopen).

## Keeping these current

- A change that alters behaviour updates the living document for its area in the same pull request, and removes what it replaces. Living documents state what is true now; they carry no dated change logs.
- Dated review records are in [docs/history on main](https://github.com/Lotus-King-Research/kanava/tree/main/docs/history).
- Fixtures and software proofs never count as translation review; evidence names what it covers.
