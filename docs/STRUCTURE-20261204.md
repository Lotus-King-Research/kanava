# One structure — 4 December 2026

The structural audit of 3 December (findings F1–F5, D1–D4, L1–L6, M1–M6, N1–N3; decisions Q1–Q7) found that Kanava's parts did not share one structure. The owner asked for Q1–Q7 in one pass, with every setting in one place, one complete menu, every way of starting a project together, references reachable from a proper place, source editing out of hiding, and the same name for the same thing everywhere. This records the structure that resulted.

## Levels

| Level | What it is | Rules |
| --- | --- | --- |
| Bar | Title (opens the Library), edition, Translate · Read · Publish, processing, save state, Search, menu | Always live. A mode clicked over a place closes the place and shows the text in that mode (Q1). The edition select re-draws places that show an edition (Glossary, Guidelines, Notes, Project search). |
| Mode | Translate, Read, Publish | One frame per window width for Translate and Read (Q3). Publish keeps its own setup column. |
| Place | Library, Glossary, Guidelines, References, Notes, Processing, Project search, Edit source, Settings, Golden Edition | One at a time, one child deep (Q7). Same header everywhere; a child's header names its parent (Settings › Glossary). Close, Esc and Back go up one level. The URL holds the place, its section, the child, the project it shows when it is not the open one, and the passage. |
| Dialog | Create, confirm, compare, recover | New project, Add edition and Add language, reference and witness forms, note details, histories. |
| Transient | Menus, popovers, the selection bubble, tooltips, toasts | Light dismiss, Esc closes, focus returns. |

## The menu

The menu is the index of everything, and its shape never changes: what needs an open project is there, disabled, until one is open.

- Library · New project…
- **Project:** Glossary · Guidelines · References · Notes · Processing · Project search · Edit source · Project settings
- Settings · Keyboard shortcuts
- **Reading** (in Read): the reading layouts · Show review state
- Focus mode
- **Theme:** Dark · Daylight · Match the system
- Sign out (hosted)

The modes stay in the bar, the first level.

## Settings

One place, one section at a time, grouped by whom a setting applies to:

- **Project** (with a project picker): General (title, author, description, archive) · Access (hosted) · Processing · Sources · Editions
- **Library:** Models · AI review · Dictionaries · Backups
- **Personal:** Appearance · Workspace · Keyboard shortcuts

Project settings is one step from anywhere: the menu's Project settings, a settings button on every project in the Library list and table, and a settings button in Golden Edition's header. From the Library, a Golden Edition or Edit source, Settings opens as that place's child, so Close returns there. Edit glossary and Edit guidelines open as children of Settings, so Close returns to the section you came from.

## New project

One dialog with three ways in: **Tibetan text** (paste or a Lotsawa House link), **Golden Edition** (continues to the Golden Edition place, which lists preparations to resume), and **Completed work** (a Kanava completed-work file). The Library's header carries New project in both layouts; the palette has New project, New project from a Golden Edition and New project from completed work.

## References and notes

**References** is a project place with the bibliography and the witnesses, formerly two dialogs inside a passage's "References & advanced". Notes of every kind live in one store and now in one list: the conversation in a passage's Review tab and the Notes place. A new note says what kind it is (Editorial comment, Research reference, Pedurma apparatus); the last two continue in the note's details, which hold citations and apparatus readings. Every note offers Edit note, Edit note details, Note history, Reattach to the selected text, and Apply … reading for each variant. Notes filters by kind (`GET /api/projects/{id}/threads?type=research`).

## The Glossary, one editor

The Glossary carried two editors. Under Advanced › "Collection settings & earlier drafts" sat the older collection editor, with a second collection menu and a toolbar that repeated Import collection, Revision history, Duplicate collection, Export collection (JSON) and Recover unsaved changes for whatever that menu chose, beside the Glossary's own (CSV export, the collection in use). Now the Glossary is one editor, for one collection: the one its menu shows. Every control appears once.

- **Collection:** the menu, New collection, a line saying what the collection is to the project, and Edit collection (the eight-column table). The line reads In use for this project, Collection for this translation edition, From another project or Padma reference; a collection shown without being chosen, as an import leaves it, reads Not in use for this project and offers Use for this project. A retired collection this project edits stays in the menu for its table, terms and settings (Collection active reactivates it) and is never put in use; Find a word searches active collections.
- **Add a word** and **Find a word**, as before.
- **Advanced**, built once, so it stays open while the collection changes: Collection management (Duplicate collection, Import collection, Export collection, Used by), History and recovery (Revision history, Recover unsaved changes), **Collection settings** and **Shared collections for this project**.
- **Collection settings** hold the collection's name, Applies to (fixed once it is saved), Collection active, Affected passages and the policy conflicts, with the draft's undo, Apply changes, Discard changes, Compare with saved version, Retry draft save and Keep as a separate draft. Inside, **All term fields** edits every field of each term: aliases, allowed and discouraged renderings, references, mandatory rendering, retiring. Its filter is Filter terms; Find a word is the Glossary's search.

