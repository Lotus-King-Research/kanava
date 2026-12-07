# Coherence: one page kit, one language, the working loop (5 December 2026)

The review [Kanava Coherence Review](https://claude.ai/artifact/Qgy1QmPD5YHjaGUjVfBd95) (main @ f0bd7ff) found that the frame from the 3 December structure work held, and that what still made Kanava feel like many parts sat in three layers: how each page is assembled (A), the words and numbers it shows (V), and the working loop at real window sizes (W), plus eight defects (B). The owner approved its plan and decisions Q8–Q12 on 5 December 2026:

- **Q8** Below the docking width the text re-breaks once when the inspector opens, instead of the inspector covering it.
- **Q9** One palette on ⌘K; ⌘P opens it on passages; pipeline switches leave its default list and never run on a bare Enter.
- **Q10** The Library opens with "Waiting for you" across every text.
- **Q11** Alignment for the result, link for one pair, Word matching for the switch; mapping and relationship leave what people read.
- **Q12** The serif sets the work's text and the one title of a place or dialog; everything else the app says is sans.

Branch `claude/coherence` (from origin/main 7d2f9b0). Each stage ends in checks in `tests/browser/coherence.spec.ts`.

## Stage 0 · defects

| ID | Change | Check |
| --- | --- | --- |
| B1 | Settings opens another section at its top (`settingsPlace` resets the place body's scroll). | B1 |
| B2 | The inspector's Review summary, status sentence and note bodies wrap plainly; `text-wrap: pretty` pulled their last lines short in the 318 px column. | B2 |
| B3 | Choosing another passage clears a selection left in the one before, so no stale mark stays on screen. | B3 |
| B4 | A menu opened with the pointer starts at its first item without the keyboard's focus ring (`FloatingPanel`, `focusVisible`). | B4 |
| B5 | Edit source shows Retry source save only after a save to the library has failed. | B5 |
| B7 | The Library's attention phrases agree with their numbers ("1 passage needs alignment", "1 unaccepted draft"), server side (`desk.attention_counts`) and in the table's edition rows (`labels.count`). | `tests/test_desk.py` |
| W9 | Saving from the bar no longer adds a toast that repeats the bar. | W9 |
| A8 | The native file picker keeps its control and label but draws its button as the interface's own. | A8 |

Every Stage 0 browser check failed on the f0bd7ff bundle and passes after. Withdrawn after a closer look: **B6** ("Use this source edition" on the edition in use) also re-shows the text at that source and is exercised by the settings concurrency tests, so it stays; **B8** (a new collection named "Glossary and guidelines") is accurate, because one collection holds both the glossary and the guidelines.

## Stage 1 · one page kit

| ID | Change | Check |
| --- | --- | --- |
| A1 | One place frame: a place's header takes its content's measure (`--place-measure`; `data-width` form or full; the measured `--scrollbar`), so title, actions and content share one left edge. | A1 at 1440 and 1920 |
| A2 | Four heading roles in `base.css`: the title of a place or dialog (Lora 20/500), a section (15/600), a subsection, summary or legend (13/600), and a group label (11/500, capitals). Local label fonts are gone. | A2 (at most four computed styles) |
| A3 | One rule for actions (`actionBar`, `apart`): at the end of what they act on, to the right, the main action last, Discard set apart at the left. Model catalogue, Dictionaries, Sources, Processing, Backups, References, completed import and Golden Edition use it. | A3 |
| A4 | Guidelines in the Glossary's frame: the collection first, then the guidelines, then Advanced with the Glossary's groups in the Glossary's order. Undo and Redo stay above the guidelines, and the draft's own recovery (Retry draft save, Keep as a separate draft) in their action bar, as the Glossary has them; Advanced opens by itself for a collection not applied yet, so its name and scope are set before the first revision fixes the scope. | A4 |
| A5 | One empty state (`emptyState`): what will appear, and the action that starts it (References, Notes, Glossary, witnesses). An empty External review shows no section and keeps polling. | A5 |
| A6 | A place that saves on its own terms says where its work stands in the header's save line (`announceSave`, `.place-save`): Guidelines' draft, the model catalogue's Unsaved changes, Edit source. | A6 |
| A7 | The serif rule (Q12): the display face for a place or dialog's title and the work's text only; the inspector's sentences and the Review overview are sans. | A7 |

Not done as planned: the Stylelint rule for heading fonts. The A2 check (at most four computed heading styles across the places) guards the roles instead.

## Stage 2 · one language

| ID | Change | Check |
| --- | --- | --- |
| V1 | Alignment for the result, link for one pair, Word matching for the switch; mapping and relationship are gone from what people read (about 50 strings). | V1–V2 (retired-word scan of every place, Settings section, inspector tab and the palette) |
| V2 | Passage, note, finding, glossary and guidelines in their PRODUCT.md forms: "Passage by passage", "Dividing into passages", "Note replies", "Findings", History by who made a revision (`originLabel`). Settings › Sources says Show this source on the edition in use (B6). | V1–V2 |
| V3 | "Passage 9" outside the gutter (`passageLabel`); the gutter alone pads its numbers. Continue names the edition as the bar does ("Readable · en"). | V3 |
| V4 | Counts print their unit (`count`): "1 passage with findings", "1 finding to review", "3 notes, 1 open", the Library's "across 2 editions". | V4 |
| V5 | One idea of a finding, the one Ready asks about: translator questions, AI review findings, validation diagnostics and retained glossary checks (`passages.finding_count`). The gutter, the Contents rail, the filter, the Library and Mark Ready count the same thing. Mark Ready names a passage translated under an earlier glossary or guideline revision. | V4, `tests/test_passage_search.py`, `tests/test_desk.py` |

Kept: Publish's diagnostics still say "unresolved checks" in the publication documents themselves, where the count is of checks, not passages. (The weak-spots work of 7 December 2026 replaced these with "problems", counted for the whole text: E2 in [WEAK-SPOTS-20261207.md](WEAK-SPOTS-20261207.md).)

## Stage 3 · the working loop

| ID | Change | Check |
| --- | --- | --- |
| W1 | Below the docking width the text re-breaks once for the inspector (Q8): `PaneLayout` pins the inspector beside a narrower text block while at least 24 rem of text remains, and the passage being worked on keeps its place on screen through the re-break (`TextViewport.relayout(change, hold)`). | W1 at 1280×800 and 1024×768 |
| W2 | Find marks its words in both scripts with the CSS Custom Highlight API (`find_marks.ts`), says "n of N", and steps with Enter and ⇧Enter. The reading index counts each passage's matches. | W2 |
| W3 | One palette (Q9): ⌘K's default list leaves out the pipeline switches, which appear only when typed; a switch run from the palette offers Undo. ⌘P opens it on passages. | W3 |
| W8 | Read's layouts are a Reading control in the bar; the menu keeps places and preferences, fits a laptop window, and its rows are control height. | W8 |

## Stage 4 · completeness

| ID | Change | Check |
| --- | --- | --- |
| W4 | The Library opens with Waiting for you (Q10): each text and edition with passages that are not Ready and have findings, which is what the inspector's foot calls Waiting for you, most recently active first, up to eight. Editions are read newest first and at most 16 of them, and without comparing the glossary (a passage marked Ready stays Ready, as its inspector says), so the band costs no more than a page of the Library's table, whatever the glossary's size. One click opens the first such passage at its Review. `GET /api/library/waiting` serves the band and agents alike. | W4, `tests/test_desk.py` |
| W5 | A Processing line names the editions the run worked on, or the one passage a review, fix, alignment or note reply was about, its outcome, and how long it took. Translate untranslated passages appears only when an edition has passages without an accepted translation. | W5, `tests/test_history_pages.py` |
| W6 | "Install selected dictionaries (178 MiB)" in the catalogue and, when the chosen dictionaries are missing, in the Words tab, which follows the install on its status line and then looks up again. | W6 |
| W7 | Translation memory shows each other passage once, at its best version; the same passage in another edition of the text comes after the rest, labelled Other edition; a long match is cut to the matched words and a little either side. | W7 |
| W10 | A Golden Edition started from an open text names that text in its header and closes back to it at its passage. The base witness is chosen from the witnesses as they are entered, after them. | W10 |

Also fixed on the way: the first status poll no longer reloads a text that is still loading, which dropped the passage a link was opening.

Scope: Waiting for you lists the texts of the library the window has open; projects shared into a hosted account from another library are not in it yet.

Not done as planned: dictionary install progress in the processing chip. The chip follows a project's processing; a dictionary install belongs to the library, so its progress shows where it was started (the Words tab's status line, Settings › Dictionaries' resource activity).

## Verification

- Backend: `pytest -q`, all passing.
- `tests/browser/coherence.spec.ts`: 28 checks, every stage's "Done when", passing.
- Full browser suite (alternate port 8771, one worker): 441 passed, 18 failed, 4 skipped. The failures that came from renamed strings and the stage 3 layout were fixed in the specs; those and every other failure then passed on a fresh server (49 of 49). Four specs address port 8754 directly and passed there (12 of 12). Six fail only late in a full run, as they did before this work: `projects.spec` under load, and `passage-conversation` round one, which meets a shared glossary term an earlier spec leaves behind and so sees its glossary check as an open point.

