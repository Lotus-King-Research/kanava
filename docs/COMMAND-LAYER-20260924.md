# The command layer — 24 September 2026

This is stage 4 of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) ([#8](https://github.com/mikkokotila/kanava/issues/8)). Kanava can now be driven from the keyboard. ⌘K lists every command with its keys and ⌘P goes to a passage, a text or a glossary term. ⌘[ and ⌘] return across jumps. Esc lifts you from a translation to the passage, where single keys review it. F6 moves between the bar, the text and the inspector in one keystroke. ⌘F finds in the text, with scopes and counted filters, and a selection in a translation offers its formatting in a bubble. This stage also fixes [#3](https://github.com/mikkokotila/kanava/issues/3): every form dialog opens on its first field. Passage text, the data model, publication output and the integrity guarantees are unchanged.

Keys are written as on a Mac. Elsewhere ⌘ is Ctrl and ⌥ is Alt.

## The keys

| Keys | Command |
| --- | --- |
| ⌘K | Command palette. With a selection in a translation, ⌘K is Link, as before |
| ⌘P | Go to a passage (by number or words), a text or a glossary term |
| ⌘[ · ⌘] | Back · forward across jumps |
| F6 · ⇧F6, or ⌘⌥. · ⌘⌥⇧. | Next · previous region: the bar, the toolbar, the text, the inspector |
| ⌘F, or / at passage level | Find in the text |
| ⌘⇧F | Search the whole project |
| ⌘/ | Keyboard shortcuts |
| ⌘⌥= · ⌘⌥− · ⌘⌥0 | Larger · smaller · default text |
| Esc in a translation | Passage level |

At passage level:

| Keys | Command |
| --- | --- |
| J · K, or ↓ · ↑ | Next · previous passage |
| ↵ | Edit the passage (the caret goes to the end of its translation) |
| R | Mark Ready, or reopen review |
| F · W · N · H | Review · Words · Notes · History tab (focus stays on the passage) |
| ] · [ | Next · previous unresolved passage |
| / | Find in the text |
| Esc | Close the inspector |

The chords from before are unchanged: ⌘⌥R Research, ⌘⌥M Alignment, ⌘⌥↵ Ready, ⌘⌥↑ · ↓ unresolved passages, ⌘⌥← · → relationships, ⌘⌥Y · N a focused suggestion, ⌘⌥P the passage's tools, ⌘⌥, Appearance, ⌘Z · ⌘⇧Z, ⌘B · ⌘I and ⌘S. Every shortcut still waits for an input method to finish composing.

## One registry

Every command is registered once, in `frontend/src/commands.ts`, with its title, group, keys, other words it answers to, and when it applies. Four things read the registry:

- the command palette;
- the keyboard;
- tooltips, which show a control's keys;
- the Keyboard shortcuts dialog, which is generated from it.

Every control in the bar, the toolbar and the application menu is bound to its command (`data-command`), and a browser test checks that each one is in the palette.

## ⌘K and ⌘P

- **⌘K** lists the commands that apply now, in groups: Go, Passage, Find, Edit, Text, View, Project, Library and Help. Each shows its keys. On the reference text, with no passage selected, it lists 48 commands, 17 of them with keys. Typing matches titles and other words, and a title typed in full comes first. "align", for example, finds the "Alignment needs attention" filter, and Alignment itself once a passage is selected. The list keeps one tab stop: ↑ and ↓ move, ↵ runs, and Esc returns focus to where it was.
- **⌘P** takes:
  - a passage number;
  - words, found in this edition's translation and its Tibetan and shown with the passage's text;
  - a text's title;
  - a glossary term, which opens its collection at that term.
  It is also the fast path to another text.

## Back and forward

A jump records where you were in the window's history, then adds an entry for where it went. Jumps include:

- the switcher;
- a project search result;
- the next or previous unresolved passage;
- a note's passage;
- an earlier translation's origin;
- the Contents list and the passage field in Navigate passages;
- another text or edition.

Each entry holds the text, the edition, the view, the active passage and the exact reading position. Scrolling and choosing a passage keep the current entry up to date, so ⌘[ returns to where you actually were. It also returns you to passage level if you left from there. A jump that goes nowhere adds nothing, and ⌘[ at the first entry says so instead of leaving Kanava. The browser's own Back and Forward do the same.

## Passage level

Esc in a translation lifts focus to its passage, shown as the active band with a focus ring. Single keys then review the passage (see the table above). ↵ drops back into the text. A passage takes focus only from the keyboard: a click or a press never lands on it, so letters typed after clicking cannot mark anything Ready. The keys wait for composition, like every shortcut.

A passage can be reviewed from start to finish without the pointer:

1. F opens its findings.
2. R marks it Ready. If findings remain, the acknowledgement dialog opens with its button focused, so ↵ confirms.
3. ] goes to the next passage that is not Ready.

## Regions and pane focus

F6 moves between the regions, and ⇧F6 goes back. Where the browser takes F6, ⌘⌥. and ⌘⌥⇧. do the same. The regions are:

- the bar;
- the toolbar;
- the text, or the Glossary or Guidelines view;
- the inspector.

Each region remembers where its focus was. The text is entered at passage level and the inspector at its selected tab. Reaching the inspector from the text takes one keystroke; the review measured 94 Tab presses.

A pane opened from the keyboard now takes focus: a tab from the palette, Research (⌘⌥R), Alignment (⌘⌥M) and the row tools. The passage-level tab keys leave focus on the passage, so the review loop continues, and F6 is one keystroke into the tab.

## Find and search

**⌘F** opens the find bar below the toolbar. It holds:

- the words;
- where to look: All, Tibetan, Translation or Notes, as chips;
- which passages to show, as chips with counts among the passages that match the words.

The words apply as you type, and ↵ applies them at once. The scope is the same model as project search. Esc closes the bar and shows every passage again. A find or filter that is kept reopens with the text.

When nothing matches, the text says so and offers the way back:

- A filter with nothing in it confirms the good news, for example "No passages need alignment. All 146 are aligned." It offers **Show all passages**.
- Words found nowhere say where they were looked for. They offer **Search the whole project**.
- Words found only outside the chosen filter give that count and offer to show those passages.

**⌘⇧F** searches the whole project, with the same scope chips, taking the words and scope from the find bar. Results answer as you type; ↓ moves into them, and ↑ and ↓ between them.

## The toolbar

| Before | Now |
| --- | --- |
| Passage search, search scope and passage filter fields | The find bar (⌘F); its trigger is the toolbar's magnifier |
| Bold, Italic and Link, disabled unless the caret was in a translation | The selection bubble, over a selection in a translation; ⌘B, ⌘I and ⌘K as before |
| Add edition, Source editions (whose icon was labelled with the source edition in use), Search entire project | The palette. Its Source editions entry names the source edition in use, and project search is also ⌘⇧F and the find bar's "Whole project" |
| The edition menu | Unchanged; it moves to the main bar in stage 5 |

In stage 3 the toolbar held a search field, two menus for scope and filter, the edition menu and 14 icons. It now holds the edition menu and 9 icons: Find in text, Undo, Redo, Reader (or Editor), Research, Notes, Previous and Next unresolved, and Navigate passages. The review counted 4 fields and 18 icons before stage 2.

The bar gains one control, the command palette (⌘).

## Tooltips

A tooltip appears after half a second, where it took 1.1 s. While one is showing, or just after, the next appears at once. It names the control and shows its keys, and text buttons that have a shortcut, such as Appearance, now show one too. `aria-keyshortcuts` carries the same keys.

## Dialogs (#3)

The shared `dialog()` helper no longer lets Close take focus. Once the caller has added its content, focus goes to the first of these:

1. a field marked `autofocus`;
2. the first field;
3. the heading, for a dialog without fields.

Content that arrives later is still caught for the first moments, until you type or click. Close is kept last in the focus order and drawn at the top right. The Ready acknowledgement focuses its button, and New translation keeps focusing the Tibetan source.

## Text size and spacing

⌘⌥= and ⌘⌥− change the Tibetan by 2 px and the translation and phonetics by 1 px. ⌘⌥0 returns them to their defaults. Line spacing and the translation measure are palette commands: looser, tighter, wider, narrower, and default. A brief readout says what changed. Each value is written where it comes from, as the inspector's width is, so the change takes effect in this view.

## Not changed in this stage

- **The edition menu** stays in the toolbar until stage 5 (#9) moves it to the bar.
- **⌘1–⌘9** are not used; Chrome reserves them.
- **The Reader** has no passage level; F6 and the palette work there.

## Verification

The code is `bf13e4813a12b26e4f1e9171a49c48c298b69762`, on top of `f2d6f8a` (the merge of stage 3). Its production bundle is `index-DT7T2LZp.js` with `index-BLT2-RYt.css`.

- **Backend and build.** All **445 backend tests** passed; this stage changes no Python. Ruff, TypeScript, Stylelint and the production build passed.
- **Browser suite.** The suite now has 293 tests: the 283 from before and 10 in `tests/browser/command-layer.spec.ts`. Together they cover each Done-when item of #8, and #3:
  - the palette lists every command with its keys, and every control in the bar, the toolbar and the menu;
  - the switcher reaches a passage by number and by words, a glossary term, and another text;
  - back and forward work across a passage number, a project search result and the next unresolved passage;
  - a passage is reviewed without the pointer: F, R with its acknowledgement, ], J and K, ↵ and Esc, and the composition guard;
  - a pane opened from the keyboard takes focus, and F6, ⇧F6 and ⌘⌥. move between the regions;
  - tooltips appear after half a second, timed in the page, and then at once;
  - dialogs open on their first field and keep Close last: Add translation edition, New translation, Source editions, Workspace layout, Publish, Projects and editions, Add target language, and Edit text link;
  - find works with scopes, counts, empty states and ⌘⇧F;
  - the selection bubble works;
  - text size and line spacing work.
- **Full runs.**
  - A full run on the bundle before the last fixes passed 292 of 293 in 14.3 minutes. The one failure was the new find test's own race: it counted rows while the text reloaded. The test now waits for the reload, and it passed on the final bundle. That run's bundle differs from the final one only in the styles of the removed search fields, which are gone.
  - A full run on the final bundle was under way when this record was committed. Its first 72 tests, including all 10 new ones, had passed.
- **Existing tests.** They now reach passages through the new routes:
  - search, scope and filters through the find bar;
  - Add edition, Source editions and project search through the palette or ⌘⇧F;
  - Bold, Italic and Link through the selection bubble or ⌘I.

  Tooltip checks expect half a second, the Ready footer shows its chord from the registry, and source-edition tests read the edition in use from the palette's Source editions entry.
- **Timing.** The 20,000-passage reader check measured 597 and 600 ms when run alone; its limit is 1,000 ms. In a first full run, alongside the backend suite, it measured 1,212 ms.
- **Reference copy.** A fresh copy of the reference library, served with workers disabled, was driven from the keyboard at 1440 × 900 and 1920 × 1000 ([evidence](evidence/command-layer-20260924.json), [screenshots](evidence/command-layer-20260924/)). The results were the same at both sizes:
  - The palette listed 48 commands, 17 of them with keys, and no bar, toolbar or menu control was missing from it.
  - ⌘P 13 focused passage 13, and ⌘P 100 then ⌘[ and ⌘] went 13 → 100 → 13 → 100.
  - F opened Review with focus left on the passage. F6 reached the Review tab, and ⇧F6 returned to the passage.
  - The filters counted All passages 146, AI findings 13, Not Ready 146 and 0 for the rest. The alignment filter showed "No passages need alignment. All 146 are aligned. Show all passages".
  - The first tooltip opened 504 ms after the pointer arrived, and the next 2 ms after.
  - The bubble showed Bold ⌘B, Italic ⌘I and Link ⌘K.
  - Six dialogs opened on their first field with Close last: New translation on the Tibetan source, Publish on Source edition. There were no page errors.
- **Widths.** At 740 px the find bar wraps its filter chips beside their label, and there is no horizontal overflow.

## Data protection

The original reference database remains byte-identical to its fingerprint `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Visual checks used separate copies served with workers disabled; browser tests use isolated libraries. No model request was made. No Ready decision or text change was made on the copies. The text size keys were pressed and reset on a copy; every other Ready decision and glossary entry was made in the browser tests' temporary libraries.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/command-layer.spec.ts
```
