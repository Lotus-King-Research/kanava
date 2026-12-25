# Translation workflow

How a fixed Tibetan source becomes complete English that is **Ready for review**, and how a person then marks the project or individual passages **Ready**. The backend owns these rules. Agent commands are in [AGENT-ACCESS.md](AGENT-ACCESS.md) and screens are in [PRODUCT.md](PRODUCT.md).

## Ready for review and Ready

These are different facts and are never merged.

| | Ready for review | Ready |
| --- | --- | --- |
| Who | The machine workflow (`ready_for_review` in `kanava agent status`) | A person via **Mark Ready** on a passage or **Mark project Ready** in the Library |
| Means | Every passage of every active edition on the selected source version is translated, accepted, structurally valid, has current phonetics and a current AI review, and no work is pending | The person has approved the passage directly or as part of project sign-off |
| What an agent can do | Report Ready for review | Reopen a passage, with the change credited to Agent in History. Only a person grants Ready. An agent's grant request fails with `HUMAN_REVIEW_REQUIRED` (403). |
| Counts for | Handing the text to a human | Final publication, the bar's "n / N Ready", the Library's Ready column |

Agents and their reports say *Ready for review*; *Ready* always means the human decision. Agent work, carried English and imported English never become Ready on their own.

In the passage inspector, **Mark Ready** on a passage with a draft accepts the exact working draft as the next revision and records Ready in the same step. It keeps the wording on the points still open in the passage's Review and records each as kept by that decision, attributed to you; its notice offers Undo, which withdraws only those records, and nothing asks first.

