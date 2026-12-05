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
