# Home comforts — 25 September 2026

This is stage 6 of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) ([#10](https://github.com/mikkokotila/kanava/issues/10)), the last stage. These are the things that make Kanava a place of its own:
- It installs as its own window, and says so when its server is stopped.
- A daylight theme, built from the same three colours, serves bright rooms.
- Focus mode (⌘.) leaves the text alone, with the passage you are working on held on one line.
- Tibetan in labels, fields and mixed text is Noto Serif Tibetan at about 1.3× the Latin beside it, and its stacks are never cut.
- Every icon is on one 20-unit grid with one 1.5 px stroke.

Passage text, its line breaks, the data model, publication output and the integrity guarantees are unchanged. Dark stays the default.

Keys are written as on a Mac. Elsewhere ⌘ is Ctrl and ⌥ is Alt.

## An app you can move into (H5)

Kanava now has a web app manifest and icons:
- It opens in a standalone window at `/` and takes the theme colour `#262421`.
- The icons come at 192 px and 512 px, plus a maskable 512 px version and an SVG.
- Chromium reports nothing that stops an install.

To install it, open Kanava in your browser:
- **Chrome or Edge:** use the install button in the address bar, or the menu's **Cast, save and share → Install page as app**.
- **Safari:** choose **File → Add to Dock**.

Kanava then has its own window, a Dock icon, a place in ⌘-Tab and no browser chrome. An install belongs to the address it came from. Install from `http://127.0.0.1:8743`, where `uv run kanava` serves by default, and a library served on another port installs as a separate app.

- **The icon.** The letter ཀ with its tsheg, from the bundled Noto Serif Tibetan at its bold weight, in the palette's three colours: the letter in `#E0DBD2`, the tsheg in `#874454`, on `#262421`. There is a rounded version for the Dock and a full-bleed maskable version for systems that cut their own shape. `scripts/app_icon_svgs.py` draws the SVG sources, and `scripts/app_icons.mjs` renders the PNGs.
- **A stopped server.** If the window opens or reloads while Kanava's server is not running, a small service worker answers instead of the browser's error. It shows *Kanava is not running*, suggests `uv run kanava`, and reconnects by itself once the server is back. It caches nothing and answers nothing else, so the interface is always the one the server sends.
- **The title bar** takes the page's colour in either theme.
- **The Content Security Policy stays strict.** It forbids inline script, so the few lines that open Kanava in its last theme are a file, `theme.js`.

## Daylight (H5)

**Theme** is a new setting in Appearance, under Palette and surfaces:
- **Dark**, the default.
- **Daylight**.
- **Match the system**, which follows macOS as it switches between light and dark.

The Theme setting works like every other appearance setting. It can be set for all texts, for one text, or for the Editor or the Reader alone, and it has no bearing on publications.

The palette offers **Daylight theme**, **Dark theme** and **Theme: match the system**. The menu shows **Daylight** as a check item.

Daylight is made from the same three colours, as spec §20.1 requires:
- The foreground colour, lightened 40% toward white, becomes the page.
- The background colour becomes the ink.
- The accent keeps its value.
- Surfaces, rules and muted ink are mixed from these, as in dark.
- The accent text is darkened less than it is lightened in dark, and shadows and the scrim are lighter.

Every colour outside the token file now passes through the roles `--ink`, `--ground` and `--on-accent`. Stylelint forbids the raw palette parameters anywhere else, so a new rule cannot miss the theme.

| Measured on the reference copy | Dark | Daylight |
| --- | --- | --- |
| Page · ink | `#262421` · `#E0DBD2` | `#ECE9E4` · `#262421` |
| Ink on the page | 11.23:1 | 12.78:1 |
| Muted text on the page | 5.59:1 | 5.49:1 |
| Accent text on the page | 5.37:1 | 6.63:1 |
| Light text on the maroon fill | 5.10:1 | 5.10:1 |

The next start opens in the last theme before the settings arrive, so a daylight window never flashes dark.

## Focus mode (H5)

**⌘.** leaves the text alone. The bar and the outline rail step aside, the inspector closes, and the text keeps its width, so no line re-wraps. It is also in the menu, as a check item, and in the palette.

- **One line.** The active passage is held on a line about two fifths down the window: 342 px down at 1440 × 900 and 380 px at 1920 × 1000.
  - When the active passage changes (J/K, a click, ⌘P, ] or a search result), the new one glides to that line.
  - While you type, the text stays where it is.
  - The text has room above and below, so the first and last passages can reach the line.
- **The rest recede**, to 30% opacity, and to 60% under the pointer.
- **In the Reader,** the passage on the line is the held one, and it changes as you scroll: a reading line.
- **The bar comes back** while the pointer rests on the window's top edge, while it holds keyboard focus or an open menu, and by itself when a save needs attention: Not saved, Changed elsewhere or Offline. It overlays the text rather than pushing it down.
- **A whole session works inside it:**
  - editing, which saves as always;
  - J/K and the passage keys R and F/W/N/H;
  - the inspector, which opens on request and closes back to focus;
  - ⌘F, ⌘K, ⌘P, ⌘[ and ⌘];
  - the text-size keys;
  - switching between Translate and Read.
- **Esc leaves** once nothing else is open: first it leaves a translation, then it closes the inspector or find, and then it leaves focus mode. ⌘. toggles it at any time.
- The mode survives a reload of the window. It ends if the text closes.

## Tibetan inside the interface (S6)

On the reference copy, the stage 5 build showed the review's findings:
- The bar's Tibetan title was 15 px in a box that cut its vowels.
- The Tibetan quoted in a finding was the Latin 15 px.
- The find field drew Tibetan at 12 px in the system's Tibetan face, Kokonor, which cannot even shape a stack like ཀྵྣཱ.

Now:
- **Two faces from the bundled Noto Serif Tibetan.** Neither changes passage text.
  - *Kanava Tibetan* is for anything marked as Tibetan. Its metrics are taken from its ink, so a line centres its letters.
  - *Kanava Tibetan Inline* covers only the Tibetan block, at 1.3× through `size-adjust`. It comes first in the interface's font stacks for labels, fields and prose, so Tibetan anywhere in the interface is Noto at 1.3× while Latin falls through to the chosen interface font. Its metrics reach as high and as deep as a stack goes, since a field with the normal line height takes its line box from them and cuts its text there.
- **Sizes.** Tibetan stands at 1.3× the Latin step it sits beside, in whole pixels: 12 → 16, 13 → 17, 15 → 20.
- **Mixed text is marked.** `tibetan.ts` wraps each run of Tibetan in mixed interface text in `<span lang="bo">`, so it takes the face, the size and a taller line, and is announced as Tibetan. This covers findings, notes, the relationship list and messages. Quoted passage text keeps the text's own size and gains `lang="bo"`.
- **Fields hold whole stacks.** A field whose value holds Tibetan grows to 40 px, with its line box taken from the Tibetan face:
  - find, the switcher and the Library's search;
  - titles and authors in Projects and editions;
  - the glossary's *Add a word*.

  *Add a word* no longer sets Tibetan at 20 px on a 40 px line with the text's metrics, which is what cut the tops of its stacks. The switcher's field keeps its 48 px either way.
- **Single-line labels** that end in an ellipsis now cut only sideways, so no vowel above or stack below is lost: the bar's title, pane titles and quick-open rows.
- **Both faces load at start** from the file the text already uses, so the first Tibetan in a field is never drawn in the system's face first.

| Reference copy, 1440 and 1920 px | Stage 5 | Stage 6 |
| --- | --- | --- |
| Bar title (Tibetan) | 15 px, box cuts its ink (36 of 39 rows) | 17 px, nothing cut (40 of 40) |
| Finding "གང་དུ་ཡང་ can also mean…" | 15 px, as the Latin; unmarked | 20 px Noto, `lang="bo"` |
| Find field with ཕྱྭ་ཀྵྣཱ | 12 px Kokonor in 32 px | Noto at 1.3× in 40 px; 31 of 32 rows |
| Switcher with ནམ་མཁའ | 15 px Kokonor | Noto at 1.3×; 48 px kept |
| Library author ཀློང་ཆེན་རབ་འབྱམས། | about 11.4 px at the review, 15 px in stage 5 | 16 px Noto |

## One icon set (S7)

Every icon is on one 20-unit grid, drawn inside 2–18. Circles have a radius of 7.25 about the centre, and squares are a little smaller, so both read the same size. The stroke is 1.5 px and stays 1.5 px at any rendered size (`vector-effect: non-scaling-stroke`), so a 16 px passage tool and a 20 px bar icon weigh the same.

- **Sizes.** Icons render at 20 px, the grid's own size, in the bar and panes; the icon-size default moves from 18 to 20. The passage tools and the magnifier on the bar's ⌘K button use 16 px, four fifths. The gutter's state glyphs are on the same grid at 9 px.
- **Before,** there were two grids, 24 and 12 units. Strokes scaled with the icon, so a 1.5-unit line drew at 1.125 px in the bar and 1.0 px among the passage tools. Icons spanned 10 to 19.6 units of a 20-unit square: the link overflowed, and close and the chevrons were small.
- **After,** there is one grid, a 1.5 px stroke everywhere, and icons span 11 to 15 units.
- **Redrawn on the grid:**
  - Alignment is taller, at the weight of its neighbours.
  - The Ready check circle uses the common stroke.
  - Open gains a centre dot, so it no longer reads as an empty circle.
  - Close and the chevrons are larger.
  - Every other icon is redrawn to the same rules.
- **Removed:** five icons that nothing used (play, edition, source, reader and command).

`icons-side-by-side.png` shows each icon before and after, at 20 px, 16 px and 2×.

## Also in this stage

- **The find bar fix.** Typing a word and pressing Esc within 300 ms used to close the find bar and then reopen it filtered. Its debounced update now does nothing once the bar has closed. This came from stage 4, and the focus-mode test found it.
- **#1** (a dictionary lookup treating an English selection as Wylie) was fixed in stage 3, and its test in `passage-inspector.spec.ts` still passes.

## Not changed in this stage

- **Passage text:** its faces, sizes, leading and line breaks. The text column keeps its own Tibetan.
- **The data model, publication output and integrity guarantees.** The new setting, Theme, is one more appearance parameter.
- **Dark** stays the designed default (spec §20.1).

## Verification

The code is on branch `ui-stage-6-home-comforts`, on top of `86170a6` (the merge of stage 5). Its production bundle is `index-CJWjL9Ds.js` with `index-eGgnyMCR.css`.

- **Backend and build.** All **455 backend tests** passed: the 452 from before and 3 in `tests/test_home_comforts.py`. Those cover the Theme setting, the icon size and the files served beside the interface. Ruff, TypeScript, Stylelint and the production build passed.
- **Browser suite.** It now has 304 tests: the 299 from before and 5 in `tests/browser/home-comforts.spec.ts`, one per Done-when item.
  - **Installable:** the page names its manifest and icons, and Chromium reports no installability error. Each icon is the size it claims. The service worker holds the origin, answers a stopped server with its page, and the window reconnects.
  - **Daylight:** dark is the default. The setting is in Appearance, and its preview follows it. The measured colours derive from the three parameters, and contrasts are at least 12:1 for ink and 4.5:1 for muted and accent text. The theme colour follows. The next start opens in daylight before the settings arrive, and Match the system follows the system both ways.
  - **Focus mode:** the chrome steps aside, the active passage is held on the line to within 2 px, and the rest are at 30%. A whole session works inside: typing saves, J moves, R marks Ready, F opens the review and Esc closes it, and find works. The edge brings the bar back, and so does an Offline save. A reload keeps the mode, the Reader holds the passage on the line as it scrolls, and Esc leaves.
  - **Tibetan:** the Library's search, find and the switcher hold a string with ཀྵྣཱ in Noto without cutting its stacks, and the title and author fields hold the text's Tibetan title and author the same way. Each field's ink is as tall as the same text set freely. The bar's title is 17 px and uncut. The finding's Tibetan is wrapped at 1.3× its text and drawn in Noto. The switcher lists the Tibetan title at 17 px, and the Library the author at 16 px.
  - **Icons:** every icon in the running interface uses the 20-unit grid and a 1.5 px non-scaling stroke. Each sits inside the grid and spans 10 to 15.5 units, at 20 px in the bar and inspector and 16 px among the tools.
- **Existing tests.** The design-system type audit now accepts Tibetan at 1.3× a step of the scale. A source-editing test now waits for the Reader before opening the menu: switching views rebuilds the bar, which closed a menu opened too early.
- **Full runs.** The first full run passed 297 of 299. Its two failures were the type audit and that race, both fixed. A second run passed all 304, and the final bundle passed all **304 browser tests** in 14.8 minutes.
- **Reference copies.** Fresh copies of the reference library, served with workers disabled, were measured on the stage 5 build (`main` 86170a6) and on this one, at 1440 × 900 and 1920 × 1000 ([evidence](evidence/home-comforts-20260925.json), [screenshots](evidence/home-comforts-20260925/)). The tables above give the Tibetan and colour measurements.
  - **Focus mode:** passage 13 was held exactly on the line. J held passage 14 there, and the other passages were at 30%. The top edge brought the bar to the top, the Reader held passage 17 on the line, and Esc brought back the 48 px bar and the rail.
  - **Icons:** 225 icons in the running interface at 1440 px, and 247 at 1920 px. All were on one 20-unit grid with one 1.5 px non-scaling stroke, at 9, 16 or 20 px, spanning 13 to 14.5 units. Before, there were two grids, strokes that scaled, and sizes of 9, 16 and 18 px.
  - **Installable:** there were no manifest or installability errors, and the service worker's scope was the origin. The stopped-server page appeared offline and the window reconnected.
  - **The menu** holds 14 entries in four groups: Focus mode and Daylight join the settings group.
  - There were no page errors.

## Data protection

The original reference database remains byte-identical to its fingerprint `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Visual checks used separate copies served with workers disabled, and browser tests use isolated libraries. No model request was made. No text was typed and no Ready decision was made on the copies. The only change to them was the Theme setting, which the evidence set and then reset.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/home-comforts.spec.ts
uvx --from fonttools python scripts/app_icon_svgs.py && node scripts/app_icons.mjs   # the app icons
```
