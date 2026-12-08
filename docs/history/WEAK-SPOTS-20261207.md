# Weak spots: answerable points, an honest Ready, one notes component (7 December 2026)

The review [Kanava Weak Spots](https://claude.ai/artifact/VhYspDqihEYaMkKaJDJpUn) (main @ a69b0ba) followed the Coherence Review (A/V/W/B) and the Structure Audit (F/D/L/M/N). It found the weakest place in daily use to be the passage Review tab, where notes have lived since PR #89. It folded eight kinds of item into one stream. Reviewer doubts, translator doubts and Kanava's checks said "Your turn" but had no controls, so Mark Ready settled them silently. It also found that notes looked and behaved differently in the Notes place. Its IDs are T (Review panel and notes), E (across the app), X (small defects) and U (underneath, in the code). The owner approved decisions Q13–Q17 on 7 December 2026:

- **Q13** Findings, doubts and checks get the same verbs as notes: Keep the wording, Ask the translator, Reply. Each answer is a backend record.
- **Q14** Ready says what it keeps, its notice offers Undo, and nothing asks first; the row's ring stops being a one-click approval.
- **Q15** The person is "You" everywhere; Reviewer, Translator and Editor name only the AI roles; "Ready for review" never appears beside Mark Ready.
- **Q16** Review shows what is open and your conversations; earlier rounds, revisions and versions become one History timeline.
- **Q17** The passage panel and the Notes place use one thread and one composer, with the same default recipient (no one).

Branch `claude/weak-spots` (from origin/main a69b0ba), one commit per stage. The agent workflows and attribution were preserved. Only a person grants Ready. Under the [current Ready rules](../TRANSLATION-WORKFLOW.md#ready-for-review-and-ready), an agent may reopen a passage and History credits Agent.

## Stage A · one notes component (Q16, Q17)

| ID | Change | Check |
| --- | --- | --- |
| T2, U1 | One thread view (`thread_view.ts`) and one composer (`thread_composer.ts`) in a passage's Review tab and in the Notes place: the same actions and names (the person is You) and the same default recipient (no one, until you choose the translator). | `passage-conversation.spec`, `annotation-assignment.spec`, `tests/test_note_threads.py` |
| T3 | A note can carry the words it is about from the start: a Note button in the Selection toolbar (and N with a selection), an anchor chip on the composer, and the words marked in the passage while you point at or work in a thread. A new passage note takes an optional anchor under the same exact-range rules as a reattachment. | `passage-conversation.spec`, `tests/test_note_threads.py` |
| T7 | Review shows only what is open and your conversations. History is one timeline: saved versions with review rounds, carried wording, settled suggestions and Ready among them; an accepted revision restores as a new draft. | `translation-versions.spec`, `carry-forward.spec` |
| T8 | One status line with chips (for you, with the translator, open notes) that filter the list, in place of the summary paragraph and the counting sentence. | `passage-conversation.spec` |
| T10 | The composer says whom a note is for in a To: chip that resets after sending; the button stays Add note. | `annotation-assignment.spec` |
| T11 | The rarer actions sit behind one ⋯ control; a note is edited in place, with its kind, references and apparatus behind Details. | `annotation-threads.spec`, `completion.spec` |

## Stage B · points and Ready (Q13, Q14)

| ID | Change | Check |
| --- | --- | --- |
| T1 | Points (`kanava/passage_points.py`): what the current review, the translator's own doubts and Kanava's checks raise about the accepted wording, each answered once: Keep the wording (reason optional; `POST /api/editions/{id}/segments/{n}/points/{point}`), Ask the translator or Reply (a note about the point). Each answer is a record bound to the revision and the exact evidence and attributed to whoever gave it; a new revision or review makes new points. | `tests/test_passage_points.py`, `passage-conversation.spec` |
| T5 | Points that name overlapping words merge into one point with both voices, answered once. | `tests/test_passage_points.py` |
| T4 | Ready says what it does: the foot names the open points and that Ready keeps the wording on them; Ready records them as kept, its notice offers Undo, and withdrawing Ready withdraws only those records. The row's ring shows state and opens Review; R and ⌘⌥↵ still mark Ready. | `pair-flow.spec`, `keyboard.spec`, `tests/test_passage_points.py` |
| U2 | The Ready flow moves out of `main.ts` into `passage_ready.ts`. | Typecheck, the specs above |

Counts in the gutter, the filters and the foot follow the answers, so a kept point is no longer open anywhere (`passage-search.spec`, `tests/test_passage_search.py`).

## Stage C · words and numbers (Q15)

| ID | Change | Check |
| --- | --- | --- |
| Q15, E1 | The person is You, and Reviewer, Translator and Editor name the AI roles. An AI-reviewed passage reads Reviewed. Only a person grants Ready. `labels.ts` writes the names. | `passage-conversation.spec`, PRODUCT.md's naming table |
| T6 | A change for every passage (guidelines, dictionaries, a new default) is said once for the edition in Contents ("N passages reviewed under earlier instructions") with **Review again**, which starts the same check a save does, follows Auto-review and is idempotent (`POST /api/editions/{id}/review-again`). A passage says it only when its own glossary terms changed. Contents reads the count again after a change (`reading-index?items=false`). | `tests/test_policy_notice.py`, `policy-imports.spec` |
| T9 | Kanava's own checks say what is wrong and what to do in plain words, with the check's name in a detail line (`plain_checks.ts`); model inputs and retained records are unchanged. | `passage-conversation.spec` |
| E2 | Publish counts the whole text's problems for a final publication once per setup, without saving or taking the write lock (`POST /api/projects/{id}/publication-problems`), grouped by kind with links to each passage; the draft banner names the count and the passages the preview page holds. One word, "problems", throughout. | `tests/test_publications.py`, `publications.spec` |

## Stage D · frames and leftovers

| ID | Change | Check |
| --- | --- | --- |
| E3 | Words leads with what applies to the passage: Selection (the words and, after ↔, what they are linked to), Glossary terms (those the selection meets first and marked), Translation memory and Alignment, then Dictionaries, Research and Phonetics. Without a selection one line says what selecting does; Glossary terms with none and Translation memory without a selection are hidden. Every section is named as a noun with its count. A selection on the passage text chooses the words to link in an open alignment editor. | `passage-inspector.spec`, `dictionaries.spec`, `coherence.spec` W6–W7 |
| E4 | Guidelines opens on the collection this project (else this edition) has in use and lists the collections that apply; a shared collection opens only when chosen, since writing in it changes every project's instructions; a new collection reads New collection · not saved yet; one formatting toolbar, on the field being written in. References has one New reference (New witness) in its header. While a place is open, no mode in the bar is lit. Edit source keeps the whole width, as a workspace. | `policies.spec`, `policy-drafts.spec`, `policy-prose.spec`, `coherence.spec` A5 |
| E5 | The Library's column heads say what they count when pointed at (Translated, Accepted, Ready, Waiting, Open notes, Processing & attention), and the footnote under the table is gone. Project details hold the editions and project settings; token accounting moves to Processing (Tokens). | `projects.spec`, `history-pages.spec` |
| E6 | The bar never cuts the edition short: the title gives way first. Publish chooses its editions in its own setup, so the bar shows no edition picker there. | `bar-and-desk.spec`, `publications.spec` |
| X1 | Tibetan titles in the Library, Continue and Waiting for you take a line height that holds their stacks (`--leading-bo-line`), so they no longer run into the English title. | Seen at 1440 × 900 |
| X2 | Settings › General names the Library's Archived filter. | `project-settings.spec` |
| X3 | Settings › Models shows one line per role: its slot and the model that slot names. | `model-catalog.spec` |
| X4 | After a reload, a window reopens the inspector at the tab it had. | `passage-inspector.spec` |

Not done, by the review's own advice: **U3** (the open Review tab polls every 2 seconds), fine at today's note counts.

## Verification

The regression run on the branch, 7 December 2026:

- `pytest -q`: 1376 passed, 15 skipped.
- `ruff check kanava tests scripts`: only the B007 in `kanava/translation.py`, which main already has.
- `npm run build` (TypeScript, stylelint, Vite) and `tsc --noEmit`: clean.
- The full browser suite (`npx playwright test`, 510 tests): 504 passed, 4 skipped and 2 failed. The last commit fixes both, and their specs pass again alongside `translation-versions`, `carry-forward`, `completed-packages` and `passage-inspector` (59 passed):
  - Imported English had lost the line that says where it came from ("supplied this English unchanged … word links by …") when stage A moved revisions out of Review. It is now a History event.
  - One test pressed the Review tool again after a reload that had already reopened the inspector (X4), which closes it.
- Earlier focused runs found three things, now fixed. The first two were in stage D, the third in a test helper left behind by stage A:
  - Guidelines opened a shared collection by default.
  - A toolbar hidden with `visibility` could not take focus from Link.
  - `qc.spec`'s note helper still used the composer's former kind picker.
- The owner's reference library was untouched: its `kanava.sqlite3` SHA-256 is unchanged (`34b77e4e…`). Visual checks ran on a copy with workers off.
