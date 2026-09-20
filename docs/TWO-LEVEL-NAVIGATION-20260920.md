# Two-level navigation — 20 September 2026

This change replaces the persistent library sidebar and multi-row editor header with separate application and text-control rows. The existing pair-flow presentation and immutable translation data model remain in place.

## Interface

The app row has Library, Workspace, Manage, Glossary, Guidelines, Appearance and Processing links, a new-translation plus icon, Publish, and the application menu at the far right. The project title is absent from this row; it remains in the browser tab and the accessible main-region name. No logo, slogan or sidebar is rendered.

Library opens a searchable dialog while a text is open and is the home screen otherwise. It searches titles, authors, descriptions, current source versions and working translations, including saved translation drafts. Search is case-insensitive and literal, not a regular expression. Archived projects remain available through Manage library. Results load in pages of 40 with More texts; there is no total-results cap.

The application menu contains Manage library, Backups, Dictionaries, Appearance and Keyboard shortcuts. It supports outside-click dismissal, Escape, arrow/Home/End navigation, focus return and reversible motion.

The second row puts passage search first, followed by search scope, passage-state filtering and translation edition. Its right-hand controls are icons for adding an edition, source editions, undo, redo, bold, italic, link, Reader/Editor, Research, Notes, previous/next unresolved, project search and passage navigation. The last icon retains contents, exact passage jumps, refresh and Reader layouts without a third permanent row.

Passage styling belongs to each pair, immediately after its three tool icons. Its request binds to that pair's source version, passage and formatting revision rather than whichever pair happens to be active. Toolbar formatting retains the exact target selection and does not apply to a Tibetan selection. Reader/Editor, Research and Notes expose toggle states; unavailable editing actions are disabled.

## Motion and responsive layout

Existing pair expansions retain their measured, reversible 240 ms motion. Menus use 170 ms eased transitions, and Library uses 180 ms fades with a small translation. Reduced-motion preferences remove movement. Focus returns deliberately rather than being transferred by animation completion.

At narrow widths, the editor row can scroll horizontally without expanding the page. Subtle edge fades indicate additional controls. Keyboard access reaches the complete row. Overlay inspectors follow the measured app-bar height, including enlarged interface typography.

## Defects closed during integration

New Library queries immediately invalidate old paging controls, so an old More texts action cannot skip the beginning of a new result set. Navigation is disabled until its exact viewport is mounted and while a Reader/Editor transition flushes text. Rehydrating a previously measured virtual row now reapplies the requested glyph anchor even when its height did not change; the long-source re-jump regression exposed this issue.

Background processing now updates run summaries in place rather than rebuilding the inspector and losing older loaded pages or expanded stage records. An explicit Refresh processing action loads newly available runs. Source editing follows the visible passage rather than a previously active off-screen pair.

Tests formerly addressed the removed sidebar, global style selector or permanent passage toolbar. They now use Library, per-pair style controls and the navigator. Initial loading and asynchronous saves are awaited before warm timing and persistence assertions. Exact text, ownership, composition, Ready, recovery and timing requirements remain asserted.

## Verification

The tested code checkpoint is `299cb50f81d036ab9245a7eaac846f953f2700e7`. All **379 backend tests** and **159 browser tests** passed. The 12 new navigation browser cases also passed twice (**24 cases**); focused history and 20,000-passage checks passed separately. Ruff, TypeScript, the production build and whitespace checks passed.

Warm reader navigation measured **559.3 ms** and editor navigation **388.4 ms** in the synthetic 20,000-passage fixture. Library search was measured separately over 100 projects and 20,000 passages; first index construction is reported separately from subsequent queries. All sampled warm Library queries remained below 300 ms.

Visual checks used widths 1800, 1440, 1024 and 740 pixels. At 1024 pixels and above, the controls fit on their row without horizontal scrolling. At 740 pixels, the editor row remains one horizontally scrollable row with keyboard access; the page itself does not overflow. The app and editor headers measure approximately 56 and 54 pixels respectively at the checked defaults.

See [machine-readable evidence](evidence/two-level-navigation-20260920.json) and [screenshots and logs](evidence/two-level-navigation-20260920/).

## Data protection

The original reference database remains byte-identical to the pre-change fingerprint: `34b77e4e8213f32bcc19adb866705c0ea58d4c42b5be7699b9b03e44c590df46`. Browser and scale fixtures use isolated libraries; visual checks use a separate reference copy. No new live model request or real Ready decision was made. Previously retained source, translation, policy and review history is not migrated by this navigation change.

## Reproduce

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/navigation.spec.ts tests/browser/navigation-polish.spec.ts --repeat-each=2
```

