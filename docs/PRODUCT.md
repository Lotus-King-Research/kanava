# Product structure and UX

Kanava is a Tibetan translation workbench. A **project** holds one source text, its derived source editions, and independently editable translation editions in one or more languages. People work in the app described here; agents use the same backend operations ([AGENT-ACCESS.md](AGENT-ACCESS.md)). What the AI does is in [TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md).

Keys are written as on a Mac; elsewhere ⌘ is Ctrl and ⌥ is Alt.

## Levels

| Level | What it is | Rules |
| --- | --- | --- |
| Bar | Title (opens the Library), edition, **Translate · Read · Publish**, processing, save state, Search, menu | Always live. A mode clicked over a place closes the place and shows the text in that mode. The edition menu redraws the places that show an edition (Glossary, Guidelines, Notes, Project search). |
| Mode | Translate, Read, Publish | One frame per window width for Translate and Read, so a mode switch changes only the text. Publish keeps its own setup column. |
| Place | Library, Glossary, Guidelines, References, Notes, Processing, Project search, Edit source, Settings, Golden Edition | One at a time, one child deep. The same header everywhere, lined up with the place's content: its title starts where the content starts and its last action ends where the content ends; a child's header names its parent (Settings › Glossary). Close, Esc and Back go up one level. |
| Dialog | Create, confirm, compare, recover | New project, Add edition and Add language, reference and witness forms, note details, histories. Actions are in the footer, the main one last. |
| Transient | Menus, popovers, the selection bubble, tooltips, toasts | Light dismiss; Esc closes; focus returns. |

The URL always says what is on screen: the place, its section, the child, the project it shows when that is not the open one, and the passage. A reload or a copied link opens the same view.

## The bar

One bar, 52 px at the default appearance (one chrome height plus a 4 px step):

- **Left:** the text's Tibetan title over its English title (an English edition's translation of the first heading), which opens the Library; the edition menu; progress as "n / N Ready", counting passages a person marked Ready on their current accepted version. In Read mode a text that is not all Ready is marked **Draft**, and the **Reading** control beside the edition menu chooses the reading layout and Show review state.
- **Centre:** **Translate · Read · Publish**, the current one marked. Modes appear only when a text is open.
- **Right:** the processing chip, the save state, Search (⌘K) and the menu.

The **processing chip** says what the AI is doing for this text: a run's progress (for example "Translating 57 / 146"), waiting work, *Blocked* with its reason and **Retry** beside it, failed passages, *Paused*, *Processing off*, or *Idle*. Its popover shows the current run, what needs you with the service's own message, and the way to Processing. It reads `GET /api/projects/{id}/status`; Retry is `POST /api/projects/{id}/processing/resume`.

The **save state** is one for the whole window: **Saved**, **Saving…**, **Not saved**, **Changed elsewhere** or **Offline**, the most important winning. Selecting it saves now (⌘S), retries, or opens the passage that changed elsewhere.

As the window narrows, the bar gives up width in steps: the Search field's words and the progress meter, then title width, then the English title and the progress. Below 900 px the modes take a second row and the processing chip keeps only its dot.

## The menu

The menu is the index of everything, and its shape never changes: what needs an open project is there, disabled, until one is open.

- Library · New project…
- **Project:** Glossary · Guidelines · References · Notes · Processing · Project search · Edit source · Project settings
- Settings · Keyboard shortcuts
- Focus mode
- **Theme:** Dark · Daylight · Match the system
- Sign out (hosted)

## Settings

One place, one section at a time, grouped by whom a setting applies to:

