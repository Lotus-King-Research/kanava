# One design system — 24 September 2026

This is stage 1 of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) ([#5](https://github.com/mikkokotila/kanava/issues/5)). Every interface value now comes from one token layer derived from the appearance registry, and Stylelint rejects values outside it. Passage text, the data model, publication output and the integrity guarantees are unchanged.

## Tokens

`frontend/src/styles/tokens.css` defines every value the interface uses. Its only inputs are the registry parameters in the generated `defaults.css`, which the Appearance panel updates live. Values the user can adjust remain registry parameters; the steps derived from them are computed once, in the tokens layer.

| Dimension | Before | Now |
| --- | --- | --- |
| Interface text | 48 font-size expressions; one editor view rendered 8 sizes (10.14–19.95 px) | 11 · 12 · 13 · 15 px, and 20 · 28 px for display. Whole pixels, scaled by Interface text size |
| Spacing | 15 multipliers of an 8 px unit and 24 raw px values | 4 · 8 · 12 · 16 · 24 · 32 · 48 · 64 px, scaled by Interface spacing, in whole pixels |
| Controls | 28, 32, 34, 35, 38, 42 and 54 px | 24 · 32 · 40 px from Control height |
| Chrome | bar 56 px, toolbar 55 px, pane headers 78–81 px | One chrome height (control height + 16 px = 48 px) for the bar, toolbar, pane headers and sticky column headers |
| Surfaces | 35 `color-mix()` calls in 14 steps | Ground, raised, overlay and selected, one hairline and one border, mixed only in the tokens layer from the three palette colours |
| Elevation | 12 distinct shadows, some with fixed alpha | One popover and one dialog shadow, both from Shadow intensity |
| Radii | 8 values | 4 px for controls and 8 px for containers, from Corner radius |
| Motion | CSS 130–380 ms with three easings; script 100–240 ms | 120 · 180 · 240 ms and one curve. `motion.ts` reads the same tokens, and reduced motion sets all three to zero |
| Layers | z-index −1, 1, 2, 3, 6, 8, 10, 40, 100 | raised · pane · toast; dialogs, popovers and tooltips use the browser's top layer |
| Breakpoints | 700, 760, 800, 850, 1100 and 1200 px across nine stylesheets | Compact below 900 px and wide from 1600 px; `breakpoints.ts` gives scripts the same queries |
| Dates | Three formats | One formatter, `dates.ts` |

Three registry defaults moved onto the scale: Control height 34 → 32 px, Icon size 17 → 18 px and Corner radius 5 → 4 px. Saved preferences keep their values.

## Structure and enforcement

`styles/index.css` is the only stylesheet entry. It declares `@layer tokens, base, components, features`, so the cascade no longer depends on script import order. The nine stylesheets moved under `frontend/src/styles/`: `base.css` holds element defaults, `components.css` the shared controls, dialogs, popovers, notices and tooltips, and `pane-kit.css` the pane grammar. Rules for 21 classes that no longer render, including the removed sidebar, and a hidden duplicate tooltip were deleted. `!important` fell from 6 uses to 2.

Stylelint 17.15.0 is pinned and runs in `npm run build`, or alone as `npm run lint:css`. Outside the tokens layer it rejects:

- px values other than 1 px hairlines;
- colour literals and colour mixes;
- direct use of the scale parameters (interface size, density, control height, icon size, radius, shadow and surface parameters);
- literal durations and easings;
- unnamed z-index values;
- font sizes and radii that are not tokens;
- media queries on any width but the two breakpoints.

## Interface changes

- **Headings.** `h1`–`h5` are interface headings (28 and 20 px display in the heading family, then 13 and 12 px semibold). Pane titles are 15 px semibold, section labels 11 px capitals, and pane body text 13 px. Research, dictionary and note content keep their own registry sizes.
- **Pane kit.** A header with title, context line and actions; labelled sections; a field row; an empty state; footer actions; and one disclosure chevron that replaces the browser's ▶ on every `<details>` and toggle. Every context-pane header uses the kit. The Versions pane uses it throughout, and the Glossary pane uses its sections. Dialogs now close with the same × as panes. Stage 3 moves the remaining panes onto it.
- **One line across the window.** The bar, toolbar and pane headers are one chrome height, so their rules sit at 48 and 96 px (previously 56, 111, 134 and 137 px).
- **Focus.** Fields draw the focus ring over their own border instead of 3 px outside it; other controls keep a 2 px offset.
- **Dates.** "16:03" today, "yesterday", "14 Sep" this year and "14 Sep 2025" before that, in the reader's locale. Hovering shows the exact local time; `datetime` keeps the original value.
- **Passages.** Rows no longer tint on hover; the active passage uses the raised surface.
- **Narrow layouts.** Panes become sheets below 900 px (previously 1200 px). A pair stacks, Tibetan above translation, when the text area is narrower than 60 rem, whether the window is small or panes are open. At 1024 px with a pane open, the translation is now visible beside the pane instead of hidden under it. The passage tool row wraps with flexbox rather than a nested container query; the nested query left the translation column without layout when pairs stacked as a pane opened. The editor toolbar scrolls instead of letting its filters overlap the icons.

## Not changed in this stage

- **Passage rhythm.** Passage text keeps the Layout sliders' rhythm, so a verse row still has 12.1 and 15.9 px of padding at the default row padding. Stage 2 re-derives row spacing when the per-passage tool line goes away.
- **Pane motion.** The context pane still animates its width; stage 3 replaces that animation.
- **Unused slider.** The Layout group still exposes "Project sidebar width", which has had no effect since the sidebar was removed on 20 September.

## Verification

The tested code checkpoint is `cb26aba93924f4d3ccf6b86a68db52a1b4a3f136`, which builds on `9aa6ebb91f95421675dfee7b18ecc1d31c4104a9`.

- **Backend and build.** All **441 backend tests** passed. Ruff, TypeScript, Stylelint and the production build passed.
- **Browser timing check.** The final full run on this commit passed **237 of 238 browser tests**. The exception was the 20,000-passage Reader timing check: warm navigation took 1006.7 ms against its 1000 ms limit, with 328 projects in the shared test library at that point. Run on its own five times, it passed each time at 542–563 ms, against 556–677 ms for the build before this change under the same conditions. The same check also failed once on the unchanged build during a baseline run. The previous full run on this code passed all 238; it came before two edits that removed three unused tokens and reworded a comment.
- **Browser suite.** The 238 browser tests include 8 new checks in `tests/browser/design-system.spec.ts`:
  - The type-scale and 4 px-grid sweeps cover the Library, editor, Reader, nine context panes, Versions, both popovers and nine dialogs.
  - Every bar, toolbar and pane-header rule in the top 150 px falls at 48 or 96 px.
  - Density at 0.8 and 1.5, and interface text size at 12 and 18 px, each changed every visible control.
  - Focus-ring offsets, the pane kit, motion tokens in script and CSS (including reduced motion), a single date formatter and Stylelint's rejection of raw values are each checked.
- **Reference copy.** The same sweeps on a copy of the reference library, at 1440 × 900 across 24 screens, found interface sizes of exactly 11, 12, 13, 15, 20 and 28 px. There were no fractional or off-scale sizes and no off-grid padding, margin or gap.
- **Negative control.** Density 1.1 produced 32 grid findings. Injected sizes of 14 px and 11.5 px and a 10 px padding were each flagged.
- **Style comparison.** A computed-style comparison of the same 24 screens before and after the change found no display, visibility or position changes other than those intended.
- **Widths.** Layout checks ran at 1920, 1440, 1280, 1024, 899 and 740 px; the page never scrolled horizontally.

See [machine-readable evidence](evidence/design-system-20260924.json) and [screenshots and logs](evidence/design-system-20260924/).

## Data protection

The original reference database remains byte-identical to its fingerprint `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Visual checks used a separate copy served with workers disabled; browser tests use isolated libraries. No model request was made and no Ready decision was recorded.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/design-system.spec.ts
```
