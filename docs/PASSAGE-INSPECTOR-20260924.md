# The passage inspector — 24 September 2026

This is stage 3 of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) ([#7](https://github.com/mikkokotila/kanava/issues/7)). The right-hand pane is now the passage inspector. It shows only the selected passage, in four tabs: Review, Words, Notes and History. Tools that are not about a passage have their own homes: a full-screen view for glossary and guideline collections, and a dialog for everything else. Opening, closing or switching the inspector no longer re-wraps a single line of text. This stage also fixes [#1](https://github.com/mikkokotila/kanava/issues/1): an English selection is looked up by the Tibetan it is aligned with. Passage text, the data model, publication output and the integrity guarantees are unchanged.

## Where each tool lives now

| Before | Now |
| --- | --- |
| Alignment pane: review findings and suggestions | **Review** tab, shown first |
| Alignment pane: word grouping, relationships, mapping proposals | **Words** tab, Alignment section |
| Alignment pane: "Edit KVP phonetics" | **Words** tab, KVP phonetics section |
| Research pane: AI commands, translation memory, source corpus | **Words** tab, Ask AI section. Instant local answers come first |
| Research pane: Padma dictionaries | **Words** tab, Dictionaries section: the only lookup |
| Annotations pane (a passage's notes) | **Notes** tab |
| Left-side Versions pane, and "Revision history" | **History** tab: saved versions, then accepted revisions |
| Glossary pane: the passage's terms, a match for the selection, adding the selection | **Words** tab |
| Glossary pane: whole collections | Full-screen **Glossary** view; Esc returns to the same passage, selection and place |
| Guidelines pane | Full-screen **Guidelines** view; its findings are in **Review** |
| Appearance pane | **Appearance** dialog, whose preview shows the current passage |
| Processing pane | **Processing** dialog |
| Backups pane | **Library backups** dialog |
| Dictionaries pane: catalogue and lookup | **Padma dictionaries** dialog: the catalogue only |
| Project-wide Notes pane | **Notes** dialog; choosing a thread's passage opens that passage's Notes tab |

The row tools keep their names. Alignment opens Words at the alignment, Annotations opens Notes, and Versions opens History. The findings mark opens Review and the notes mark opens Notes. The Research button and Ctrl/⌘ + Alt + R open Words with its AI commands. Ctrl/⌘ + Alt + M opens the alignment. The Glossary and Guidelines links, the Appearance and Processing links, the menu's Backups and Dictionaries, and the toolbar's Notes button each open their new home. `tests/browser/passage-inspector.spec.ts` checks every entry point, one test each.

## The inspector

- **Header.** The passage number ("Passage 13"), the passage's translation on one line, ‹ › to move to the previous or next passage, a pin (shown only when the inspector floats over the text, below), and Close.
- **Tabs.** Review, Words, Notes and History, with counts: "Review 2 · Words · Notes · History 1". Review counts findings and open suggestions, Notes counts threads, and History counts accepted revisions. The tabs are one tab stop; ← and → move between them, and Home and End jump to the ends. The tab body is a `tabpanel`.
- **Footer.** Ready, with its shortcut, Ctrl/⌘ + Alt + ↵. The button says what it will do: "Mark Ready", "Mark Ready · acknowledge 2 findings" or "Reopen review". It is disabled until a revision is accepted. When the footer names findings, pressing it records the acknowledgement. The row's Ready tool and the shortcut still ask in a dialog.
- **One side surface.** Every passage tool opens a tab of the same inspector. The left-side Versions pane is gone, so nothing competes for the other side of the text.
- **Keyboard.** A row tool used from the keyboard moves focus to its tab. Esc closes the inspector and returns focus to where it was.

Review shows the findings on open, without scrolling. For passage 13 of the reference text, the first finding sits 116 px down a 666 px pane. Before, it was 1,342 px down an 804 px pane, below the fold.

## Line breaks never depend on the chrome

The pair block now has a fixed measure. Its full measure is the width at which the translation column reaches the translation measure. At the defaults this is 1,330 px: the gutter, the Tibetan column's share of the row, the translation measure, the column gap and the inset. The block is never wider than its full measure. `pane_layout.ts` sets its width once from the window, so opening the inspector does not change it. The inspector then takes one of three places:

- **Beside** the text, where the window has room for the full measure and the inspector. The inspector takes the margin and the block slides over; the slide animates `transform` only.
- **Over** the text, where there is not enough room. The inspector floats below the toolbar with a shadow, and the block stays where it is. The toolbar stays in reach.
- **Pinned**, if you pin the inspector while it floats. The block takes a narrower width once, and keeps it while the inspector comes and goes, so it re-wraps only when you pin or unpin.

Below 900 px the inspector is a sheet, as before.

The app may grow by the inspector's width beyond the workspace width, which now bounds the text area. At 1920 px the inspector therefore sits beside the text; before, the text area shrank to make room for it.

Measured on a copy of the reference library with the default appearance:

| Window | Rows whose lines changed when the pane opened, before | Text area while opening, before | Now: where the inspector goes | Now: rows changed on open, Review, History, close | Now: text block |
| --- | --- | --- | --- | --- | --- |
| 1280 × 900 | 7 of 18 | shrinks 1280 → 930 px over 22 frames | over the text | 0 of 19 | 1,217 px, constant |
| 1440 × 900 | 4 of 19 | shrinks 1440 → 1090 px | over the text | 0 of 20 | 1,330 px, constant |
| 1920 × 900 | 2 of 19 | shrinks 1680 → 1330 px | beside the text | 0 of 20 | 1,330 px, constant; slides 175 px |

Pinned at 1280 and 1440, the block is 867 and 1,027 px wide, and closing and reopening the inspector changed no row. Only `opacity` and `transform` animate on the inspector and the text block. Colour changes on buttons and tabs are the controls' own state.

## One width

The inspector has one width, the `inspector-width` appearance parameter (350 px, 280–640). Drag its edge, or focus the edge and use ← and → (16 px; Shift for 64 px), Home and End. The width is saved where its value comes from: Global by default, or the project or view layer that sets it. The Workspace dialog's slider now sets the same value.

The Research pane's own width (`research-width`) and the retired sidebar's (`sidebar-width`) are retired registry parameters. Saved values of them move to `retired_values`, as the server has always done for retired controls, and a browser recovery copy that still holds one is recovered without them. A project's portable workspace `inspector_width` is no longer applied.

## Words

Words answers the selection as soon as you make it:

- **Selection:** the selected text, its counterpart from the saved alignment (the translation for Tibetan, the Tibetan for a translation), and the glossary terms that match it. "Add to glossary" opens the Glossary with both words in its quick entry.
- **Dictionaries:** the selection's Tibetan, looked up at once in the selected Padma dictionaries. An English selection is looked up by the Tibetan it is aligned with, not by its English (#1). An exact headword without a final tsheg is tried with one. The field also takes a typed query in Tibetan or Wylie, with a headword, part-of-headword or definition search. This is the one lookup; "Manage" opens the catalogue.
- **Translation memory:** earlier translations of the selection's Tibetan, excluding this passage.
- **Terms in this passage:** every glossary term that applies, with those matching the selection first. The editing window now returns them (`terms` in `kanava/editing.py`).
- **Ask AI:** the AI commands, then translation memory and source corpus search, collapsed unless you asked for research.
- **Alignment** and **KVP phonetics**, unchanged inside. Alignment is collapsed unless a tool or Ctrl/⌘ + Alt + M opened it.

## Full-screen views and dialogs

Glossary and Guidelines take the whole text area, with the pane kit's header, "About Glossary" and Close. The text and its toolbar behind them are inert. Esc, or Close, returns to the same passage, selection and focus, and to the same place in the text, to within a pixel. It also reopens the inspector if it was open. In the glossary table, Esc first leaves the cell, then closes the table, then the view. Opening a view while the previous one fades out hands over what the first was to restore.

Appearance, Processing, Backups, the dictionary catalogue and the project's notes are dialogs. Appearance's preview shows the passage you are working on, and closing it restores the caret. The Workspace dialog's slider now starts at the current width; a range input clamps a value set before its bounds, so it used to start at the minimum.

## Also

- The policy impact list's "Open affected passage" opens that passage's Review tab.
- Notifications are as wide as a popover. They used the Research pane's width.
- A second Esc while the glossary table fades out no longer starts a second close.
- The inspector's tab content goes when the project changes or source editing starts.

## Not changed in this stage

- **Keyboard controls for Appearance** come in stage 4 (#8), and **processing status in the bar** in stage 5 (#9).
- **The Notes tab** keeps the thread pane's own rail ("Passage 13", filters, refresh). It repeats the passage number the header already shows.
- **Publication output**, the Reader's layout and source editing are unchanged.

## Verification

The tested code checkpoint is `76decadc6cedaebcdfd29fcd2814b85a8926d2be`, which builds on `0181870` (the merge of stage 2). Its production bundle is `index-Buhuwhr8.js` with `index-B_aeMH4E.css`, and a clean `npm run build` reproduces the same bundle.

- **Backend and build.** All **445 backend tests** passed. Two are new: the passage state's `terms`, and the two retired pane widths kept as retired values. Ruff, TypeScript, Stylelint and the production build passed.
- **Browser suite.** The suite has 283 tests: the 248 from before and 35 new ones.
  - `tests/browser/passage-inspector.spec.ts` has 34. There is one or more for each Done-when item of #7, one per entry point (18), line counts at 1280, 1440 and 1920 px with pinning, the inspector floating below the toolbar, typing with the inspector open, Ready in the footer, Esc in the glossary table, and recovering a copy that holds the retired widths.
  - `tests/browser/dictionaries.spec.ts` has one more: an English selection is looked up by its aligned Tibetan (#1).
  - The final full run passed **all 283 browser tests** in 13.3 minutes ([log](evidence/passage-inspector-20260924/browser.txt)).
- **Existing tests.** They now find findings and suggestions in Review, versions in History, and notes in the Notes tab or dialog. They close the Appearance dialog before switching views, and find glossary and guideline content in the full-screen views. The two policy race tests leave the Guidelines view before moving on, instead of opening Notes over it.
  - The suite's window is now 1920 × 1000; it was 1500 × 1000. The text block is 1,330 px at both widths, so rows lay out as before, but the inspector now sits beside the text. The new spec covers narrower windows.
  - One editor test uses a 600 px-high window, so that the passage it expects to leave the virtual window does so whatever the rows' width. It failed at 1920 px on the stage 2 build too.
- **Reference copy.** Fresh copies of the reference library, served with workers disabled, were measured before and after. The figures are in the tables above and in the [evidence](evidence/passage-inspector-20260924.json). In the Reader at 1280 and 1440 px, the inspector sits beside the 700 px reading measure, and opening it changed no row.
- **Widths.** At 740 px the inspector is a sheet, and there is no horizontal overflow.

See [machine-readable evidence](evidence/passage-inspector-20260924.json) and [screenshots](evidence/passage-inspector-20260924/). The two `before-` screenshots are the stage 2 build: Notes at 1440 px, and Alignment for passage 13 with its findings out of view.

## Data protection

The original reference database remains byte-identical to its fingerprint `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Visual checks used separate copies served with workers disabled; browser tests use isolated libraries. No model request was made. The only Ready decisions, width changes, dictionary imports and glossary entries were made in the browser tests' temporary libraries or in the copies.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/passage-inspector.spec.ts
```
