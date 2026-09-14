# Reference implementations and integration evidence

Inspection date: 14 September 2026. These findings inform SPEC.md; they are not claims that Kanava has already implemented or validated the complete application.

| Reference | Inspected version | Relevant source |
| --- | --- | --- |
| Poise | `523aa0c9a6e58a1c38b79cff04119950cd719dc1` | `src/typo.ts`; `src/views/editor-view.ts`; `src/views/chat-pane.ts`; `src/style.css` |
| Confab | `108a8b6363cca63bc90b6f33f948376a00214503` | `frontend/src/main.ts`; `confab/static/typography.css`; `confab/static/gui.html` |
| Pairs | `ffcf18a57076d980594f2e8efcc965d1266ef1ba` | Paired editor, selected-text context, reader, routes/models |
| Padma dictionary lookup | upstream `eae8cd6aae13931f8744ca2970b12050323e6545` | Local checkout inspected at `742c468960645ef2741bef2eec8504de052ef873`; current upstream revision identified separately |
| Padma dictionary data | `10d87f02e108aa5e527d71463faa4e0a3963f40a` | `data/dictionaries.csv`, 21 dictionary labels |
| bophono | `0c7872d1f467f4306f4a9ee3416f2d0e85ad8e06` | KVP converter, exceptions, 2025 request tests, current requirements tests |
| Codex CLI | locally installed `0.154.0` | `codex exec --help`; official non-interactive and configuration documentation |

**Typography.** Poise uses a typed configuration, grouped slider metadata, a small set of font archetypes, CSS custom properties, live application, and local persistence. Its Writer archetype uses Lora for body and headings. It independently exposes paragraph spacing, heading size/weight/leading/spacing, table density, content width, and comment appearance. Heading spacing is relative to heading size. Hidden panels are inert and can be closed with Escape.

Confab exposes text size/leading, heading scale/weight/tracking/leading, content width, paragraph/list rhythm, and text/heading/link/quote colors. Changes apply immediately to CSS variables and persist after a short debounce. Its normalizer merges defaults with stored settings, and its theme handling maps inherited palette values.

Kanava uses one typed parameter registry rather than copying either implementation’s scattered settings definitions. Its registry must cover separate Tibetan, translation, phonetic, annotation, and interface typography and be consumed by both GUI and publication. Preserve user settings during migration; Poise’s inspected version deliberately wipes stored preferences on some version changes. Keep colors under one theme owner; Poise previously exposed ineffective color controls because another system overrode their bindings. These are specific failure modes to avoid.

**Suggestions.** Both apps render a description, before/after content, optional surrounding context, and explicit Accept/Decline controls. Focusing a card locates and highlights the passage. Poise treats an accepted change as an undoable editor operation, checks the document identity, and schedules a save. Confab provides batch acceptance and visible applied/declined/conflict states.

Their matching algorithms are inspiration, not the final integrity contract. Confab includes first/last-match fallbacks when anchors do not resolve. Poise rejects unanchored duplicate matches, but its anchored loop can still choose the first match when multiple candidates share the same context. Kanava must use exact source/edition/revision identity and ranges, and verify the captured old text. It must not infer an edit target from a vaguely similar passage. Confab’s separate text-area editing mode is not carried over; Kanava edits the rendered text directly.

**Padma.** The exact package is [Padma-Dictionary-Lookup](https://github.com/Lotus-King-Research/Padma-Dictionary-Lookup), with a separate [dictionary data catalog](https://github.com/Lotus-King-Research/Padma-Dictionary-Data/blob/10d87f02e108aa5e527d71463faa4e0a3963f40a/data/dictionaries.csv). The inspected class downloads the catalog, loads selected dictionaries through pandas, converts Wylie queries, and supports exact, partial, fuzzy, and description matching. It returns source-grouped results. Initial construction can download many dictionaries, and substring operations use regex-capable pandas matching. A Kanava adapter needs pinned/cacheable resources, literal query handling, isolated loading, and output validation. AI explanation remains the owner’s requested default word-lookup behavior; dictionary results are separately attributed references.

**KVP authority and differences.** [bophono issue 22](https://github.com/Esukhia/bophono/issues/22) links the [KVP phonetics guide](https://github.com/user-attachments/files/16976858/KVP-phon.pdf) and a [correction list](https://github.com/user-attachments/files/16976872/KVP_Phonetics_tool_corrections.csv). The guide was extracted and its exception/rule page visually inspected. It limits diacritics in translated phonetics, while the correction list and current engine tests include different accented forms. The current engine has later KVP changes and tests; the open issue alone does not prove its entire current implementation is obsolete.

A direct probe of the pinned current engine produced `ཡུལ → yül`, `བྱེད → jé`, and `སེང་གེ → sengé`. These demonstrate the need to distinguish a concrete engine profile from an undifferentiated claim of KVP conformance. Line phonetics starts from the maintained KVP implementation; names, terminology, and publication exceptions remain explicit, editable, and versioned. The guide and engine must not be combined through an undocumented global accent replacement. Full scheme validation remains an implementation acceptance task.

| Acquired reference | SHA-256 |
| --- | --- |
| KVP guide PDF | `9c5e0162938517299d28c75ae6bf462858e84fb9d5a0426840d6788b924f0b2b` |
| Linked KVP correction CSV | `aa37f16e751d83dd034fda808e23044caf3d279ab1b8f8319e64939ef0a215be` |
| Padma dictionary catalog | `f1b02677a4d17b2cb19836bb260eb85f9e205ddbe8f06c0684a9e40c097cf635` |
| Owner’s Lotsawa Tibetan page HTML | `58816b825df7a98b56f35d12536ee118a7f345b73c8a7a44cd58eaf3a536615e` |

**CLI execution.** The installed CLI exposes non-interactive execution, stdin prompts, JSONL events, structured output schema, final-message output, explicit model/configuration, an isolated working directory, and ephemeral execution. See [official non-interactive execution](https://learn.chatgpt.com/docs/non-interactive-mode) and [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference). Availability of flags is not evidence of model-account access, effective context capacity, or disabled compaction. Those require an adapter preflight and retained integration evidence. No live model invocation was performed during this specification update, and no API integration was introduced.

**Scope reconciliation.** The original two-English-field contract was generalized to separately identified language editions with atomic initial generation and independent later revisions. Accepted alignment is now available for every edition so the user can inspect and edit the Tibetan correspondence while reading expressive English. Full automation ends in reviewed candidates; human Ready events govern completion. The supplied source URL and all five publication combinations are explicit acceptance fixtures. Local browser operation, recovery, and all exposed appearance parameters remain required.
