# Translation memory across source corrections (#47)

Finishing a source correction (Edit source → Finish source edit → Finish and translate) still creates one new translation edition per parent edition. Each new edition now starts from its parent's English wherever the source lineage proves the passage's governing inputs unchanged. Only changed or unproven passages are translated again, and their earlier English is offered as an explicit suggestion. The original revisions, reviews and Ready marks stay on their own source version.

## When a passage keeps its English

A child passage is carried only when every check passes ([carry_forward.py](../../kanava/carry_forward.py)):

| Check | Rule |
|---|---|
| Lineage | One-to-one `unchanged` entry; exact Tibetan and source hash. |
| Layout | Same passage type, initial formatting and list item. |
| Context | Both adjoining passages are themselves unchanged and adjacent, with identical separators. The translation prompt plans a sentence across adjoining lines, so a change next door retranslates the neighbours. |
| Policy | The child's effective policy is equivalent, by the passage fingerprint, to the policy the English was made under or to the parent edition's effective policy. Effective snapshots are compared, not the copied collection references. |
| Language and purpose | Same target language, edition name and purpose. A readable edition never receives close English. |
| Evidence | Same Golden Edition witness variants for the passage. |
| Mapping | The alignment, translation issues and marks revalidate against the corrected passage before anything is written. |
| Destination | The new passage is empty. Existing destination work is never overwritten (`kept`). |

A checkpoint never makes English current. A carried record keeps the policy snapshot it was made under. English that was already outdated in the parent stays visibly outdated in the child, with its review stale, until the normal workflow brings it current. English is not carried into a binding whose instructions differ from both. The real-book check found this matters: the book's English predates #88, so every passage was already outdated against current instructions.

## What is carried

- **Accepted revisions:** a new revision 1 with origin `memory_reuse` and the same English, translation issues and marks. Its Tibetan word boundaries are rebound to the new passage, and the alignment is revalidated against them.
- **Working drafts that differ from the accepted text,** including a completed work's imported English: a draft with the same words and marks. Its mapping is carried only if it revalidates.
- **Provenance** on every carried record (`kind: memory_reuse`, `mode: carry_forward`): the origin record, edition, revision and policy snapshot, and the new binding. It also lists the lineage, the checks that passed and the actor; a draft whose mapping did not travel lists no `mapping_revalidated`. The origin's human Ready revision is kept as history only.
- **A retained report per edition** (setting `carry_forward`) with one entry per passage: outcome (`carried`, `translate` or `kept`), the reason, the lineage relation and the candidate records.

Human Ready never travels. No carried passage is Ready in the new edition.

## The normal workflow for the rest

The queued job translates only passages with no accepted revision that were not carried (`Pipeline._needs_translation`, used by single and batch translation). A carried working draft is not overwritten by native translation while it is there; once cleared, the empty passage is translated like any other.

Review currentness is evaluated under the new binding. An origin's verified AI review counts for a carried revision only when the content, Tibetan tokens, attached notes and passage policy fingerprint are identical. It is then retained by reference (`reused_from_review_id`) and never copied blindly. Otherwise the job reviews the passage as usual. Reused reviews never start automatic fixes.

Reasons a passage is not carried: `source_edited`, `split`, `merged`, `split_merged`, `context_changed`, `evidence_changed`, `policy_changed`, `language_changed`, `purpose_changed`, `mapping_unverified`, `no_translation`, `no_lineage`; `destination_edited` for `kept`, which a resumed run also gives a passage translated or edited in the new edition since.

## Where to see it

| Surface | What it shows |
|---|---|
| Finish | `carry_forward` per new edition in the finish result; the workbench says how many passages kept their English and how many go to translation. |
| Passage | `memory` in `GET /editions/{id}/segments/{n}`: outcome, reason, carried revision/draft provenance (`policy_current` against the edition's glossary and guidelines now, `policy_current_when_carried` as the checkpoint found it), and suggestions with policy compatibility and the earlier Tibetan when it differs. The Review tab tells the same: a resolved “Carried from the earlier source” thread and an open “Earlier English for this passage” thread with **Use this wording**. |
| Report | `GET /editions/{id}/carry-forward?after=&limit=&outcome=` |
| Resume | `POST /editions/{id}/carry-forward` with `MemoryCarryForward` carries into an existing child edition, for example one created before this change. It is idempotent and never carries a passage twice. |
| Suggestion | `POST /editions/{id}/segments/{n}/memory-suggestions` with `MemoryReuse` applies only an offered candidate (never one already carried), through native memory reuse with draft guards. A retry of an applied operation returns its answer. |
| CLI | `passage`, `carry-forward EDITION [--outcome …]`, `carry-forward-run EDITION --operation-id ID`, `use-memory-suggestion EDITION SEGMENT RECORD --operation-id ID --expected-sequence N --expected-parent-revision N`. |

Shared hosted projects route the three new operations to the owning library ([project access](../../kanava/project_access.py)).

## Verification

- Backend tests ([test_carry_forward.py](../../tests/test_carry_forward.py)) cover:
  - a localized correction: neighbours retranslated, alignment rebound, marks carried, Ready not carried, job queued;
  - suggestions, finish retry and resume without duplicates;
  - outdated English kept outdated, and refusal into a binding with different instructions or another purpose;
  - protected destination drafts;
  - review currentness under the new binding;
  - imported working drafts carried as drafts and skipped by native translation;
  - CLI/API parity, and refusal of a suggestion for another passage.
- The browser test ([carry-forward.spec.ts](../../tests/browser/carry-forward.spec.ts)) checks the finish summary, carried rows, the provenance thread, a corrected line's suggestion and its guarded draft.
- [Real-book evidence](evidence/translation-memory-carry-forward.json) comes from a copy of a 340-passage book with two editions:
  - correcting passage 170 carried 337 passages per edition in a 3.25 s Finish;
  - the pipeline would translate only passages 169–171;
  - CLI and API show identical text, mapping and provenance;
  - repeat runs add nothing, and the backup integrity audit passes.
- Token snapshots no longer reparse the whole manifest for every passage. Carrying 337 passages takes 1.4 s, and cost grows linearly with book length.

## Known limits

- On that book every AI review was already stale, because the English predates #88. The queued job would therefore review the carried passages again (review calls, not translation), as a job over the parent edition would.
- Golden Edition evidence is compared per passage. A correction to a Golden Edition source carries only passages without witness variants, because the new version has no evidence.
