# GUI polish — 25 September 2026

With the six stages of the [interface roadmap](https://github.com/mikkokotila/kanava/issues/4) done, this pass goes over every screen for the finer detail:
- text and icons that miss the edge they should share;
- rules that disappear on the surfaces they divide;
- marks that sit beside the line they belong on;
- a few layouts that came apart.

It also changes the accent from maroon to gold, at the owner's request.

Composition and features are unchanged. Nothing moved to another place, and the only control added is the Contents rail's collapse toggle, which the owner asked for after a first look. The spacing stays on the 4 px grid, and passage text, its line breaks, the data model and publication output are untouched.

Measured before (main at `9bb9786`) and after, on fresh copies of the reference library with workers disabled. Screens were checked in both themes at 1440 × 900 and 1920 × 1000, and in a narrow 820 px window. Before-and-after images are in [the evidence folder](evidence/gui-polish-20260925) and the numbers are in [gui-polish-20260925.json](evidence/gui-polish-20260925.json).

## Gold

The accent is now `#B8913A`, an antique gold, replacing `#874454`. It is still the one accent, exposed in Appearance under Palette and surfaces.

| | Before | After |
| --- | --- | --- |
| Accent | `#874454` | `#B8913A` |
| Text on an accent fill | `#E0DBD2`, 5.10:1 | `#1E1A13`, 5.90:1 |
| Accent text on the page, dark | `#B48F93`, 5.37:1 | `#C0A058`, 6.20:1 |
| Accent text on a dialog or menu, dark | 4.51:1 | 5.20:1 |
| Accent text on the page, daylight | 6.63:1 | `#6F5B2D`, 5.40:1 |

- **Text on the accent is dark.** Gold is light, so white text on it would not read. Text on an accent fill is the accent's own hue taken nearly to black. An accent chosen in Appearance that is dark gets its light counterpart instead, so the text reads either way.
- **Accent text stays gold.** On the dark page it is the gold moved a little towards the ink, because the accent text lightening now defaults to 0.2, down from 0.5. Its range is now 0 to 0.8, down from 0.3. In daylight the same parameter darkens it to a bronze that reads on the light page.
- **Primary buttons respond to hover.** They move a little towards the ink: lighter in dark, darker in daylight. Before, they did not change.
- **The app icon's tsheg is gold.** `scripts/app_icon_svgs.py` and `scripts/app_icons.mjs` regenerated the icon.

Everything that carries the accent takes the gold:
- the current mode, the selected tab and focus rings;
- the Ready control and the finding marks;
- selected chips, checkboxes and sliders;
- text selection and the counterpart underline.

## Surfaces above the page

Dialogs, the palette, menus, popovers, tooltips and the passage tools are drawn one step lighter than the page.

**Hairlines are visible there now.** A hairline was mixed against the page, which made it the same colour as those surfaces. The rule inside a menu measured 1.00:1 against the menu. The dividers in the menu, in Processing history and in the processing popover could not be seen. Rules, borders, control fills, hovers and muted text now step from the surface they sit on, as they do from the page. The menu's rule is now 1.20:1, the same step as on the page.

**Controls in dialogs sit above the dialog.** Buttons, the Library's cards and entries, and the palette's selected row were drawn below the dialog, so they looked sunken. They are now one step lighter than the dialog, and a hover is one step lighter again. Fields stay one step below, as wells. On the page nothing changes.

**Daylight dialogs and menus are lit.** They are now lighter than the page, where before they were a shade darker. They follow the Surface lightening parameter, so at zero they are flat.

## One edge

These fixes are optical: they line up what the eye reads, the label or the glyph, rather than the box around it.

- **Quiet buttons.** A quiet button's label sits 12 px inside its box. Where one begins or ends a row, the label now lines up with the text around it, and its hover shape reaches into the margin. Examples: Manage, Edit KVP phonetics, Inherit, Reset all, Reset group, Archive text, Restore as a new draft, the processing popover's links, the publication actions, and the Guidelines actions. Quiet buttons also lost an invisible 1 px border, so the alignment is exact.
- **Icons at the end of a header.** The glyph now meets the edge, not its button. The inspector's close icon sat 14 px from the edge, against the title's 16 px, and now sits at 16 px. The same applies to section headers, the Notes rail, the send button, version actions and the rail's step buttons.
- **The palette and the switcher.** The field, the group labels, the options and the status line now start their text on one line, at 17 px. Before, they were at 17, 21, 21 and 17 px.
- **The Library.** The Continue card, the search field and the entries now start their text on one line, at 29 px in the home. Before, they were at 33, 29 and 28 px.
- **The outline rail.** Its labels, headings, map and reading controls now share one edge. *Contents* was at 16 px and *Reading* at 12 px; both are now at 12 px.
- **Straight marks.** The gold rule that marks a selected or current item used to curve around rounded corners. It is now a straight 2 px mark, inset from the corners. This covers the active passage's band, the Continue card, Library entries, the palette's selected row, the current heading in the rail and items that need attention.
- **Marks on their rule.** The current mode's mark sat just above the bar's rule, and the selected inspector tab's mark sat above its strip's rule, with the rule showing beneath each. Both now lie on the rule, measured to the device pixel. In a narrow window the mode's mark floated 6 px above the rule, and it now lies on it too.

## Finer details

- **The bar's title.** A Tibetan title above its English line reached 1.5 px from the window's top and left 5 px below. The lettering is now centred, with 2.5 px above and 3 px below, at the same sizes.
- **Search fields** clear with the interface's thin close icon instead of the platform's bold ×.
- **Selects that are too narrow for their choice** end it with an ellipsis instead of cutting a letter. In the rail, the reading layout also shows its full name as a tooltip.
- **The Tibetan source field** in New translation shows its hint in the interface's font, as other fields do. Before, it was a 24 px serif. The field also has the field background.
- **The formatting bubble** opens below the selection when there is no room above it under the bar. It used to cover the bar.
- **Focus rings are never cut.** Five places cut them: the inspector's tabs, the rail's headings, both publication columns, and the word boundaries' Done button. The first two draw the ring inside the control, and the others leave room for it.
- **Notes: References & advanced** has the disclosure chevron that every other disclosure has.
- **The Passage style icon (¶)** sat 0.7 px off-centre on its grid, and is now centred.
- **Zero counts on the find chips** kept a 60% opacity, which put them at 2.9:1. They now read at full contrast.
- **Ask AI:** the mode select spans the commands below it, a step above them.
- **The Words tab** keeps the rule under Translation memory.
- **The History tab** no longer draws a rule directly under *Accepted revisions*.

## After the owner's first look

The owner looked at the running build and asked for five more changes:

- **No line under the translation being edited.** The gold rule under the active passage's translation is gone. The active passage keeps its band and its gold mark in the gutter, and the caret shows where you are typing. ([row-underline.png](evidence/gui-polish-20260925/row-underline.png))
- **The passage number at the top of its row.** The number and its state glyph were centred on the first Tibetan line. That line is twice the text size tall, so the number sat below the letters. The number's capitals now start level with the top of the Tibetan letters (their headline, 0.68 em above the baseline in Noto Serif Tibetan), with the glyph centred beside it. Vowel signs rise above that line, as they do in the text. This holds at every text size, line height and heading level, because the offset is computed from the Tibetan size and line height. At 1920 px the number's top and the letters' top now measure the same (95.13 px); before, the number's box started 6.6 px below them. ([row-gutter.png](evidence/gui-polish-20260925/row-gutter.png))
- **The map in the Contents rail no longer looks like a scrollbar.** It was a full-height rounded bar filled with a light rule for every passage, with a framed box for the passages in view, which read as a scrollbar and its thumb. It is now a miniature of the text:
  - each passage is a short line in order, as long as the passage, with headings full width and a little stronger;
  - Ready passages are bright, and passages with more work left are quieter;
  - a gold tick marks each passage with findings;
  - a thin bracket at the left edge marks the passages in view;
  - a gold line marks the current passage.

  It is 16 px wide and has no background. Where passages are too many to part, each pixel row shows the passage there that most needs attention, as before. ([rail-map.png](evidence/gui-polish-20260925/rail-map.png))
- **Air above the bar's title.** The bar is now 52 px: one chrome height (48 px) and a 4 px step, with every control still centred. The Tibetan title's highest marks now sit 4.5 px below the window's top edge, up from 2.5 px, and the English line keeps 5 px above the bar's rule. Pane headers stay one chrome height under the bar, so their rules still run as one line.
- **The Contents rail can be collapsed and expanded.** Its header has a toggle, the sidebar icon, whose tooltip says *Hide contents* or *Show contents*:
  - Where the rail is a column, the toggle collapses it to the slim strip in the margin. The choice is kept for the library across reloads, and the text keeps its line breaks.
  - Pressed again, or when **Contents** is run from the palette, it comes back as a column.
  - Where the window is too narrow for a column, the toggle opens and closes the strip over the text, as before.
  - The palette has **Show or hide contents** under View.
  - The toggle's name stays *Contents*, and `aria-expanded` says whether the rail is shown.

## Layouts that came apart

- **The inspector in a narrow window.** Below 900 px the inspector is a sheet over the text, directly under the bar, as the design system and stage 3 describe. Since stage 3, a later rule had put it back into the page flow. The sheet started 85 px below the bar, a second bar's height lower, and squeezed the text into a column beside it. It now starts at the bar's edge.
- **The passage you went to in the Reader.** It was drawn with the editor's plain raised box. The box had square corners, the text touched its edges, and its hover footer was cut. It now has the editor's band and gold mark, reaching a step past the text on each side.

## Verification

- **Backend:** 455 tests passed.
- **Browser:** all 304 tests passed on the final bundle (`index-Df0QYnSS.js`, `index-BCtll57E.css`) in 14.3 minutes. In one earlier full run of the same code, the 20,000-passage Reader scale test timed out at its first navigation under load, as it had once earlier the same day before the follow-up changes. It passed three times on its own and in the final run.
- **Linting:** Ruff, TypeScript and Stylelint are clean, and the build passes.
- **Audit:** a script visited 44 screens in both themes, at 1440 and 1920 px and in a narrow window. On each screen it measured icon centring, row alignment, cut text, stray scrollbars, overlapping controls, focus rings cut by their containers, text contrast and text touching its box.
  - After the pass, it found no overlapping controls, no stray scrollbars, no text touching its box and no off-centre icon.
  - The only contrast finding is focus mode's intentional dimming of the passages around the held one.
  - The only cut text is a long backup path in a field and the rail's reading layout select, which ends in an ellipsis with a tooltip.
- **Seven tests changed.**
  - The daylight test expects the gold, and dark text on it.
  - The edition-copy test waits for the archived copy to leave the bar's edition menu before opening the menu again. Before, it could open the menu while the bar was still being rebuilt.
  - The versions test closes the inspector sheet at 740 px before using a passage's tools, because the sheet now covers them as designed.
  - The quiet-rows test checks that the passage number starts level with the top of the Tibetan letters, rather than centred on the line.
  - Three tests that fixed the bar at 48 px expect 52 px, and the rules test expects the inspector header one chrome height under the bar.
- **Data safety:** the reference database is byte-identical (`34b77e4e…df46`). No model request was made, no text was typed into a passage, and no Ready decision was made.
