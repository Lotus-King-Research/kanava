# Implementation and completion evidence

The goal is the complete application described in SPEC.md. This ledger tracks evidence; in-progress items are not complete. No fixture substitutes for live model integration, resource validation or visual inspection.

| Work package | State | Evidence and remaining work |
| --- | --- | --- |
| Strict schemas, Unicode/partition/alignment contracts | In progress | Typed contracts and exported JSON schemas; exact UTF-8/scalar/partition/ownership fixtures pass. Complete linguistic fixture corpus still pending. |
| Immutable transactional storage, atomic revisions, concurrency | In progress | Immutable SQLite history; atomic two-edition acceptance, idempotency and concurrent-writer tests pass. Crash/recovery and full graph audit remain. |
| Projects, source editions, language/translation editions, import | In progress | Paste and bounded Lotsawa extraction; exact original bytes; derived source editions and default/extra translation editions. Browser source-branch/import checks pass. Reference project must still run through the complete GUI pipeline. |
| Durable drafts, exact suggestions, Ready/review | In progress | Durable CAS drafts, local browser recovery copies, exact scalar-range proposal batches, revision history and human Ready. Tests cover conflicts/repeated words/stale results. Complete undo/conflict recovery UX remains. |
| Parametric WYSIWYG workbench, alignment, keyboard/IME | In progress | Dark paired editor, inline drafts, editable token mapping, inspector and reader. Render inspected at 1500×1000. Continuous long-document virtualization and full keyboard/IME gates remain. |
| Glossaries/guidelines, policy impact/versioning | In progress | Versioned collection editor, empty default style, explicit precedence/conflicts, per-passage impact and policy freshness. Full selection/presets/import mapping/history UI remains. |
| AI research, Padma, corpus and translation memory | Pending | Selection UI exists; research worker and resource retrieval/indexes are not connected. |
| Research/editorial/Pedurma annotations | In progress | Revisioned notes, exact anchors, witnesses/raw apparatus, stale-target detection; full bibliography/apparatus/editorial workflow UI remains. |
| Astra CLI and resumable pipeline | In progress | ChatGPT login, Astra xhigh catalog preflight and one live tokenization call verified ([evidence](CLI-VERIFICATION.md)); one-shot CLI adapter with schema/log/context checks, process cancellation and retained attempts. Persistent stage orchestration not connected. |
| KVP phonetics | Pending | Pinned profile described; engine resources, exceptions and output integration remain. |
| Reader and five HTML/DOCX/PDF publication layouts | Pending | Basic reader exists; publication contracts, renderers and verified exports remain. |
| Backup/restore, preference migration, offline resources | In progress | Bundled fonts/licenses/hashes; global appearance persistence and preserving migration. Full library backup/restore and dictionary/phonetic offline resources remain. |
| Full integration, visual, long-document and recovery gates | Pending | Foundation unit/integration/browser tests pass; full workflow is not yet certified. |

Architecture: Python/FastAPI; SQLite transactions and immutable content-addressed BLOB artifacts; TypeScript/Vite with direct DOM editing/selection; bundled fonts; loopback browser interface. Model execution is a subprocess through Codex CLI, never a model SDK/API. Account credentials stay with Codex.

## Current verification

Latest run: 57 Python tests and 2 Playwright browser tests passed; TypeScript and the Vite production build passed.

- Python tests cover Unicode/source loss, token ownership, schema strictness, frozen boundaries, source editions, atomic generation, concurrent writers, durable drafts, stale/overlapping suggestions, Ready events, policy impact, annotation anchors, local HTTP boundaries and CLI protocol failures.
- Playwright covers inline save/reload, live and persisted Tibetan typography, source edition creation without original mutation, exact raw import and an initially empty style field.
- The inspected browser render showed legible bundled Tibetan shaping and the intended serif pairing. Low-opacity row status text was identified and corrected.
- CLI protocol tests use explicitly identified test executables; they are separate from live execution evidence.

## Known unfinished integrity/UX work

- Reader currently shares paged editor data; publication must query the whole immutable snapshot.
- Appearance controls currently persist globally; project/publication overrides, named presets, override indicators and exhaustive CSS/output binding checks remain.
- A conflicting browser draft is retained, but its in-session comparison/recovery flow needs completion.
- Selection capture and late responses need extended browser race/IME testing; inline source-token boundary correction and source lineage mapping remain.
- Pipeline, research, phonetics, dictionary memory, exports and backups are required scope, not optional follow-ups.
