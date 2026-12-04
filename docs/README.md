# Kanava documentation

These documents describe Kanava as it is on `main`. Each area has one living document; dated records of how it got here are in [history/](history/README.md).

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

[SPEC.md](../SPEC.md) defines the full intended scope. Open work is tracked in the GitHub issues: [#18](https://github.com/Lotus-King-Research/kanava/issues/18) (API-first), [#21](https://github.com/Lotus-King-Research/kanava/issues/21) (terminology QC), [#24](https://github.com/Lotus-King-Research/kanava/issues/24) (the four tantras) and [#118](https://github.com/Lotus-King-Research/kanava/issues/118)–[#121](https://github.com/Lotus-King-Research/kanava/issues/121) (QC findings).

## Keeping these current

- A change that alters behaviour updates the living document for its area in the same pull request, and removes what it replaces. Living documents state what is true now; they carry no dated change logs.
- A dated change or verification record, if one is kept, goes in `history/` with its evidence in `history/evidence/`, and gets one line in [history/README.md](history/README.md). Records there are not edited afterwards.
- Fixtures and software proofs never count as translation review; evidence names what it covers.