The passage state says a draft is waiting with `accept_on_ready`. Send the shown draft sequence in `accept_draft` (`{sequence}`) with the current accepted revision (0 for a first draft) to `POST /api/editions/{id}/segments/{n}/ready`. See [Accepting a draft](#accepting-a-draft).

To reopen a passage, send `ready: false` with its current accepted revision to the same Ready route. Both `history` and `history-page` return the revision's `ready_events`, with `by: "agent"` for an agent's decision and a credential ID for a named hosted grant.

Enable **Prepare for sign-off** in Settings › Project › Processing to hand all the current editions to one human approval. The editor runs after accepted coverage, current AI reviews, and the other enabled processing stages. It examines the remaining uncertainties, translator questions and glossary flags, and records why the text can stand or what work remains. An authorized agent can submit the same decisions with a source-based reason. Unresolved material review findings, conflicting glossary rules, unfinished drafts, open threads and pending wording decisions still require editorial work.

Open **Project sign-off** in the Library to see edition progress, outstanding work and links to the relevant passages. The agent's decisions to keep wording are available together. When the current text is clear, **Mark project Ready** records approval of every active translation edition of the selected source version and acknowledges the retained findings in the same click. The approval binds those decisions and revisions. A later edit or a change to the instructions reopens the passages it affects. With preparation off, use **Mark Ready** on individual passages.

Read eligibility at `GET /api/projects/{id}/ready`. An authorized human client sends the returned `snapshot_ref` to `POST /api/projects/{id}/ready` with an `X-Operation-Id` header. The backend rechecks the exact snapshot and writes the approval and Ready marks together. Retrying the same operation returns its original receipt.

`GET /api/projects/{id}/translation-workflow` (CLI `status`) gives a state:

| State | When |
| --- | --- |
| `ready_for_review` | Nothing below applies. |
| `processing` | A translation, review, correction or backfill job is queued or running. |
| `blocked` | A job is blocked, paused or failed. |
| `revision_required` | A current AI review asks for changes and no correction has settled it. |
| `incomplete` | Anything else is missing. `blockers` names it with the passages, for example `TRANSLATION_MISSING`, `DRAFT_UNCOMMITTED`, `POLICY_CONFLICT`, `PHONETICS_MISSING_OR_STALE` or `AI_REVIEW_MISSING_OR_STALE`. |

An AI review is current only for the exact accepted revision, under the edition's current glossary and guidelines and the editorial notes attached to the passage. Changing any of them makes the review stale. With Auto-fix on, a passage whose correction rounds ended at the limit, or ended with the text unchanged, no longer blocks Ready for review; its findings stay visible for the person who marks it Ready. Uncertain readings and provisional uses stay explicit too.

CLI commands return a nonzero exit status for errors, an expired `wait`, `blocked` and `revision_required`. A `wait` watches the source edition and text version from its first poll. If a later poll reports a different edition or version, it exits with `WORKFLOW_BINDING_CHANGED`.

## Starting a translation

1. **A source.** New project offers a Tibetan text (pasted or a Lotsawa House link), a Golden Edition, or completed work ([COMPLETED-WORK.md](COMPLETED-WORK.md)). Agents use `kanava agent translate` (new source), `prepare` (new source, processing paused) or `start` (an existing project's selected source).
2. **Glossary and guidelines first.** Install the selected glossary and guidelines before translation starts. The CLI's `--policy FILE` takes a native `PolicyInput` with the exact glossary and full guidelines. The CLI retains the file, installs its contents as a project collection and selects that collection alone. The collection's source and revision stay recorded.
3. **Editions.** A new project gets one translation, named **Translation**. Every edition is one translation in its language: more languages, and more editions within a language, can be added later. A Word translation made by an earlier version stays as an ordinary edition until it is archived. A request that still carries the earlier setup choices is accepted when it asks for no Word translation (`include_word_translation: false`, an edition `purpose` of `readable` or `custom`), and those fields are ignored; one that asks for a Word translation is refused. Editions are listed by name, then the oldest first, and a project opens on the first one of its source until you choose another.

A **Golden Edition** prepares the source itself before translation: from a BDRC work ID or identified Unicode witnesses, through the stages discover, verify, extract, collate, choose, review and handoff, as a faithful base, a base with documented exceptions, or an eclectic edition. Opening and closing readings bound the work when a digital copy holds more; a facsimile can stay as evidence, supply Unicode through its PDF text layer, or pair an image-only scan with a page-checked transcription. The verifier records its witness checks, the reading agent selects attested readings, and a separate review checks the choices before the edition is frozen, either fully automatically or with editor checkpoints. Its notes and evidence stay with the passages. The editor reads the edition in fixed pages (Page N of M), set as print sets Tibetan, and chooses at each variant between reading cards that list the witnesses for each reading; turning a page keeps the inspector and takes the page's first variant. A witness's reading comes in the base's spacing and lines: its own line and paragraph breaks are its page's, not the text's, so choosing it never breaks a sentence, and a difference only in spacing shows no exact form. Words only some witnesses have join the word before them as those witnesses write it: where they run on with a tsheg (མེད་དོ།), the edition prints the tsheg, not the shad the base ends that word with, in the preview as when recorded. A mark for text only other witnesses have, or for an omission chosen, takes no room, so the text reads as it prints. A mark says where its variant stands: amber with a solid rule while it needs the editor (no recorded reading, or a review finding), only a hairline under it once recorded; the variant in the inspector is filled and outlined, with a bar in the margin, and the mark under the pointer is shaded. A change not recorded yet stays with its variant across variants, pages, views and reloads until it is recorded or discarded, and the inspector says so. **Add a reading** gives the editor a reading of their own: over a selection in the text, with A, or under a variant's readings. The inspector shows what the text has there now and the reading, which starts from it. At a variant it joins the witnesses' readings; where the witnesses agree, the selected words, widened to whole syllables, become a variant of their own, with the witnesses' words as its first reading. It comes in picked, not recorded, says who added it, and is recorded like any other reading. The form warns when the reading drops the tsheg, shad or space that ends the words, which would run it into the words after it. Adding one voids the review of the choices (a new variant, which has no choice yet, returns the edition to choosing), and a faithful base takes none. Withdrawing a recorded reading opens its variant again, so an edition in review or handed off returns to choosing, and is reviewed again once its choices are complete. The folio opens Go to (a page, or a variant by its number); Next to review, `]` and `[` walk the variants that need the editor, past those the witness filter hides; ← and → turn pages and ↑ and ↓ scroll one. Reopening, reloading or going Back returns to the same view, page, variant and witnesses, and Close and Esc leave as Back does. Steps that record many readings ask first: Keep base at remaining sites records the base reading in the editor's name and can be undone at once, or taken back from Workflow until the edition is frozen; Let Kanava choose records the model's readings as Kanava's. **Choose** takes the variants one at a time, and a touch phone opens the Golden Edition there: the phrase around the variant with the reading in place, the readings as tiles with their witnesses, Keep this reading or another reading, Skip, and Undo. **Start translation project** activates the frozen edition in the same project; translation and review requests, and source-first external review, receive its witness evidence.

**Edit** changes the text itself: click in the text and use Edit in the bubble at the caret, press E, or select words. The inspector holds the clause there (between shads, short of the variants on either side) with the caret where it was; the text shows the edit as it is written, and Record edit (⌘↵) records it at once, with an optional editorial reason. Where the witnesses agree, the edit becomes an **emendation**, numbered E1, E2, … in the order they are made and never renumbered or reused: a change in the marks between syllables, or an insertion, takes in the syllable beside it, and the witnesses' words stay as its first reading. At a variant (E with the variant open, or a selection inside it) the words are recorded as a reading of one's own beside the witnesses'. Where the text already has one's own reading (an emendation one made, say), Edit changes that reading in place, as Change does, instead of adding another; a caret at its edge counts as in it, since a click on a short word lands there as often. The collation's variants keep their numbers whatever emendations come before them (Variant 35 of 898 stays that), and Go to takes an emendation's number too (E2). Only the editor who added a reading can change it (Change keeps it recorded, with the new words) or remove it (Remove asks first; an emendation with none left is gone, and the text has the witnesses' words there again); anyone else, an agent included, adds a reading of their own beside it.

## The pipeline

One persistent queue per project, run by the pipeline worker:

| Stage | How | Model role |
| --- | --- | --- |
| Dividing into passages | The model proposes passages and marks their translation groups; Kanava checks exact source coverage. | `segmentation` |
| Word tokenization | Botok, offline. Word boundaries can be corrected by hand later. | none |
| Translation | Every edition of a passage at once. | `translation` |
| Phonetics | BoPhono's Lotus King Translation (LKT) scheme, deterministic, from the current word snapshot, with project exceptions. Revisions keep their scheme and provenance; generating over a human-corrected passage makes a comparison candidate. | none |
| Glossary checks | Flag a rendering the glossary discourages, and glossary entries that conflict, in the accepted English. | none |
| AI review | Each accepted revision is reviewed under its current inputs. | `review` |

Kanava does not check that a glossary entry's own rendering appears in the English. A search for one English form cannot tell a plural, an inflected form or an approved exception from a miss, so it raised more false findings than true ones. The translator and the AI review receive the entry and judge its use in the passage. To catch a rendering that must not be used, list it under the entry's discouraged renderings: every passage that still has it is flagged.

A passage's first accepted translation, and any revision an agent accepts, queues its own attributed review. A person's change to an accepted translation queues none: **Ask for a review** in the passage's foot (`POST /api/editions/{id}/segments/{n}/review`, with an `X-Operation-Id`; CLI `review-passage`) reviews that passage when asked. It follows Auto-review (`AUTO_REVIEW_OFF` when it is off), reuses a review already made of the same wording under the instructions as they read now and the same notes, and queues nothing twice. The passage's state says where this stands in `review_request`: `available` (it has no review made under the instructions as they read now), `waiting`, or null when it has one or reviews are off. Saved text or word-boundary corrections schedule word-link proposals, which wait for an explicit decision; they never rewrite the saved words. Research requests and proposed word-link repairs share the queue and can run between translated passages.

**Concurrency.** `max_parallel_segments` bounds how many passages run at once: 1 by default in the app and the API, 4 for new CLI runs (`--parallel 1–16`). Retries keep the recorded value.

**Translation groups.** The agent that divides the text into passages also gives each passage a hidden `group_id`: its translation group, the consecutive passages that make up one sentence or other unit of meaning, so that none of them can be translated correctly without the others. A passage that does not complete its sentence (one ending in a connective particle such as ཏེ་ or ཅིང་) belongs with the passages that complete it; a sentence spread over verse lines or a stanza, an enumeration with the words that introduce it, and a quotation with its introduction stay together. A group ends where its sentence ends. A passage that completes a sentence on its own, and every title or heading, is a group of its own. A text kept line by line gets its groups from the call that styles its lines. Groups continue across segmentation windows. The id is never shown and changes no passage boundary. A group never holds more than 30 passages; a longer run is split into balanced parts. Splitting or joining a passage in the source keeps its group (a join keeps the first passage's). A text divided before groups existed has none, so each of its passages is a group of its own.

**Processing mode** (Settings › Project › Processing, or at creation): *By translation group* (default) or *Whole text*. The CLI's `--processing group|whole` sets it for `translate`, `prepare` and `start`; a retry keeps the recorded mode. By group, every agent turn is one group: translation, AI review and Auto-fix corrections with their reviews. A queued review or automatic fix is sent together with the queued work of its own group's other passages, whatever the mode, and never with passages of another group. The passages of one turn are read as one unit, and each answer stays with its own passage. The worker splits a turn when the request is too large or times out, and keeps the valid passages before retrying the rest. A project saved with the former *Passage by passage* or *Batch* modes runs by group. A manual passage fix runs on that passage.

**Pause, resume, retry, cancel** through `POST /api/jobs/{job_id}/control` (CLI `control`), with an optional `expected_state` guard. A restart resumes unfinished work; completed attempts are kept and reused.

**Prioritize this project** in Settings › Project › Processing moves its eligible translation, review, correction, and editorial work ahead of other projects in the library. One project can have priority at a time. In-flight model calls finish, and a running translation can yield between batches when the prioritized project's translation is queued.

## Names

Every translation, correction and AI review follows one rule for names of people, deities, places and lineages. It is built into the instructions (`NAME_RULE` in `kanava/translation.py`), so it holds whatever glossary and guidelines a project uses:

- A name the Tibetan spells as transliterated Sanskrit (ཧེ་རུ་ཀ, བི་མ་ལ་མི་ཏྲ) is given in Sanskrit without diacritics: ś and ṣ as sh, ṛ as ri, other marks dropped (Heruka, Vimalamitra, Manjushri).
- Every other name is given as the Tibetan name in phonetics, never as its Sanskrit equivalent or a translation of its meaning: ཀུན་ཏུ་བཟང་པོ Küntuzangpo, སྤྱན་རས་གཟིགས Chenrezig, རྡོ་རྗེ་འཆང Dorje Chang. A name that joins Tibetan words to a Sanskrit element counts as Tibetan (པདྨ་འབྱུང་གནས Pema Jungne, ཤཱཀྱ་ཐུབ་པ Shakya Thubpa).
- The rule decides Sanskrit or Tibetan even where a glossary entry or the guidelines give the other form: standard 2.1.1 still lists Samantabhadra for ཀུན་ཏུ་བཟང་པོ and Vajradhara for རྡོ་རྗེ་འཆང, and new work gives Küntuzangpo and Dorje Chang. Those rows were left as they are so that existing projects are not re-reviewed. A glossary entry in the form the rule chooses sets the name's spelling.
- One spelling per name throughout a text. Epithets, honorifics, titles of works and mantras are not names and follow the policy.

The rule changes no existing English and starts no reviews: earlier passages change only when a correction or review is asked for.

## Translation approach

Each project chooses how closely its English follows the Tibetan's words: **Word**, **Balanced** (the default) or **Expressive**. Choose it in Settings › Project › Processing or the New project form, as `approach` in `POST /api/projects` and `PATCH /api/projects/{id}/management`, or with `--approach word|balanced|expressive` on the CLI's `translate` and `prepare` (a retry keeps the recorded approach). Each approach is one text built into Kanava (`TEXTS` in `kanava/approach.py`) and edited nowhere else; glossary and guideline collections carry none of it.

| Approach | The English |
| --- | --- |
| Word | follows the Tibetan word by word, as closely as grammatical English allows: the source's order of phrases and clauses, every word that carries meaning, the same English for a repeated Tibetan word. It may read as a close translation rather than idiomatic prose. |
| Balanced | keeps its relationship to the Tibetan systematically recognizable and puts lexical distinctions, components, pairings, repetition and relationships ahead of stylistic smoothing; within that it may rephrase naturally. Every project worked this way before projects chose an approach. |
| Expressive | is natural, idiomatic English. It may restructure, reorder, join or divide sentences within a passage, provided it says everything the Tibetan says and nothing more. |

Glossary renderings, the guidelines' terminology rules and the rule for names bind in all three.

Every step that writes, checks or edits the English sends the project's text with its own instructions: Auto-translate, corrections (Auto-fix and **Ask the translator to revise**), AI review (wording that departs from the approach is a finding; wording it allows is not), Final edit (it edits only as far as the approach allows), Prepare for sign-off, the translator's replies to notes, and each [external review](EXTERNAL-REVIEW.md) run. The edition's policy snapshot carries the choice as `approach`. Balanced is left out of the snapshot and the project record, so both read exactly as they did before the setting existed. The approach is part of `Policies.fingerprint` and not of `Policies.currency`: choosing another one puts nothing out of date and starts nothing. New work follows it at once, and **Review again** or **Ask for a review** reviews earlier passages under it. `GET /api/projects/{id}/translation-workflow` (CLI `status`) reports it.

## Project switches

| Switch | Default | What it does |
| --- | --- | --- |
| Auto-translate | on for a project created with processing started (the app's default); off for one created paused, as the CLI's `translate` and `prepare` create theirs before starting their own run | Starts translation automatically. **Translate untranslated passages** starts a run by hand. |
| Auto-review | on | Reviews accepted text automatically, including what was waiting when it was switched on. |
| Auto-fix | off | Repeats correction and review for passages whose current review asks for changes or is uncertain, up to the round limit. |
| Final edit | off | One whole-edition edit of each English edition once everything else has settled. |
| Prepare for sign-off | off | An editorial pass on flagged passages after the other enabled processing stages. Offers one human approval in the Library. |

Read and set them in Settings › Project › Processing, at `GET/PATCH /api/projects/{id}/pipeline` (`{operation_id, stage, enabled}`), or with `kanava agent pipeline PROJECT [--set final_edit on --operation-id ID]`. The automation keys are `auto_translate`, `auto_review`, `auto_fix`, `final_edit` and `prepare_signoff`. **Fully automatic** in the project form enables all five stages. At CLI setup, use `--prepare-signoff` to opt in alongside the `--fully-automatic` translation preset.

Switching Auto-review or Auto-fix on returns as soon as the switch is saved. Finding the passages it takes up runs afterwards as a `backfill` job (stage `auto_review` or `auto_fix`), a few passages per transaction, so saves never wait behind it. The job is listed with the project's jobs, holds the workflow report (for the editions it has not passed yet) and Final edit until it finishes, and continues after a restart. Switching off stops it; switching on again checks every passage again without queuing the same work twice.

While the switch is on, restoring an edition adds its passages back to the check. If the check has finished, a new check covers the restored edition. Blocked and failed checks keep their diagnostics until Resume or Retry.

## AI review

The `review` role can use a Codex, Claude or Gemini model. Gemini runs only through the signed-in Antigravity CLI ([OPERATIONS.md](OPERATIONS.md#ai-providers-on-the-host)). Settings › Connections shows whether it is signed in and connects it.

Outcomes are `pass`, `uncertain` and `changes_requested`. A review keeps the exact revision, a snapshot of the instructions, the attached editorial and research notes and the model evidence it used. A current review with `changes_requested` blocks Ready for review until a correction settles it.

Batch reviews keep every valid, uniquely bound passage result. Missing, duplicated or malformed members are retried individually; a malformed batch falls back to single reviews. A passage that still returns format errors after its bounded attempts waits and resumes automatically, after 1, 2, 4, 8, 16 and then 30 minutes; explicit Retry or Resume clears the wait. Large Antigravity requests travel as read-only input files, and every byte is checked against the delivered messages before a verdict is accepted (`REVIEW_INPUT_TRUNCATED` and `REVIEW_OUTPUT_MISSING` are retried within the limit). An absent review never counts as coverage.

`GET /api/jobs/{job_id}/failures-page` lists failures, including provider errors seen while a CLI is still retrying (`phase: "inference"`). `MODEL_AT_CAPACITY` is a model-capacity rejection, separate from the account's usage allowance; the timeout bounds generation and capacity waiting separately.

### Instruction changes

Saving a glossary, a shared-collection choice or Reference dictionary permissions creates a `backfill` job (stage `policy_review`) in the same transaction. Guideline text alone starts no check and puts nothing out of date. It speaks to every passage, so a save would otherwise review every passage of every project that uses it and take every Ready mark with it. Reviews, Ready marks, accepted translations and remembered ones made before a rewording stay as they are (`Policies.currency` compares the built-in rules, the target language, the glossary entries that apply to the passage and the reference dictionaries, and leaves guideline wording out). A review under the new text is asked for: **Ask for a review** for one passage, **Review again** for an edition, from the command palette or `review-again`. A review someone asks for is matched on the exact instructions (`Policies.fingerprint`), so asking after a rewording, or after the project chose another [translation approach](#translation-approach), makes a new review. A review marks this in `policy_reworded`: current, made before the guidelines were reworded. Sign-off decisions stand through a rewording too: a decision keeps its own evidence while the policy it was made under still says the same to the passage (`signoff.passage_finding`). Phonetics stay current when a collection is saved again without a change to a phonetic row: the collection's revision number is no part of what they are made from (`phonetics.said`). A save that changes guideline text and glossary terms reviews the passages those terms occur in. The job queues the reviews the change calls for, a bounded chunk of passages per transaction. Those reviews wait for the check to finish. If it fails, Retry continues from the last completed chunk while translation can proceed. A newer change takes over the passages the check had yet to reach. Metadata-only and unrelated-term changes queue nothing. Switching Auto-review off stops the check. Switching it back on checks waiting reviews against the current instructions before they run. These edits and reviews preserve accepted English, drafts and Ready.

A change that no save starts a check for, such as a new built-in default, leaves reviews made under earlier instructions. The edition says so once, in the Contents rail ("N passages reviewed under earlier instructions"), rather than on every passage; a passage says it only when its own glossary terms changed. **Review again** (`POST /api/editions/{id}/review-again`, with an `X-Operation-Id`) starts the same `policy_review` check a save does, follows Auto-review (`AUTO_REVIEW_OFF` when it is off), and queues nothing twice for a retried operation. `GET /api/editions/{id}/reading-index?items=false` returns the counts, `reviewed_before` and `policy_changes` without the passages.

## Corrections and Auto-fix

- **Ask the translator to revise** (the passage inspector's foot; `POST /api/editions/{id}/segments/{n}/fix`, CLI `fix-passage`) queues one correction and a fresh review of the result.
- **Auto-fix** repeats that cycle. The limit is the project's `auto_fix.rounds`: 1–5 per passage and edition, default 3, set at creation (`--auto-fix [ROUNDS]`) or in Settings. A round ends the cycle early when the review passes, or when the correction left the text unchanged and the review is still uncertain. Reaching the limit keeps the current English and its findings and lets the workflow continue; it never turns findings into a pass or into Ready. Restarts and repeated review events keep the rounds spent. After the limit, the passage's foot offers **Allow another round** in place of *Ask the translator to revise*, which runs one more correction by hand.
- **Explicit corrections by an agent** use selected proposals (`accept-proposals`), a guarded native draft (`save-draft`) and a guarded `commit`, which queues a fresh review ([AGENT-ACCESS.md](AGENT-ACCESS.md#change-work-with-guarded-operations)).

Technical retries of a failed model call are separate from the round limit.

## Options

The translator and the reviewer offer other complete wordings of a passage; the passage inspector's first tab, Options, shows them for the editor to choose between ([PRODUCT.md](PRODUCT.md#the-passage-inspector)).

- **The translator** returns `options` with every translation: the whole passage as it would read had one of its own `translation_issues` doubts gone another way, with the indexes of the doubts it answers, at most four. A wording that repeats the translation or another option, or answers no doubt, is dropped. They belong to the revision they were offered for: a commit of the same wording keeps them (renumbered when doubts were resolved), a new wording leaves none.
- **The reviewer** sees the translator's options (`translator_options` in its rows) and offers a replacement only where one span carries its finding. Each such suggestion of a current review becomes a wording, the replacement set into the accepted text; one that would repeat a wording already offered, or the accepted wording itself, is not added. A newer review of the same kind replaces them.
- `GET /api/editions/{id}/segments/{n}` lists them under `options` (`option_id`, `text`, `by`: `translator`, `reviewer` or `you`, and the doubts or findings each answers).
- **Choosing one** (`POST /api/editions/{id}/segments/{n}/options` with `option_id`, `operation_id`, `client_id` and the exact `expected_sequence` and `expected_parent_revision`; CLI `take-option`) saves it as the passage's draft, with the option, who offered it and the revision it was offered for as provenance: History names the translator or the suggestion as the wording's source, and the choice stays with whoever made it. `option_id: null` takes the accepted wording back with its marks. A stale sequence or revision is refused (`DRAFT_CONFLICT`), as is an option no longer offered (`OPTION_UNAVAILABLE`). Choosing never accepts the wording or grants Ready: it is accepted like any edited wording, and Ready stays the person's decision.

Translations and reviews made before options existed offer none until the passage is translated or reviewed again.

## Accepting a draft

A draft becomes the passage's accepted wording as it stands. Nothing links its words to the Tibetan.

- **Mark Ready** accepts the draft and records Ready in one step (`accept_draft`, above). **Accept draft**, in the inspector's foot, accepts it and leaves Ready alone (`POST /api/editions/{id}/segments/{n}/commit`, CLI `commit`).
- `accept_on_ready` in the passage state says a draft is waiting: wording, marks or word grouping that differ from the accepted revision, or a first draft.
- Saving word boundaries, or adopting the preferred word grouping, leaves the accepted wording as a draft on the new grouping, to be accepted again. Ready is cleared.
- A passage without its word grouping gets it locally when accepted.
- Imported English is accepted as it stands, without any model call ([COMPLETED-WORK.md](COMPLETED-WORK.md#accept-imported-english-without-changing-it)).
- Word links stored with earlier revisions stay in the library and its backups. Nothing shows, checks or requires them, and their notes are not points. `alignment` in a draft save and `alignment_request_id` in `accept_draft` are accepted and ignored. For a window that still expects word links, the pipeline settings answer `word_matching: false` and an imported edition's status answers `word_matching: false`, `failed: 0` and `failures: []`.

## Final edit

Final edit arms one whole-edition edit for each English edition on the selected source. It waits until the English is complete and accepted and translation, review and correction work on that source version has finished, including scheduled automatic retries. Paused work and stopped runs awaiting a person leave it eligible once the English is complete.

The editor works from the current saved English of every passage, with review findings, conflicts with the glossary or guidelines and open notes as evidence. A question becomes a note; a suggested wording applies to its exact saved text through the normal proposal operations, and formatting on surviving words carries through. If earlier processing resumes during a final edit, the worker waits and rechecks the edition before publishing suggestions; note changes invalidate an edit in flight. Switching it off and on again arms a new pass.

## Questions and notes

A passage's notes are its conversation ([PRODUCT.md](PRODUCT.md#the-passage-inspector)). **Ask the translator** sends a note to the AI translator (`annotation` role, "Note replies"), which replies in it and saves any change as a draft, never Ready.

**Keep the wording** settles the translator questions in that point for the accepted revision and its current evidence. Reopening the point also reopens its questions.

When an investigation settles a translator question without changing the English, `POST /api/editions/{id}/segments/{n}/translation-issues/resolve` (`TranslationIssueResolution`) records the questions and evidence in a completed source note, accepts a revision with the remaining questions and queues a fresh review. English, source, formatting and Ready are unchanged.

## Source corrections keep unchanged English

Split and merge passages in **Translate**, where you read them ([`passage_changes.py`](../kanava/passage_changes.py)). Select Tibetan in a passage and press **Split here**: what follows the selection becomes the next passage. Select over several passages and press **Merge passages**. With nothing selected, a passage's Split tool (S) asks where, and its Merge tool (M) takes the next passage. **Undo**, in the notice, with ⌘Z or as *Undo split or merge* in ⌘K, brings the passages back as they were and keeps work done elsewhere since.

A split or a merge never changes the Tibetan. It creates a source version and one new edition per translation, which takes the earlier edition's place under the same name. Every other passage keeps its wording, history, reviews, notes, suggestions and Ready under its new number. The passages themselves keep their English as a working draft, divided or joined, and need Ready again. Nothing more can be written to the edition left behind (`EDITION_CONTINUED`); `GET /api/editions/{id}/successor` says where it, and any of its passages, went on, and open windows follow by themselves. Imported source objects keep their boundaries, and Edit source must have no unfinished changes.

The same operations are `POST /api/editions/{id}/segments/split`, `…/merge` and `…/undo` (`PassageSplit`, `PassageMerge`, `PassageChangeUndo`) and `kanava agent split-passage`, `merge-passages` and `undo-passage-change`.

Edit source → **Finish and translate** creates a new source version and one new translation edition per parent edition. Each new edition starts from its parent's English wherever the source lineage proves the passage's inputs unchanged ([`carry_forward.py`](../kanava/carry_forward.py)):

| Check | Rule |
| --- | --- |
| Lineage | One-to-one `unchanged`; exact Tibetan and source hash. |
| Layout | Same passage type, formatting and list item. |
| Context | Both neighbours unchanged and adjacent, with identical separators. A change next door retranslates the neighbours. |
| Instructions | The child's passage fingerprint matches the instructions used for the English or the parent edition's current instructions. |
| Language and name | Same target language and edition name. |
| Evidence | Same Golden Edition witness variants. |
| Notes and marks | Translation issues and marks revalidate against the corrected passage. |
| Destination | The new passage is empty. Existing work there is never overwritten (`kept`). |

Accepted revisions carry as revision 1 with origin `memory_reuse`; differing working drafts (imported English included) carry as drafts when their marks still fit the text. Every carried record names its origin, instruction snapshot, lineage and the checks that passed. Ready never carries. English that was already outdated in the parent stays outdated, and its review stale, until the normal workflow brings it current. When content, tokens, notes and the instruction fingerprint match exactly, the carried revision references the origin's AI review and that review counts. Auto-fix skips that reused review.

The job then translates only passages with no accepted revision that were not carried. A carried draft protects its passage only while it holds text. Each passage's outcome is `carried`, `translate` or `kept`, with a reason such as `source_edited`, `context_changed`, `policy_changed`, `mapping_unverified` or `destination_edited`.

| Where | What |
| --- | --- |
| Finish | `carry_forward` per new edition; the workbench says how many passages kept their English. |
| Passage | `memory` in `GET /api/editions/{id}/segments/{n}` (`policy_current` against today's glossary and guidelines, `policy_current_when_carried` as found then); the Review tab shows "Carried from the earlier source" and, for a changed line, "Earlier English for this passage" with **Use this wording**. |
| Report | `GET /api/editions/{id}/carry-forward?after=&limit=&outcome=` |
| Resume | `POST /api/editions/{id}/carry-forward` (`MemoryCarryForward`), idempotent. |
| Suggestion | `POST /api/editions/{id}/segments/{n}/memory-suggestions` (`MemoryReuse`) applies only an offered candidate, through guarded memory reuse. |
| CLI | `passage`, `carry-forward`, `carry-forward-run`, `use-memory-suggestion`. |

## Imported English is never retranslated

No translation run, however started (Translate untranslated passages, `POST /api/projects/{id}/process`, a retry, Auto-translate), translates an imported English edition. Its drafts stay exactly as imported until a person or the imported-acceptance operation accepts them ([COMPLETED-WORK.md](COMPLETED-WORK.md)).

## Models

Settings › AI models › Models (`GET/PUT /api/settings/models`, `POST /api/settings/models/refresh`, with the settings version) assigns three slots and each role to a slot. The choice belongs to the account and is the same in each of its libraries; work on a shared project uses its owner's:

| Slot | Default |
| --- | --- |
| Primary | Codex `gpt-6.2-sol`, max reasoning |
| Secondary | Gemini `gemini-4-hydrogen`, xhigh |
| Tertiary | Claude `claude-opus-5-5`, max |

**Refresh** discovers the models the connected providers offer, and names each one it could not ask; connecting a provider refreshes its models by itself. **Add model** adds a name and reasoning level by hand. Roles: segmentation, translation, corrections and Auto-fix, review, final edit, thread replies and research. Review uses Secondary by default; every other role uses Primary. Only review accepts Gemini. Codex accepts the Sol family and `gpt-6.3-astra` (older Astra releases stay excluded), Gemini the Hydrogen, Carbon and Neon families, and Claude any model except the Astra and Fable families. Kanava resolves the slot before each new attempt, including retries; completed attempts keep their original model evidence. A slot whose model is no longer allowed needs a replacement in Settings before work assigned to it runs.

Codex runs through Codex CLI 0.166.0 or later with its ChatGPT login and delegation disabled; Claude runs through Claude Code with its own subscription sign-in. Both are connected in Settings › Connections. Work that finds no sign-in stops with that message and continues once the provider is connected. Source text and the selected translation context go to the assigned provider. Prompts, schemas, outputs, logs, validation results and token usage are retained in the library (`kanava agent usage [PROJECT]`, `GET /api/projects/{id}/token-usage`).