Export collection offers the table as CSV (unfinished rows included) or the whole saved collection as JSON (entries with every field, and the guidelines), which Import collection reads back. Recover unsaved changes lists unapplied drafts from other windows and sessions, and holds Recovery history, every saved state of earlier drafts, applied and discarded ones too. Opening a table, from Edit collection or a word's row, never applies a draft: the table edits the saved collection, so while Collection settings hold unapplied changes to it, they are applied or discarded there first. An import shows the collection it made or added to without choosing it for the project, so it never changes which glossary translation uses.

Guidelines keeps its own collection menu, where New collection starts a draft collection that Apply changes creates, and the same names: Import collection, Recover unsaved changes (with Recovery history), Duplicate collection, Export collection with the same two forms, Revision history, Used by, Shared collections for this project. Its Duplicate collection is still a draft copy whose Applies to can change before it is saved; the Glossary's makes and uses a project copy at once.

Collection settings and Guidelines share the collection and draft a window last worked on, so a draft and its undo continue from one to the other, and undo moves to the place and collection it changes. Opening the Glossary leaves that choice alone; its settings take it over only when they edit. The Glossary edits a collection once it exists: a draft started in Guidelines is created there, and a recovered draft of a collection not yet created continues in Guidelines.

## Edit source

Edit source is a first-level place, like Golden Edition: the source editor under the standard header, named for the project and the source edition. It opens from the menu, the palette and Settings › Sources (where it takes Settings' place), and a draft left open reopens there with the project. Settings opened while editing comes over it as its child, so typography can change mid-edit and Close returns to the source with its caret and selection. The source is set in Translate's typography whichever mode is under it. Close keeps the draft; Finish source edit and Abandon source draft end it, and the text under it changes to the new source before it closes.

## Back and Forward

Opening a place adds a history entry, and Close, Esc or Back takes it away, one level at a time. Going somewhere from a place (a Project search result, a note in Notes, a project in the Library) adds an entry for where you went, so Back returns to the place you left. Choosing the project already open in the Library closes the Library, as Close does. The URL always says what is on screen, so a reload or a copied link opens the same place.

## Panes

The frame is decided once per window width from the pair block, the wider of the two text modes, so a mode switch changes only the text (Q3). The inspector docks by default wherever the text keeps two thirds of its measure and its pairs stay side by side (Q2); floating stays a choice (the pin) and is the rule below that. Lines still never re-break when the inspector opens or closes. Floating, the inspector no longer covers the passage's tools or the word-boundary editor's buttons: they move out from under it (`--pane-cover`).

At default appearance: below 900 px the inspector is a sheet; 900–≈1370 px it floats; from ≈1370 px it docks with the rail as a strip; from ≈1530 px the rail is a column; from ≈1900 px the text has its full measure beside both.

## One name for one thing

| Thing | Name everywhere |
| --- | --- |
| A note and its responses | note, reply (not annotation, thread, post or comment) |
| A note's states | Open, Resolved, Closed (Resolve note, Close without resolving) |
| The note kinds | Editorial comment, Research reference, Pedurma apparatus (Publish: the plurals) |
| The passage's tools | Review, History, Alignment, Word boundaries, Mark Ready, Passage style |
| The rail | Contents |
| Whole-project search | Project search (its field still says what it does) |
| Human readiness | Ready (the table's column too); agents report Ready for review |
| Starting a project | New project; Create project |
| Collections (Glossary and Guidelines) | New collection, Duplicate collection, Import collection, Export collection (CSV or JSON), Revision history, Recover unsaved changes (with Recovery history), Used by, Shared collections for this project |
| The Glossary's table | Edit collection (its button, text and tooltip alike) |
| Narrowing the term list | Filter terms; the Glossary's search is Find a word |
| The theme | Dark, Daylight, Match the system (menu, palette as Theme: …, Appearance) |
| Closing a place | Close <Place> (Close Library, Close Golden Edition); the inspector's is Close inspector |

API identifiers keep their names (`threads`, `annotations`); only what people read changed.

## Verification

Browser suite updated for the new structure, plus checks for the new behaviour: child places and Back (project-settings, projects), Back to the place a jump left (command-layer, navigation), the complete menu (navigation), New project's three ways (completed-import, design-system), unified notes with kinds, the kind filter and search's marked words in Notes (completion), Edit source with Settings over it (source), docking and uncovered tools (passage-inspector), Read's options in the menu (reader, navigation). Backend: `test_note_threads.py::test_notes_list_filters_by_kind_from_one_store`.

The Glossary as one editor: glossary-pane checks that each control appears once, that Collection settings follow the menu with no menu of their own, both export forms, Recovery history inside Recover unsaved changes, and an import shown without being chosen, then Use for this project. The specs that reached the old editor through Advanced › compatibility (policies, policy-imports, policy-editing, policy-drafts, policy-prose, completion) now use Collection settings and All term fields (`collectionSettings`, `glossaryTerms` in `tests/browser/navigation_helpers.ts`); those that started a collection's terms in Guidelines first create the collection there.
