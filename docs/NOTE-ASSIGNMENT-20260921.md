# Optional note assignment — 21 September 2026

Implementation checkpoint: `754af7a16e67ce9f14996a1a9a0938c9291b19e2`.

Reviewer and Translator are mutually exclusive toggle buttons in both the original-post composer and saved threads. Clicking the active role clears it, leaving both buttons off and the thread explicitly Unassigned. No third button is added.

New original posts default to Translator. Existing notes and recovered drafts retain their earlier assignment; the new default does not reassign historical work. An explicit unassigned composer choice survives closing/reopening and reload, even before text is entered.

Unassigning an open Translator thread uses the existing cancellation path. No new AI work is queued for Unassigned or Reviewer. A late result from cancelled work cannot alter the translation. Comments inherit the thread context; assignment and Open/Completed/Closed remain separate. The original author is not relabelled by changing assignment.

Tooltips describe Assign or Unassign as appropriate, with the existing 1.1-second delay. Both icon buttons expose their pressed state and remain keyboard-operable. Metadata and revision history explicitly show Unassigned. The pane help explains the default and deselection behaviour.

## Verification

| Check | Result |
|---|---|
| Complete backend suite | 433 passed; two existing dependency deprecation warnings |
| Complete browser suite | 213 passed |
| Three new assignment cases, repeated twice | 6 passed |
| Production build, TypeScript, project lint, whitespace | Passed |
| Running-main check | Default, both toggles, unassigned state, close; no JavaScript errors |

New tests cover default assignment, preserving historical defaults, both non-AI roles, cancellation while queued and running, late-result rejection, history and reload, comments, project/pair consistency, and keyboard toggles. Older reviewer-workflow fixtures now select Reviewer explicitly rather than depending on the superseded default. The full run exposed an existing race between glossary selection and opening its table. Collection actions now wait until selection saving finishes. A delayed-response test reproduced the problem before the fix; that test and the original large-paste case then passed three times each.

The live check used only the unsent composer, with no note writes or AI requests. The user's source, accepted translations, drafts, Ready decisions, notes and glossary match the pre-work fingerprint. The same preview library remains in use.

The [evidence index](evidence/note-assignment-20260921.json) records the exact implementation commit and hashes for the logs and data/startup checks.
