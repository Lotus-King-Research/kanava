# Eight-column glossary tables — 20 September 2026

## Editing workflow

Glossary collections have an **Edit collection** button. New collections have **Create collection and edit**, which retains their current metadata before opening the table. The table occupies the editor area below application navigation. The translation editor remains mounted underneath, inert while the table is open, and is revealed again by the small upper-right close control.

Table cells autosave after a short idle interval. Closing or navigating flushes outstanding changes; an unsuccessful save keeps the table open. An open table and its uncertain checkpoint recover after reload. There is no separate Save action inside the table.

| Visible column | Canonical field |
| --- | --- |
| Tibetan | `headword` |
| English | `preferred` |
| Meaning and scope | `definition` |
| Allowed grammatical forms | `grammatical_forms` |
| Contextual exceptions | `context` |
| Related entries | `related_entries` |
| Rationale and sources | `rationale` |
| Status and open questions | `status` |

The table also has a row-number/selection gutter, not another glossary data field. The three new canonical strings are omitted from old serialized entries when empty, preserving historical artifact compatibility. Grammatical forms, relationships and open questions retain their exact supplied prose; they are not heuristically converted into mandatory alternatives or Ready decisions.

## Paste, navigation and recovery

Add one or multiple rows with the row-count control. Spreadsheet HTML, quoted TSV and eight-column CSV are supported. Header rows matching the supplied column names are recognized. When a paste exceeds a contiguous group of empty rows, additional rows are inserted before later populated work rather than overwriting it. A one-column multiline paste into a blank row also expands into rows. Merged spreadsheet cells and oversized column blocks are rejected without partial changes.

Tab moves across cells; Enter moves down, adding a row when necessary. Shift+Enter inserts a line break. Keyboard navigation reveals off-screen columns on narrow windows. Row selection, removal, quoted TSV copying, CSV import/export and undo/redo are available. A bulk paste is one undoable action. Only the visible row window and focused row are mounted; the 600-row regression covers late-row persistence without a 600-row DOM.

The table journals exact operations in a separate browser store. Lost acknowledgements replay the same identity; later typing remains separate. Definite validation rejection permits correction instead of replaying invalid input forever. Independent concurrent cells merge, while a competing edit to the same cell requires explicit comparison. Complete batches either commit or roll back atomically.

## Authority and compatibility

Incomplete rows are stored durably in the library but are excluded from the effective glossary until Tibetan and English are nonblank. Complete edits immediately create an immutable policy revision when its content changes. No extra application click is needed. The ordinary policy-impact workflow remains in effect; none of these actions constitute human translation review or Ready approval.

Stable row identities, language routing, audit history, revision provenance and existing exact matching/reference metadata remain internal. Older collections may contain aliases, explicit allowed/discouraged renderings, references and phonetic overrides that must not be erased. Those remain reachable in the collapsed **Advanced entry metadata and recovery** section (since 4 December, **All term fields** in the Glossary's Collection settings; see [STRUCTURE-20261204.md](STRUCTURE-20261204.md)). The primary table exposes only the supplied eight columns. Removing a row and undoing it also preserves its legacy metadata.

The table uses additive typed GET/PATCH endpoints. There is no destructive database migration and no rewriting of old policy snapshots. Partial rows and removal history live in versioned library settings and are covered by the portable backup/restore regression.

## Verification boundaries

Visual checks use an independent copy of the real library at 1800, 1440 and 1024 pixels. The table scrolls horizontally at narrow widths rather than compressing the eight columns into unreadable cells. Large cell contents scroll inside their cell; their complete text remains in the collection and CSV export. Reference screenshots and the supplied CSV remain private and are not copied into the repository evidence directory.

The new grid has a 600-row rendering/persistence regression. The separate 100,001-term test exercises the retained metadata editor and does not certify 100,001-row interactive typing in the new grid. No live linguistic/model conformance claim is made by these UI tests.

## Reproduction

```sh
uv run pytest
uv run ruff check kanava tests scripts
npm run build
npm run test:e2e
npx playwright test tests/browser/glossary-table.spec.ts --repeat-each=2
npx playwright test --config=playwright.policy-scale.config.ts
```

## Final results

The tested code checkpoint is `b2945c0c9cdb80b3e1d42a6c041e1d7abe8ab2a0`. The final runs passed **387 backend tests**, **173 browser tests**, and **28 repeated table cases**. The separate **100,001-term metadata-editor regression** also passed. The production build, TypeScript, Ruff and whitespace checks passed. Two existing dependency deprecation warnings remain.

A pre-import database snapshot was created in the local checkout’s `.kanava` directory. The supplied 222-row CSV was first verified on an independent library copy and then imported into the existing collection as revision 2. Every cell and the complete row order match the supplied data; a replay added no duplicates. The source, translation heads, revisions, drafts and Ready records were compared before and after and remain unchanged.

The import’s **160 newly queued policy-review jobs** were left paused. No live model request was initiated by this import. The live main-build smoke check rendered the first and final rows, verified the complete cell-matrix hash, closed the table back to the editor, and recorded no JavaScript errors.

See [verification manifest](evidence/glossary-table-20260920.json) and [retained evidence](evidence/glossary-table-20260920/). The supplied CSV and real-text screenshots remain in the private library/worktree, not in this evidence directory.