- **Project** (with a project picker): General (title, author, description, archive) · Access (hosted) · Processing (mode, translation approach, Auto-fix rounds, the pipeline switches, the project's Reference dictionaries for agents) · Sources · Editions
- **Library:** Dictionaries (the Padma dictionaries, downloaded in the background and looked up offline, with retained versions; the Reference dictionary allowlist for agents; concordance corpora) · Backups
- **AI models**, for your account whichever library is open: Models (three slots, the role each one serves, usage) · Connections (Claude, Codex and Gemini: who is signed in, Connect, Reconnect, Disconnect)
- **Personal:** Appearance · Workspace · Agent access (hosted) · Keyboard shortcuts

Project settings is one step from anywhere: the menu (which also serves the project a Golden Edition shows) and a settings button on every project in the Library. Opened from the Library, a Golden Edition or Edit source, Settings is that place's child, so Close returns there. Edit glossary and Edit guidelines open as children of Settings. Everything saves as you type; buttons remain only for creating things and for decisions.

## Translate: the paired editor

The text is continuous: each passage is a row with its Tibetan beside its translation (stacked when the text area is narrower than 60 rem). The pair block has a fixed measure, so opening, closing or switching the inspector never re-breaks a line.

- **Gutter.** The passage number, level with the top of its Tibetan, and a state glyph told apart by shape: ○ Awaiting translation, ◐ Draft, ● Translated (reviewed by the AI or not: the Review tab says how often) and ✓ Ready. Below them, ◆ with a count of open findings (what the latest review, the translator's own doubts and Kanava's checks raise about the accepted wording, until someone answers them), named where you point at it (2 findings to review), a note mark with a count, and a tag for any style other than Paragraph (Rub, H1–H5, Cit, Col). The Reader uses the same names.
- **Tools** float above the passage's first line only while it is hovered, focused or active: Word boundaries, Words, Options (the note icon: it opens the inspector on Options and closes it from there or from Review, and a dot on it says the passage has notes), History, the Ready ring (it shows whether the passage is Ready and opens Options; it never marks Ready on its own) and Passage style (¶, nine styles, stored against the source version). ⌘⌥P moves to them. **Rubric** is the style for an instruction among the recited lines of a liturgy ("then recite this three times"; Tibetan *yig chung*, the small letters): small letters in both scripts and its own face for the translation, in the editor, the Reader and every publication format that carries type. The palette finds it as Instruction too.
- **Active passage.** A band with a gold mark in the gutter. The translation is each passage's only tab stop.
- **Word boundaries** are edited on the Tibetan line itself: Space splits a word at the caret, Backspace or Delete joins words at a boundary or across a selection, ⌘Z undoes, and **Done**, Esc or moving to another passage saves. Input that would change the source is refused. The correction is a new word snapshot; the accepted wording then waits on it as a draft, to be accepted again. Another edition of the same passage can compare its word grouping with the preferred one and adopt it explicitly, in Words.
- **Selection.** Over a selection, the Selection toolbar offers a note on those words (N does the same), in either script; in a translation it offers formatting too (⌘B, ⌘I, ⌘K for a link).
- **Find** (⌘F, or / at passage level) opens a bar under the bar: the words; where to look (All, Tibetan, Translation, Notes); and filters with counts (Awaiting translation, Drafts, Findings, Instructions changed, Not Ready, Ready). The words are marked where they occur, in both scripts, without changing the text; English matches in any case and Tibetan exactly, tsheg included; the field says "1 of 5 matches", and Enter and ⇧Enter step from one to the next. An empty result says why and offers the way back, or **Search the whole project**.
- **Contents** is the rail at the left: the headings, a miniature map of every passage coloured by state with gold ticks for findings, the position, the counts of findings and Ready passages, and Previous and Next unresolved. When passages were reviewed under earlier instructions (the glossary, the reference dictionaries or Kanava's built-in instructions), one line says how many, once for the edition, with **Review again**, which starts the same check a glossary save does and follows Auto-review (`POST /api/editions/{id}/review-again`). A rewording of the guidelines puts no review or Ready mark out of date, so it shows no line; **Review again** in the command palette reviews the edition under the new text when asked. It is a column where the window has room, otherwise a strip that opens over the text; its toggle collapses it, and the choice is kept.
- **Undo and redo** (⌘Z, ⌘⇧Z) follow edits across passages.

## The passage inspector

The right-hand pane shows only the selected passage.

- **Header:** "Passage 13", its translation on one line, ‹ › for the previous and next passage, a pin, and Close.
- **Tabs:** **Options · Review · Words · History**, with counts, each named where you point at it. Options counts the other wordings offered (2 other wordings); Review counts what is open on the passage, its points, suggestions and notes (1 point open), the same number whichever tab is open (neither counts once the passage is Ready); History counts the accepted revisions.
  - **Options**, the first tab, holds only the passage's wordings and Mark Ready. Each wording is a card, made as the Golden Edition's readings are: the accepted wording (*As it stands*) first, then the complete wordings the translator offers for its own doubts and those the reviewer's suggestions make, each named by who offers it, with the words it changes marked; a reviewer's suggestion that repeats a wording already offered is not added ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#options)). Resting on a card, or reaching it with ↑ ↓, shows its wording in the passage at once, until the pointer or focus leaves, and after a moment unfolds why it is offered. Choosing one (a click, Space or ↵, or its number) makes it the passage's draft, an edit that ⌘Z steps back from, and *As it stands* takes the accepted wording back; a wording you typed shows as *Your draft*. Mark Ready then accepts it, as it does any edit. `POST /api/editions/{id}/segments/{n}/options`, CLI `take-option`.
  - **Review** is the passage's conversation, and shows what is open. One status line says where the passage stands, with chips that say what they hold and whose turn it is (1 point for you, 1 note with the translator, 2 open notes) and filter the list. A new note starts at the top and goes to no one until you choose the translator in its To: chip, which resets after sending; with words selected it carries them from the start. Each **point** (what the latest review, the translator's own doubts and Kanava's checks raise about the accepted wording, merged into one when they name the same words) is answered once: **Keep the wording** (with an optional reason; `POST /api/editions/{id}/segments/{n}/points/{point}`), **Ask the translator**, or **Reply** (a note about the point). Every answer is a record bound to the revision and the evidence, attributed to whoever gave it; a new revision or review makes new points. A suggested replacement shows as the change it would make, with **Use this wording** (⌘⌥Y; ⌘⌥N keeps the current one). Kanava's own checks say what is wrong and what to do, with the check's name in a detail line. A passage says its review was made before the glossary changed only when its own terms changed. Notes and their replies follow; the rarer actions of a thread sit behind ⋯. What arrived since you last looked is marked once.
  - **Words** leads with what applies to the passage, and a section with nothing to show is not shown: **Selection** (the selected words, with Add to glossary; without a selection, one line saying what selecting does), **Glossary terms** (those that apply to the passage, the ones the selection meets first and marked), **Translation memory** (for a selection: each other passage once; the same passage in another edition of the text last, labelled Other edition; a long match cut to the matched words and a little either side), **Newer word grouping** (when the passage's preferred grouping differs from this edition's: compare the two and adopt it), then **Dictionaries** (the selection's Tibetan looked up in the selected Padma dictionaries; Tibetan or Wylie queries too; when the chosen dictionaries are not installed, **Install selected dictionaries** with its download size, followed on the status line), **Research** (commands such as Lookup word, Find examples and Explain grammar, translation memory, source corpus and [Tibetan concordance](CONCORDANCE.md), for the selected words; the concordance keeps the project's Earlier searches, an agent's too, and Show results puts an answer back) and **Phonetics**. Research and Phonetics open the same way, as sections that build themselves the first time they open.
  - **History** is one timeline: every saved version, autosaves included, with AI or human attribution, and among them the review rounds, carried wording, imported English with where it came from, settled suggestions and Ready (the points answered on the current wording stay in Review, settled); an accepted revision restores as a new draft. A review made under earlier instructions says so there.
- **Foot:** where the passage stands (*Waiting for you*, *Waiting for the translator*, *The translator is writing a reply*, *Reviewed*, *Reviewed · nothing open*, *Not reviewed yet*, *Waiting for the reviewer*, *The translator is revising*, *The reviewer is checking the revision*, *Ready*) and what Mark Ready will do. **Mark Ready** (⌘⌥↵, or R at passage level) is the person's decision: enabled once the passage has wording, it accepts a waiting draft as it stands, keeps the wording on the points still open and records each as kept, as the foot said before it was pressed, and its notice offers **Undo**; nothing asks first. **Accept draft** accepts a waiting draft and leaves Ready for later. Then **Ask the translator to revise** (**Allow another round** after the Auto-fix limit), **Ask for a review** when the accepted wording has no review under the current instructions (a person's own change starts none, and neither does new guideline text), and Pause, Resume or Try again for a correction under way.

Where it sits depends on the window, at the default appearance: below 900 px it is a sheet under the bar; otherwise it docks beside the text wherever the text keeps two thirds of its measure and its pairs stay side by side. Where it does not, the text makes room once, without animation, as long as at least 24 rem of text remains: it re-breaks to a narrower measure, the passage being worked on keeps its place on screen, and closing the inspector gives the width back. Only where even that does not fit does it float over the text. Pinning keeps it docked. Its width is the `inspector-width` appearance setting (350 px, 280–640), changed by dragging its edge or with ← and → on the edge. Floating, it never covers the passage's tools. After a reload, the window reopens it at the tab it had.

## Read

The Reader shows the selected edition alone, continuously, in one of five layouts: Translation + Tibetan (default), Translation, Translation + phonetics, Translation + phonetics + Tibetan, or Tibetan. A passage's number, state and Edit passage appear while it is hovered or focused; **Show review state** puts every passage's state back in the flow. Verse is grouped into stanzas. The reading position is saved, separately from the editor's. In the bar the edition is never cut short: the title gives way first.

## Publish

Publish chooses the source edition, the translation edition, one of the five layouts, which notes to include (Research references, Editorial comments, Pedurma apparatus), draft or final, and the publication's typography, with an unsaved live preview. Output is HTML, editable Word, PDF, text or Markdown. Saved publications keep immutable text, style and font snapshots. Final output accepts only passages that are accepted and Ready; Draft can include working text. The whole text's problems for a final publication are counted once for the setup, with the passages they are in, each passage once (23 problems in 22 passages), grouped by kind, each linking to its passage in Translate (`POST /api/projects/{id}/publication-problems`, which saves nothing); the draft banner names that count and the passages the preview holds. The preview runs on to the end of the text: it shows the first passages at once and adds the next as the reader nears them. Publish chooses its editions in its own setup, so the bar shows no edition picker there.

**Print-friendly PDF** is on by default and gives exported PDFs white pages and black text. The preview keeps the chosen page and text colours. A publication (preview, PDF and Word) sets its text as the Reader does: the same controls give the same space within a passage, between passages, between the lines of a stanza and round headings, on the same 4 px steps, and a passage meets the one before it as it does in the Reader, also at the top of a preview page. The editor's spaces after each kind of text (Space after Tibetan, translation, phonetics) stay on screen. A PDF's line length is the paper's width less its margins.

Open a saved Final Tibetan–English publication and choose **Publish to Padma Reader** to create a pull request with the paired Tibetan and English files and their catalogue entry. The files become public on GitHub when the branch is created, and the text appears in Padma Reader after merge and deployment. [Reader publication workflow](AGENT-ACCESS.md#publish-a-saved-edition-to-padma-reader)

## Library and New project

The **Library** is the home place, one view at home and over an open text: a ledger of every project.

- A slim strip above the tools holds **Continue**, which opens the text you opened last at the edition, view and passage you left, and **Waiting for you**: how many translations in how many projects are not Ready and have findings (what a passage's foot calls *Waiting for you*; a translation is one passage in one edition, so a passage waiting in two editions counts twice). Its list shows each text and edition, the most recently active first, up to eight; choosing one opens the first such passage at its Review. Agents read the same list at `GET /api/library/waiting`.
- **Show** chooses **Active**, **Waiting for you**, **Archived** or **All** projects, each with its count; archived projects carry an **Archived** label. **Order** is **Last activity** (the default), **Title** or **Open notes**; the Project, Open notes and Last activity headings set it too. Search finds titles, authors and source or translation text. Forty projects load at a time (**More projects**), and **Refresh** reads them again.
- Each row sums the project's current editions, so it counts translations, one for each passage in each edition: translated, accepted, Ready (with one bar for all three), translations waiting for you (choosing the number opens the first), open notes, what processing is doing with the first thing that needs attention, and last activity. Each column heading says what it counts when you point at it, so the table needs no footnote. **+** shows each edition in the same columns, counting its passages; the chevron opens the project's details: its editions and its project settings. Token use is in Processing. With **Prepare for sign-off** enabled, **Project sign-off** opens edition progress, links to remaining work, and the recorded agent decisions. **Mark project Ready** appears there once the current editions are cleared. In narrower windows Translated, Accepted and Last activity fold into the Ready cell and the processing line, and on a phone each project takes two lines, its title across the row and Ready, Waiting and its actions under it, and the show choice and Waiting for you wrap, so the Library never scrolls sideways; Project, Ready and Waiting always stay.
- The backend pages, orders, filters and counts: agents read the same list at `GET /api/library?order=activity|title|notes&show=active|waiting|archived|all` (with `counts` and `open_notes`), and the numbers at `GET /api/library/desk?ids=…&overview=true` (at most 40 projects; `waiting` per edition and in total). Last activity is one rule for both: the latest of the project record, its entities, its jobs and its editions' changes.

**New project** is one dialog with three ways in: **Tibetan text** (paste or a Lotsawa House link), **Golden Edition** (continues to the Golden Edition place, which lists preparations to resume) and **Completed work** (a completed-work package; [COMPLETED-WORK.md](COMPLETED-WORK.md)). The palette offers each.

## Glossary and Guidelines

The **Glossary** is one editor for one collection, the one its menu shows:

- **Collection:** the menu, New collection, a line saying what the collection is to this project (In use for this project, Collection for this translation edition, From another project, Padma reference, or Not in use for this project with **Use for this project**), and **Edit collection**, the eight-column table with automatic saving, spreadsheet paste and row undo.
- **Add a word** and **Find a word**.
- **Advanced:** Collection management (Duplicate, Import, Export, Used by), History and recovery (Revision history, Recover unsaved changes with Recovery history), **Collection settings** (name, Applies to, Collection active, Affected passages, policy conflicts, and **All term fields**: aliases, allowed and discouraged renderings, references, mandatory rendering, retiring) and **Shared collections for this project**.

Export collection gives the table as CSV (unfinished rows included) or the whole saved collection as JSON, which Import collection reads back; imports accept CSV, TSV and JSON with field mapping and duplicate and conflict reports. An import never changes which glossary translation uses. Opening the table never applies a draft.

**Guidelines** is set in the Glossary's frame: its collection first (the menu, which opens on the collection this project has in use, else the edition's own, and lists the collections that apply, and New collection; a shared collection, which every project uses, opens only when chosen, so writing here never changes every project's instructions unasked), then Undo change and Redo change, the four guideline fields (one formatting toolbar, on the field being written in) and the main actions at their end, each only where it applies (Discard changes apart, with a draft; Retry draft save, when a save failed or a reload left it unconfirmed; Keep as a separate draft, when the draft changed elsewhere; Compare with saved version, for a draft of a saved collection; Apply changes last, enabled once there is something to apply), then **Advanced** with the Glossary's groups in the Glossary's order: Collection management, History and recovery, Collection settings and Shared collections for this project. Advanced opens by itself for a collection not applied yet, whose name and scope are set before its first revision fixes the scope. Where its draft stands is the place's save line. It keeps its own collection menu with the same names (Import collection, Recover unsaved changes, Duplicate collection, Export collection, Revision history, Used by, Shared collections for this project); New collection starts a draft, shown in the menu as New collection · not saved yet, that Apply changes creates. Glossary and Guidelines share the draft a window last worked on, so a draft and its undo continue from one to the other.

Glossary and guideline edits autosave as drafts in the library and in the browser. **Apply changes** makes a revision and queues the reviews it affects. Conflicting edits from two windows show the original, local and saved values. Independent edits combine and conflicts need a choice. [What happens when instructions change](TRANSLATION-WORKFLOW.md#instruction-changes)

## Notes, References and other places

- **Notes** of every kind live in one store and one list: the conversation in a passage's Review tab, and the Notes place with search, filters (including by kind: `GET /api/projects/{id}/threads?type=research`), scope and paging. A note is an Editorial comment, a Research reference or a Pedurma apparatus; its states are Open, Resolved and Closed. Both use the same thread and composer: the person is You (in a shared project another person goes by their username), a new note goes to no one until you choose the translator, and the choice resets after sending. A thread shows Ask the translator and Resolve; the rarer actions sit behind ⋯ (Edit note, which edits in place with its kind, references and apparatus behind Details; Note history; Reattach to the selected text; Apply … reading for each variant; Close without resolving; Unassign).
- A **voice note** is a recording a person leaves for other people to listen to: the microphone at the right end of a new note or a reply records up to five minutes (Stop, or Esc to cancel), and the recording waits at the top of the field, with an optional line, until it is sent; until then it is kept on this device, through a reload. In a thread it plays with its waveform, the time played and a speed of 1×, 1.5× or 2×, one recording at a time. Nothing transcribes it, so the translator can't listen: a recording goes to no one, a thread with one offers no Ask the translator, a thread with the translator offers no microphone, and model contexts and publications read only the line written beside it. Golden Edition commentary stays written. Recordings are kept once by their hash in the library, in its backups (as `.m4a`, `.webm` or `.ogg`), and are served only to people who can open the project (`POST /api/projects/{id}/voice`, `GET …/threads/{note}/voice`).
- The Notes place has **References** beside its filter. An empty list says there are no notes yet, with Write a note, or, with a filter on, that none match.
- **References** holds the project's bibliography and witnesses: **New reference** or **New witness** in the header, and an empty list offers to add the first.
- **Processing** opens with **Tokens**, the tokens the project's model calls reported ("at least" where some did not), open for the input and output, how many attempts reported, and each operation's share. Then it lists the runs, one line each: what ran, on which editions (or the one passage a review, fix or note reply was about), its progress, how it ended, how long it took, and Pause, Resume or Cancel (a run waiting while processing is off says under its line that it will not start until processing is on); steps on demand; for imported editions, the Imported English section, which names the package and downloads it exactly as it was imported. **Translate untranslated passages** appears only when an edition has passages without an accepted translation.
- **Project search** (⌘⇧F) searches every edition and the notes, with the same scope chips and matching as Find. It says how many passages and notes match, each passage once whether its Tibetan or any edition's translation matched ("at least" until the last page is read); each result names where it is (Tibetan, Translation or Note, its edition and Passage) and shows the words around the match, cut at a word or syllable, with an ellipsis where the text goes on.
- **Edit source** corrects the project's Tibetan: a durable draft with autosave and recovery that opens at the passage you are on. One bar says what the place is for and holds Discard changes (it asks first), Undo, Redo and Finish, each enabled when there is something to act on; a text of more than 100 passages adds a passage number to go to. Under the bar is one column of Tibetan, each passage with its number, **Split here** (at the caret, or after a selection; the parts stand on lines of their own and stay split while their words are corrected; Backspace where a part begins, or Undo split, joins them) and **Merge with next** (until Keep separate). A passage whose words changed shows what it was before. Where the draft stands is the place's save line in its header. **Finish** says what changed, fills in the reason, which can be rewritten, and names the corrected source; **Finish and translate** creates a new source version and new translation editions ([TRANSLATION-WORKFLOW.md](TRANSLATION-WORKFLOW.md#source-corrections-keep-unchanged-english)) and returns to the first passage changed. Splitting and merging alone is better done in Translate, which keeps the English. Settings opened while editing comes over it as its child.
- **Golden Edition** prepares a critical source from witnesses before translation: the witnesses first, then the base witness chosen from them. Started from an open text, it names that text in its header and Close returns to it.

## Keyboard

Every command is registered once (`frontend/src/main.ts`, through `frontend/src/commands.ts`); the palette, the keyboard, tooltips and the Keyboard shortcuts section all read that registry. Every shortcut waits for an input method to finish composing.

| Keys | Command |
| --- | --- |
| ⌘K | Search: every command that applies now, with its keys (with a selection in a translation, ⌘K is Link). The pipeline switches appear only when typed, never run on a bare Enter, and offer Undo |
| ⌘P | Go to a passage (number or words), a note, a glossary term or a project |
| ⌘[ · ⌘] | Back · forward across jumps |
| F6 · ⇧F6, or ⌘⌥. · ⌘⌥⇧. | Next · previous region: the bar, the text, the inspector |
| ⌘F · ⌘⇧F | Find in text · Project search |
| ⌘S | Save now |
| ⌘. | Focus mode |
| ⌘⌥= · ⌘⌥− · ⌘⌥0 | Larger · smaller · default text |
| ⌘⌥, | Settings |
| ⌘/ | Keyboard shortcuts |
| ⌘⌥↵ | Mark Ready (the notice offers Undo), or reopen review |
| ⌘⌥↑ · ⌘⌥↓ | Previous · next unresolved passage |
| ⌘⌥R | Research |
| ⌘⌥Y · ⌘⌥N | Use this wording · keep the current one, on the focused suggestion or point |
| ⌘⌥P | The passage's tools |
| Esc in a translation | Passage level |

At **passage level** (Esc from a translation; a passage takes focus only from the keyboard): J · K or ↓ · ↑ next · previous passage; ↵ edit it; R Mark Ready; O Options tab; F Review tab; W Words tab; N new note; H History tab; ] · [ next · previous unresolved; / find; Esc closes the inspector. A passage can be reviewed start to finish without the pointer: F, R (its notice offers Undo), ].

Jumps (⌘P, search results, unresolved passages, a note's passage, Contents) record where you were, so ⌘[ and the browser's Back return there, at the same reading position.

## The window

- **An app of its own.** Kanava installs as its own window from Chrome or Edge (the address bar's install button) or Safari (File → Add to Dock), with the letter ཀ as its icon. An install belongs to the address it came from. If the server is stopped, a small service worker shows *Kanava is not running* and reconnects by itself; it caches nothing else.
- **Themes.** Dark (the default), Daylight, or Match the system, from the menu, the palette or Appearance. Daylight is derived from the same three palette colours (background `#262421`, foreground `#E0DBD2`, gold accent `#B8913A`). A window opens in its last theme without a flash.
- **Focus mode** (⌘.) steps the bar and the rail aside and closes the inspector, without re-breaking a line. The active passage is held on a line about two fifths down the window and the rest recede; in the Reader that line follows your scrolling. The bar returns at the window's top edge, with keyboard focus, or when a save needs attention. Esc leaves once nothing else is open.
- **Tibetan in the interface** (labels, fields, findings, notes) is Noto Serif Tibetan at about 1.3× the Latin beside it, marked `lang="bo"`, and fields grow so no stack is cut.
- **Icons** share one 20-unit grid and a 1.5 px stroke.

## Appearance and design system

Appearance settings come from one registry (`kanava/appearance.py`), shared by the interface and publications. On screen a setting can be set globally, for a project, or for Translate or Read alone; a view resolves global → project → view. Each setting shows where its value comes from, and resetting resumes inheritance. Named presets, portable import and export, live previews and conflict recovery are in Settings › Appearance.

Publication typography is set in Publish › Typography, and it is the person's own: **All my publications** (the `house` layer, in their own library) is set once and every project they publish starts from it, a project shared with them included. **This project only** (the `publication` layer) keeps an exception for one project; the person's own panel keeps showing their own value, marks such a control with the value the project keeps, and offers *Use mine here too*. A publication resolves global → project → house → publication. The preview follows a change in place: the page already shown takes the new values and glides to them (0.18 s, none with reduced motion) while the passage being read stays put, with no new render or request; only a typeface the page lacks fetches its stylesheet.

The controls are grouped by the order of the work, the same in Settings and Publish: Text size, Line spacing, Space between, Letter and word spacing, Typefaces, Emphasis, then Page, Layout, Interface and Palette and surfaces. Each group's rows name the kinds of text (Tibetan, Translation, Phonetics, Rubrics, Notes, Headings), so one pass sets every size, then every line spacing. The ranges reach well past ordinary settings (Tibetan cluster tracking to 0.25 em, passages up to 160 px apart, text from 9 to 72 px) but stop where lines would run into each other: Tibetan line spacing stays at 1.65 or more and other text at 1.2 or more. Space within a passage and Passages act all the way down to 0. In the Reader and a publication a space stops only where a Tibetan line meets another line, at how far its letters reach past their line at that passage's size and line spacing: the translation above a passage's Tibetan clears its marks, what follows it and the next passage clear its stacks, and in the Tibetan layout passages clear both (`--tibetan-rise`, `--tibetan-fall`, `--reader-floor`). At the defaults only a heading's larger Tibetan stops a space. Text size and Line spacing are open at first; each place remembers the groups left open, and Publish remembers whether Typography is open. The bundled faces (Noto Serif Tibetan, Lora, EB Garamond) are under `frontend/public/fonts` with their licences and pinned hashes.

The interface derives every value from one token layer, `frontend/src/styles/tokens.css`, fed by the registry: whole-pixel text steps, a 4 px spacing grid, three control heights and one chrome height, surfaces mixed from the three palette colours, one motion curve (zero with reduced motion), and two breakpoints, compact below 900 px and wide from 1600 px (`breakpoints.ts`). Stylelint, run by `npm run build`, rejects values outside the tokens.

Pages are put together from one kit (`frontend/src/page_kit.ts`, `actionBar`, `apart`, `emptyState` and `announceSave` in `client.ts`), so every place reads the same way (`tests/browser/coherence.spec.ts` measures it):

- **Frame.** A place's header lines up with its content, which takes one of three widths: the form measure, Settings' sections beside their list, or the whole width for a table or a workspace (Edit source). While a place is open, no mode in the bar is lit.
- **Four heading roles.** A title, the one title of a place or a dialog, in the display face; a section; a subsection, which every disclosure shares; and a group label, small and uppercase. Features place headings and never restyle them.
- **Actions.** A place's own action is in its header (New project, New reference). A section's actions are an action bar at its end, aligned right, the main action last and the others quiet before it; one that discards stands apart at the left. A dialog's are its footer.
- **Empty states** say what will appear and offer the one action that starts it; a section with nothing to show and nothing to do is not shown.
- **Save line.** A place that saves on its own terms says where its work stands in its header: Edit source's draft, Guidelines' draft, Models' Unsaved changes. Places that save as you type leave that to the bar.
- **Faces.** The serif sets the work's text (translations, quoted passages, note bodies) and the one title of a place or dialog; everything else the interface says is set in its own face.

## Saving and recovery

Every edit saves itself and waits for the library's acknowledgement. A failed save of a translation, note, word boundaries or form is kept in this browser and offered back; the bar says **Not saved** until a save succeeds. A passage changed in another window shows both versions to compare. Each window holds its own recovery identity (a Web Lock), so two open windows never overwrite each other's unsaved work; a new window can take over the identity, and the recovery, of one that has closed. Hosted, a sign-in lasts as long as it is used and ends only after 30 days unused; a request refused because the sign-in has ended says so once (**Signed out**) and offers **Sign in again**; signing in returns the window to the same place, where what was not saved is offered back. Undo stays the safety net.

## One name for one thing

| Thing | Name everywhere |
| --- | --- |
| A note and its responses | note, reply (not annotation, thread, post or comment) |
| A note's states | Open, Resolved, Closed (Resolve note, Close without resolving) |
| The note kinds | Editorial comment, Research reference, Pedurma apparatus (Publish: the plurals) |
| The passage's tools | Word boundaries, Words, Options (the note icon), History, Ready (the ring, which opens Options too), Passage style |
| The rail | Contents |
| A unit of the text | passage (Passage 7, unpadded outside the gutter); never segment |
| What the review and the checks raise | findings (the translator's questions, review findings, validation and glossary checks; the Find filter and the gutter's ◆ count those still open) |
| A finding in Review, answered once | a point (2 points are yours): Keep the wording, Ask the translator, Reply; Mark Ready keeps the wording on those still open |
| What keeps a text from a final publication | problems, counted for the whole text (never "unresolved checks") |
| Glossary and guideline collections | glossary, guidelines, collection; never policy |
| The person and the AI roles | You for the person, everywhere (a note you wrote, a revision you made); in a shared project another person goes by their username (their notes and replies, revisions, decisions and Ready), and someone who can no longer open the project is Former collaborator; Reviewer, Translator and Editor only for the AI roles |
| A person given access to another person's project | collaborator (Add collaborator, Former collaborator); never editor |
| Who made a revision | Translator · AI, You (another person's username in a shared project), Agent, Kanava (its own Auto-fix, imported-English acceptance and Final edit; never Agent), Imported English, Accepted suggestion; Not recorded where the library holds no record of it |
| Counts | each count names its unit; passages where each passage of a text counts once, translations (one for each passage in each edition) where editions are summed: the Library's columns, Waiting for you and project sign-off |
| Appearance scopes | Global, This project, Translate, Read (the modes), Publication |
| What a review is made under | instructions: the glossary, the guidelines, the reference dictionaries and Kanava's built-in instructions, the project's translation approach among them; a change is Instructions changed, taken up by Review again. A rewording of the guidelines leaves reviews and Ready marks as they are |
| Processing mode | By translation group, Whole text |
| Translation approach | Word, Balanced, Expressive |
| Whole-project search | Project search |
| Human readiness | Ready (also the Library column). Only a person grants Ready. An agent may reopen a passage; History tells each time it was marked Ready or reopened, and a reopening by an agent is the agent's (Agent “label”, by its access label where its account can open the project), never You or a person's. A passage the AI reviewed is Reviewed. Agents report Ready for review. |
| Starting a project | New project; Create project |
| Collections (Glossary and Guidelines) | New collection, Duplicate collection, Import collection, Export collection (CSV or JSON), Revision history, Recover unsaved changes (with Recovery history), Used by, Shared collections for this project |
| The Glossary's table | Edit collection |
| Narrowing the term list | Filter terms; the Glossary's search is Find a word |
| The theme | Dark, Daylight, Match the system |
| Closing a place | Close <Place> (Close Library, Close Golden Edition); the inspector's is Close inspector |

API identifiers keep their names (`threads`, `annotations`); only what people read follows this table.
