# One bar, visible status, and the Library as a desk — 24 September 2026

This is stage 5 of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) ([#9](https://github.com/mikkokotila/kanava/issues/9)). One 48 px bar replaces the two. It names the text, its edition and how far along it is; it holds Translate · Read · Publish; and it shows what the AI is doing and whether your work is saved. A left outline rail shows the text's headings, a map of every passage coloured by its state, and where you are. The Library opens with a Continue card and describes every text. The Reader shows the text alone. Edits save themselves, and the surface speaks the translator's language, with hashes and IDs behind Details. Passage text, the data model, publication output and the integrity guarantees are unchanged.

Keys are written as on a Mac. Elsewhere ⌘ is Ctrl and ⌥ is Alt.

## One bar (C1, C2)

The bar is one chrome height, 48 px, and holds three zones:

| Left | Centre | Right |
| --- | --- | --- |
| The text's title, with its English title as a second line; the edition; progress, "0 / 146 Ready" | **Translate · Read · Publish**, the current one marked | Processing status, save status, ⌘K and the menu |

- **The title** opens the Library. The English title is the readable edition's translation of the text's first heading (`kanava/desk.py`).
- **The edition menu** names the two default editions by their first word, "Readable · en" and "Word · en"; the full name is in its tooltip. Other names are shown as written.
- **Progress** counts passages marked Ready on their current accepted version. In Read mode a text that is not all Ready is marked **Draft** beside it (spec §19).
- **The modes** mark the current place with `aria-current` and an underline on the bar's rule. Publish is current while the publication window is open, and is only there when a text is open.
- **The bar gives up width in steps**: below about 1,530 px the palette field keeps its magnifier and keys, and the progress meter gives way to its words; below 1,300 px the title narrows; below about 1,090 px the English title and the progress go. Below the compact breakpoint the modes take a second row.

Two top bars of 111 px and 32 controls become one of 48 px and 9 controls. The review's duplicates are gone. Appearance is only in the menu, and Manage and Manage library are one entry, **Projects and editions**, which lists the open text first and then every other text. The menu holds each thing once, in four groups: the Library and New translation; this text's Glossary, Guidelines, Notes, and Projects and editions; Appearance, Workspace and Keyboard shortcuts; and Processing history, Backups and Dictionaries.

## Processing you can see (H1)

The status chip says what the AI is doing for this text, at all times:

| Chip | When |
| --- | --- |
| Translating 57 / 146, Reviewing passage 12 | A run is under way |
| Waiting · 2 | Work waits for its turn |
| Blocked · rate limited, Blocked · passage too long | Work stopped and needs you; **Retry** stands beside the chip |
| Failed · 3 passages | Some passages failed |
| Paused | Work is paused |
| Processing off | Work waits, but this library's processing is switched off |
| Idle | Nothing to do |

The chip's popover shows the current run with its progress, what needs you with the service's own message, Retry, and the way to the history and to the AI connection check. The history is a dialog, **Processing history**, with one line per run: what ran, how it ended, its progress, when, and its Pause, Resume or Cancel. A run's steps open under its line on demand. It stays current on its own, without a Refresh button.

The bar's status comes from one cheap request, `GET /api/projects/{id}/status`, polled every 1.5 s. It replaces the three job requests each poll used to make. Retry is `POST /api/projects/{id}/processing/resume`, which starts every blocked or failed run of the text again.

## One save state (H2)

The bar shows one save state for the whole window: **Saved**, **Saving…**, **Not saved**, **Changed elsewhere** or **Offline**. The most important state wins. Selecting it saves now (⌘S), or takes you to the passage that changed elsewhere.

Every edit now saves itself. Buttons remain only for creating things and for decisions:

| Before | Now |
| --- | --- |
| Save project details, Save edition name | Saved as you type; the bar's title follows |
| Save backup settings | Saved as you type |
| Save source phonetic exceptions | Saved as you type, once every row is complete |
| Save workspace layout | Saved as it changes, like every Appearance setting |
| Save resource (an existing reference or witness) | Saved as you type; a new one is **Add reference** or **Add witness** |
| Save note (an existing note) | Saved as you type and on closing; a new one is **Add note** or **Add reply** |
| Save word boundaries | Saved when you finish: **Done**, Esc, or leaving for another passage |
| Save mapping | The links already saved themselves into the draft; the button is the decision, **Accept revision** |
| Save policy revision, Save as separate draft | The changes already save themselves; **Apply changes** and **Keep as a separate draft** are the decisions |
| Save preset, Save guideline preset | **Create preset**, **Create copy**, **Rename preset**, **Update preset**; an existing guideline preset saves as you type |

The guarantees are unchanged. Each save still waits for the library's acknowledgement. Conflicts still show both versions. A failed save of a translation, a note or word boundaries is kept in this browser, and for any form the bar says **Not saved** until a save succeeds. An invalid value, such as an empty title, is not saved; the bar says so, and closing the form says which change was not kept. Undo stays the safety net.

## The outline rail (C5)

The Navigate passages popover is gone. Its parts now have their own places:

| Before, in Navigate passages | Now |
| --- | --- |
| Contents, a native menu | The rail's headings, the current section marked |
| Go to passage and Go | ⌘P and a number |
| Reading layout | A visible control in the rail, in Read mode |
| "3 of 146 · working text" | The rail's position, "3 / 146" |
| Refresh text | Nothing: the text stays current on its own |

The rail holds:

- the text's headings, the current section marked;
- a map of every passage, one line each, coloured by state: Ready in full ink, translated in muted ink, drafts fainter, and untranslated passages as the track; an accent notch marks AI findings, a frame the passages in view and a line the current one;
- the position, the count of passages with findings (which goes to the next one), the Ready count, and Previous and Next unresolved;
- in Read mode, the reading layout and **Show review state**.

The map is a slider: click a passage, or use the arrow keys, Page Up and Page Down, Home and End. Presses settle into one jump, which ⌘[ returns from. The position follows what you are reading: the active passage while it is in view, otherwise the first passage in view.

The rail never re-wraps the text. Where the window has room for the rail beside the text's full measure, with the inspector beside that, the rail is a 160 px column. Otherwise it is a strip in the text area's own margin, holding the map, and Contents opens it over the text; Esc closes it. Below the compact breakpoint the rail is hidden, and ⌘P remains.

## The Library as a desk (H3)

- **Continue** opens the Library: the text you opened last, or else the text edited last, with both titles and "Passage 57 of 146 · Readable (en) · 14:03". It is the edition and view you last used, and the passage there (`GET /api/projects/{id}/place`). A search hides it.
- **Every text** shows both titles and the author, each edition's progress as a bar and "0 / 146 Ready", when it was last edited, and its processing status. The summaries of a page of texts arrive in one request (`GET /api/library/desk`).
- **Entries line up with the search row**, because everything in the dialog scrolls together under a sticky search. The dialog is only as tall as what it holds.
- **New translation** sits beside the search, and its dialog's button now matches it: **Create translation**. The empty Library says to use it.

## The Reader, a quiet view (H4)

- **Text only by default.** A passage's number, state and Edit passage appear while it is hovered or focused, over the space before the next passage, so nothing moves. **Show review state**, in the rail, puts every passage's line back in the flow. Without hover, as on a tablet, the lines stay in the flow.
- **One vocabulary** with the editor: "Translated · awaiting review", as in the passage inspector (#2).
- **A rhythm.** A passage's parts sit 12 px apart. Passages, stanzas and lists stand 40 px apart. The lines of a stanza sit 24 px apart, or 8 px when each line is a single part, so verse reads as verse. Headings keep their own spacing. All of it derives from the Layout sliders.
- **Draft stays explicit** (spec §19): in Read mode the bar marks a text that is not all Ready as Draft.

## The translator's language (S5)

Hashes and IDs are behind **Details**: a version's fingerprint (SHA-256) and the dictionary catalogue's commit. The surface no longer says retained, immutable, checkpoint, segmentation, policy, pipeline, provenance or "bounded pages". Instead:

| Before | Now |
| --- | --- |
| The original source is retained. Edits are saved as a source-edition draft before a new immutable version is checkpointed. | Your original Tibetan text is always kept. Edits save as you go, and finishing creates a new version of the Tibetan text. |
| Machine stages run sequentially through the configured CLI. Editing remains available. History is loaded in bounded pages. | The AI works through the text step by step. You can keep editing meanwhile. |
| Recover policy drafts | Recover unsaved changes |
| Catalog 10d87f02e108 | The number of dictionary sources, with the catalogue's identifier behind Details |
| SHA-256 on every version | Behind the version's Details |
| Translator starts automatically. Any changes are saved as an AI draft, never marked Ready. | The AI translator responds on its own. What it changes arrives as a draft, never marked Ready. |
| Save failed · local copy retained | Not saved · kept in this browser |
| Checkpoint source and translate | Finish and translate |
| Policy impact | Affected passages |

The most common backend messages changed with them: frozen boundaries, conflicts, a passage too long for the AI, processing paused, and stale suggested links. Integrity diagnostics that only appear when a library is damaged keep their exact wording.

## Views stay current

Manual Refresh buttons are gone:

- the Notes pane and the versions history already polled;
- the glossary collections read themselves again when you come back to Kanava after it was hidden, unless you are working in them;
- the saved publications list follows each finished export;
- a passage filter reads itself again after a Ready decision, and after work elsewhere once you stop editing.

Appearance saves as it changes, so its "Refresh saved appearance" is gone too.

## Not changed in this stage

- **Integrity diagnostics** keep their exact technical wording.
- **Ready** stays a separate human decision; nothing here marks a passage Ready.
- **Passage text, publication output and the data model** are unchanged. The new endpoints read existing data; Retry resumes stopped runs, as Resume in the history always has.

## Verification

The code is on branch `ui-stage-5-bar-and-desk`, on top of `2093220` (the merge of stage 4). Its production bundle is `index-TnauTxye.js` with `index-CrhCWpTX.css`. The reference-copy evidence below was captured on `index-BYc2Lvqt.js`, which differs only in when the glossary pane reads its collections again: on coming back to a hidden window rather than on any window focus, and never while the entry editor is open.

- **Backend and build.** All **452 backend tests** passed: the 445 from before and 7 in `tests/test_desk.py` for the status, the Library summaries, Continue and Retry. Ruff, TypeScript, Stylelint and the production build passed.
- **Browser suite.** The suite now has 299 tests: the 293 from before, 7 in `tests/browser/bar-and-desk.spec.ts`, one for each Done-when item of #9, and one removed. The removed test covered a manual Refresh overtaking a delayed history poll, which can no longer happen now that the button is gone. The new tests cover:
  - the 48 px bar with the text's two titles, edition and progress, which follows a Ready decision; the current mode marked, including Publish; Draft in Read mode; no modes without a text; and each menu entry once;
  - the chip: Processing off, then Blocked · rate limited with Retry beside it and in its popover, and the history dialog one line per run;
  - one save state through Saving…, Saved and Offline, project details saved as you type with the bar following, and no Save buttons in Projects and editions, Backups or Workspace;
  - the rail's headings, map, position and findings, a keyboard jump on the map that Back returns from, and the strip at 1280 px, which opens over the text without moving a line;
  - the Library's Continue card, both titles, both editions' progress, last edit and status, entries aligned with the search row, a dialog as tall as its content, and Create translation;
  - the Reader's hidden review lines, shown on hover and with Show review state, the state names shared with the editor, and 12 px, stanza and 40 px spacing;
  - the translator's language on the editor, the inspector and the Library, and the fingerprint behind Details.
- **Full runs.** The final bundle passed all **299 browser tests** in 13.8 minutes. Earlier full runs on this branch turned up three things:
  - two intermittent failures in the glossary's entry editor. They came from this stage's glossary pane reading its collections again on any window focus, so it now does so only on coming back to a hidden window, and never while the entry editor is open;
  - a source-editing test that read a restored selection once, straight after a dialog closed. It now waits for the selection;
  - four faults in the app itself, all fixed:
    - the Reader's position notice went missing without the toolbar;
    - a rename rebuilt the bar and closed an open menu;
    - a closed processing popover stayed laid out;
    - the rail's heading buttons carried the passage attribute that tests and scripts use for rows.
- **Existing tests** now reach things through the new routes:
  - the menu for Glossary, Guidelines, Notes, Appearance, Workspace, Processing history and Projects and editions;
  - the bar's title for the Library;
  - Translate and Read for the views;
  - ⌘P for a passage, and the rail for the reading layout;
  - ⌘⌥R for Research, and ⌘F for find.

  Tests of labels and messages follow the new wording, and tests of autosaved forms wait for the save rather than clicking Save.
- **Reference copy.** A fresh copy of the reference library, served with workers disabled, was driven at 1280 × 800, 1440 × 900 and 1920 × 1000 ([evidence](evidence/bar-and-desk-20260924.json), [screenshots](evidence/bar-and-desk-20260924/)).
  - **The bar** was 48 px high with 9 controls at every width, and the modes were centred to the pixel. It showed:
    - the Tibetan title over "Here is Nonconceptuality: A Bank of Clouds in the Sky";
    - Readable · en and 0 / 146 Ready;
    - Idle and Saved.

    At 1920 px the palette field showed its words and the progress meter. At 1440 and 1280 px it kept its magnifier and keys, and progress kept its words.
  - **The rail** was a 160 px column in the editor at 1920 px and in the Reader at every width. In the editor at 1440 and 1280 px it was a 24 px strip that opened to 160 px over the text. It showed one heading, 1 / 146, ◆ 13 findings and ✓ 0 Ready. Twelve ↓ presses on the map settled on passage 13 in one jump, and Back returned to passage 1.
  - **Processing.** The chip's popover said "Idle · Nothing is running for this text." The history listed the 6 runs, each a 24 px line.
  - **The menu** held 12 entries in four groups.
  - **The Library dialog** was 453 px high, where it was fixed at 754 px before. Its entries lined up with the search row exactly. Continue said "Passage 1 of 146 · Readable (en) · Sep 17". The entry showed both titles, Readable · en 0 / 146 Ready, Word · en 0 / 146 Ready, Idle and Edited Sep 17.
  - **The Reader** hid each review line (opacity 0, out of the flow) until the passage was hovered. It measured 12 px between a passage's parts, 24.7 px between the lines of a stanza and 40 px between passages; the fractions are the lines' own boxes. The bar marked the text Draft.
  - **Versions** kept the fingerprint behind Details.
  - **Language.** None of the words listed above appeared on the editor, the Reader, the Library, the versions or the history. There were no page errors.

## Data protection

The original reference database remains byte-identical to its fingerprint `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Visual checks used separate copies served with workers disabled; browser tests use isolated libraries. No model request was made. No Ready decision or text change was made on the copies.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/bar-and-desk.spec.ts
```
