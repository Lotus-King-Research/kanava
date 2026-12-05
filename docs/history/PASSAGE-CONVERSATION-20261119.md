# Passage conversation — 2026-11-19

The passage inspector's Review tab is now the passage's conversation: everything raised, answered, changed and checked
about one passage, told as threads. It replaces the Review tab's stack of findings and suggestions and the separate
Notes tab, which folds into it. The inspector keeps three tabs: **Review · Words · History**.

This is the production form of the passage panel study (v4) the owner approved on 2026-11-19. The Editor and its final
pass come from PR #86 (project pipeline controls and Final edit); this change shows its work in the conversation.

## What the tab shows

1. **Where the passage stands**, in a sentence or two: who made the first draft, how many review rounds there were, who
   revised it, what the latest review said, and whether the editor suggests a final wording.
2. **A new thread at the top**, one quiet line that opens as you write. It asks no one until you press
   *Ask the translator*; then the translator replies in the thread and saves any change as a draft, as before.
3. **Open threads**, newest first and never reordered while you read. Each says whose turn it is:
   *Your turn*, *Waiting for the translator*, *Translator writing…*, or *Acknowledged at Ready*.
   - A finding of the current review is a thread from the **Reviewer**, anchored on the words it is about (English and
     Tibetan). A suggested replacement shows as the change it would make, with *Use this wording* and
     *Keep the current one* (the same decision as before; ⌘⌥Y and ⌘⌥N still decide a focused suggestion).
   - The translator's own uncertainty, Kanava's validation and glossary checks, and suggestions no finding names
     (research, external review corrections) are threads too.
   - The **Editor's** final pass (PR #86) arrives as its own threads: a question it returns to review
     ("asks before the final pass") and a wording it suggests ("suggests a final wording").
   - Notes are threads with their comments in order. A comment can be answered on its own. *Resolve*,
     *Ask the translator*, *Pause the translator* / *Try again*, and under *More*: edit the first post, post history,
     close without completing (with a reason) and unassign.
4. **Resolved** threads fold to one line: completed or closed notes, settled suggestions, and each **earlier review
   round**, told in order from the reviewer's findings to the revision that answered them and the next review's verdict.
5. When the passage is Ready, a short colophon says how it got there.

What arrived since you last looked at a passage is marked once (*New since you last looked*); your own words never are.
The seen mark is kept per passage on this device only.

## The foot

The inspector's foot says where the passage stands — *Waiting for you*, *Ready for your review*, *Not reviewed yet*,
*The translator is revising*, *The reviewer is checking the revision*, *Ready* — and, in one sentence, what is open by
whose turn it is: "One thread is yours to settle, one waits for the translator, and one is open. Ready acknowledges
them." It holds **Mark Ready** (⌘⌥↵, unchanged, still acknowledging the findings), *Ask the translator to revise*
(the existing one-round fix; *Allow another round* after the auto-fix limit) and *Pause* / *Resume* / *Try again* for a
correction round in progress.

## What did not change

- No new API operation, rule or storage: every action uses the operations the earlier tabs used (threads, comments,
  assignment, retry, job control, proposal decisions, `/fix`, Ready). Kanava's history, review and proposal records are
  read as they are.
- The project's notes still open in their dialog, with search, filters, scope and paging.
- External reviews and *References & advanced* stay at the foot of the Review tab.
- Form recovery for new threads, replies and edits, and the default 350 px inspector width (a wider default would take
  the outline rail's column at 1920 px; the edge still resizes the inspector).

## Not in this change

Asking the AI **Reviewer** or the **Editor** a question and getting a reply. Kanava's two review transports
(Antigravity and the Gemini API) only return reviews, and PR #86's editor only runs its final pass; replies from either
need their own work. The translator answers questions as before.

## Verification

- `tests/browser/passage-conversation.spec.ts`: a review round told as one thread; the editor's question and wording;
  the foot's counts and Ready; the new-since-you-looked mark.
- Thread, assignment, recovery, QC, inspector, keyboard, command-layer, external-review, review-refresh and version
  specs updated to the conversation, keeping each behaviour they guard.
- Full browser suite on the final code: 330 passed, 4 skipped, 1 failed. The failure, `history-pages.spec.ts`
  (processing history step records), fails the same way on main without this change (`KeyError: 'request_id'` in the
  test server's history fixture). After rebasing onto #88, the overlapping specs (dictionary access, conversation,
  threads, inspector, review refresh, design system) passed again: 59 of 59. `tsc`, Stylelint and the build are clean.
- Screenshots of the real panel on a sandboxed copy of the reference library (workers off, synthetic notes, review and
  editor suggestion; nothing called a model) are in `docs/evidence/passage-conversation-20261119/`:
  `passage-49-window.png` (the window), `passage-49-threads.png` (an editor question, a note answered by the
  translator, the reviewer's finding and the translator's uncertainty), `passage-50-review-suggestion.png` and
  `passage-51-editor-final-pass.png`.
