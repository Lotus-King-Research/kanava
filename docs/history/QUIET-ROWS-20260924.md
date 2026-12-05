# Quiet pair rows — 24 September 2026

This is stage 2 of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) ([#6](https://github.com/mikkokotila/kanava/issues/6)). It covers findings R1–R9 of the review and the per-passage part of K2. It also fixes [#2](https://github.com/mikkokotila/kanava/issues/2): the editor and the Reader now use one vocabulary for passage states. A passage's state now sits in its gutter, and its tools appear only while it is hovered, focused or active. Passage text, the data model, publication output and the integrity guarantees are unchanged.

## A row, before and after

Measured on a copy of the reference library at 1440 × 900 with the default appearance.

| | Before | Now |
| --- | --- | --- |
| Utility line | A status text, five tools and a style menu under every passage | None. Tools float above the first line of the hovered, focused or active passage |
| One-line list or verse row | 108 px | 56 px |
| Passages fully in view from 74 (a list) / from 7 | 7 / 7 | 10 / 11 |
| Length of the whole text | 19,622 px | 12,622 px (−36 %) |
| State | "Translated · awaiting review" written on all 146 rows | A glyph in the gutter, told apart by shape. Text only for exceptions |
| AI findings | Not shown on the row | A ◆ mark with its count on the 13 passages that have one |
| Style | "Paragraph ⌄" on every row | A tag only for other styles (H1–H5, Cit, Col); styles change from the ¶ tool |
| Rhythm | 28–30 px between every row, plus the utility line | Lines of a stanza or items of a list 8 px apart; paragraphs 16 px; 32 px around a stanza or list |
| Active passage | A 3.5 % band | A 4.5 % band with a 2 px accent rule in the gutter |
| Tab stops per passage | 8 | 1 |
| Selection and counterpart | The same maroon fill; on the Tibetan it covers the whole 48 px line | The selection is filled; the counterpart is underlined |
| Word boundaries | A second copy of the Tibetan, a reason field and six buttons | Edited on the Tibetan line; a bar with an optional reason, Save and Discard |
| Tibetan headings | Body leading: 44 px type on 88 px lines; the title's two lines take 176 px | Their own line height (1.5): 44 px on 66 px; 132 px |
| Tool cluster's right edge | 25 px past the text measure | On the measure |

## The gutter

The number sits on the middle of the first Tibetan line, and so does its state glyph, in every row and at every heading size:

| Glyph | State |
| --- | --- |
| ○ hollow circle | Awaiting translation |
| ◐ half circle | Draft |
| ● solid circle | Translated · awaiting review |
| ✓ check | Ready |
| ◌ dotted ring | Draft · alignment needs review |

Below them are marks for AI findings (◆ with a count) and note threads (with a count, in the accent colour while any is open), and a tag for any style other than Paragraph. Selecting a mark opens the passage's findings or notes. The glyph's name is its accessible label and its tooltip. Its colour only reinforces the shape; Ready and alignment use the accent.

`passage_state.ts` holds the vocabulary: the four stages, their labels, the glyphs and the passage filter names. The editor row, the editor's save status and the Reader all use it. The Reader used to call an accepted translation that is not yet Ready "Draft · awaiting review" and an unaccepted draft "Draft · edited". It now says "Translated · awaiting review" and "Draft", as the editor does (#2). The row's status text now appears only for an exception: "Saving…", "Save failed · local copy retained", "Save conflict · local copy retained", "Incoming edit · local copy retained", "Draft" and "Draft · alignment needs review". The element keeps `data-stage`, `data-activity` and `data-aligned` for scripts and tests.

The AI finding count follows the same rule as the "AI findings" passage filter: the revision's translation issues plus the latest AI review's findings, with a review that did not pass counting once when it names none. The server computes it once (`kanava/passages.py`) for both the filter and the editing window.

## Tools

The six tools (word boundaries, alignment, notes, versions, Ready and a new ¶ style menu) form one floating cluster. It sits just above the passage's first line and ends on the text measure, so the row never gains a line. The cluster is transparent and takes no clicks until its passage is hovered, focused or active. It stays in the accessibility tree for every passage.

The translation is each passage's only tab stop. Ctrl/⌘ + Alt + P moves to the active passage's toolbar, ← and → move between tools, and Esc returns to the text. The number and the gutter marks respond to the pointer and are out of the tab order.

The style menu lists the eight styles, with the current one checked. Scrolling dismisses it. A style is stored against the source version as before, so it applies to every edition of that source.

## Rhythm

Each row's space above it depends on the passage before it. The viewport works this out from the reading index, which now carries each passage's list item:

- **Line:** the next line of a stanza (consecutive verse passages with the same style), or the next item of the same list. Space: Verse rhythm × Space between pairs, 8 px at the defaults.
- **Paragraph:** consecutive prose passages. Space: 2 × Paragraph rhythm × Space between pairs, 16 px.
- **Break:** the start or end of a stanza or list, a change between verse and prose, or passages that are not neighbours in a filtered view. Space: 4 × Space between pairs, 32 px.
- **Headings** keep Space before and Space after.

Every value is rounded to the 4 px grid in `tokens.css`. In the reference text, passages 74–82 now read as one list and 7–10 as a tight list before the prose resumes at 11. When the text area is too narrow for two columns and each pair stacks, pairs are spaced at least twice as far apart as the two halves of a pair, 24 px at the defaults.

## Word boundaries

The Tibetan line itself is the editing surface. Space splits the word at the caret. Backspace or Delete at a boundary, or over a selection, joins. ⌘Z undoes, Ctrl/⌘ + Enter saves and Esc closes. Any input that would change the source text is refused. A segmented underline marks each word. It takes no space, so the line never re-wraps, and it is horizontal so it cannot be mistaken for a shad.

The bar below the row has a "?" with the explanation, an optional reason, Discard and Save. When the reason is left empty, the saved correction describes itself, for example "Corrected Tibetan word boundaries of passage 13 in the editor: 1 split, 0 joins". The recovery journal, the conflict review ("Review recovered boundaries"), the new snapshot on save and the mapping review that follows are unchanged.

## Also

- **Tibetan heading line height** is a new Headings parameter (`heading-bo-leading`, default 1.5). The Latin one is now labelled "Latin line height".
- **The counterpart highlight** is a 2 px underline in the lighter accent, 0.3 em below the text, with no fill.
- **The Tibetan selection** still fills its line box, because the font's own metrics make that line tall. The counterpart, which is what the review found indistinguishable, no longer fills anything.
- **Room above the first passage.** An editor passage that is opened or jumped to now starts below the text area's top padding, not flush with its edge, so its tools are never clipped.
- **Tooltips** now also name the gutter's state glyph and style tag, after the same 1.1 s delay as the icon tools.

## Not changed in this stage

- **The context pane** is stage 3 (#7). The findings mark opens the Alignment pane at its review section until the Review tab exists. Alignment, Notes and Versions remain separate tools until they become inspector tabs.
- **The Reader** keeps its own rhythm; only its state labels changed.
- **Publication output** and the Layout sliders' meaning in the Reader and in publications are unchanged.

## Verification

The tested code checkpoint is `d175c421e0a3a7503a8c162ae273efbbd8870507`, which builds on `ea7a7d567cf1932e8ff6a27a1993eeb88302503d`.

- **Backend and build.** All **443 backend tests** passed, including two new ones for the AI finding count. Ruff, TypeScript, Stylelint and the production build passed.
- **Browser suite.** The suite has 248 tests: the 238 from before and 10 new checks in `tests/browser/quiet-rows.spec.ts`, one for each Done-when item of #6 plus the stacked layout. They run on a new fixture with a title, a stanza, a twelve-item list, prose, a colophon, an AI finding and an untranslated line.
  - The previous full run, on this code before the last test-side fixes, passed 241 of 248. The 7 failures were tests that clicked a tool on a passage the pointer never hovered, and one that expected a gap between the status text and the tools. After those fixes, the six affected spec files (49 tests) passed.
  - The final full run on this commit passed **all 248 browser tests** in 12.2 minutes ([log](evidence/quiet-rows-20260924/browser.txt)). A rebuild from the commit produced the same content-hashed bundle that was tested.
- **Existing tests.** They now wait on the status line's `data-activity`, `data-stage` and `data-aligned` instead of its wording. They hover a passage before clicking its tools, as a pointer must. They split and join words on the Tibetan line and pick styles from the ¶ menu. The rhythm check in `pair-flow.spec.ts` now expects a paragraph's space between prose pairs instead of two to three lines.
- **Reference copy.** Fresh copies of the reference library, served with workers disabled, were measured at 1440 × 900 before and after. The figures are in the table above and in the [evidence](evidence/quiet-rows-20260924.json). The Reader's label for passage 3 changed from "Draft · awaiting review" to "Translated · awaiting review", matching the editor.
- **Widths.** 1440, 1024 with Notes open (stacked) and 740 px had no horizontal overflow.

See [machine-readable evidence](evidence/quiet-rows-20260924.json) and [screenshots](evidence/quiet-rows-20260924/).

## Data protection

The original reference database remains byte-identical to its fingerprint `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Visual checks used separate copies served with workers disabled; browser tests use isolated libraries. No model request was made. The only Ready decisions and word-boundary saves were made in the browser tests' temporary libraries.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/quiet-rows.spec.ts
```
