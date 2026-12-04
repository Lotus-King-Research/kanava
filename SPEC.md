# Kanava: Local Translation Workbench — Product and Integrity Specification

Status: full product scope defined; implementation in progress. Full acceptance gates are not yet met. Revised 14 September 2026 from the owner’s decisions and direct inspection of Pairs, Poise, Confab, and the reference resources.

## 1. Purpose and scope

Build the complete local, single-user translation workbench. The product lineage is BuddhistCat → LopenLing → Pairs → Kanava. Pairs supplies the paired editing workflow; Poise and Confab inform suggestion review and exposed typography controls. This specification defines the product, GUI behavior, durable data contracts, model execution, and acceptance criteria. A mock interface or a translation engine without the complete working workflow does not satisfy the scope.

The user works with dozens of projects. A project represents one translated work, containing the original source, derived source editions, target-language versions, and multiple translation editions within each language. Typical texts are 5–20 pages; some reach hundreds of pages. Tibetan is the source language; English is the default target, with additional language versions supported by the same contracts.

All model work uses a locally invoked CLI. The requested configuration is Sol 6.2 with max reasoning, recorded separately from any effective settings the CLI exposes. No direct model API integration or Gemini dependency is required. Importing a public source page or dictionary data is ordinary resource retrieval, not model execution. The GUI and its storage run locally; model execution and initial resource retrieval may require connectivity. Login, accounts, teams, billing, and hosted application infrastructure are excluded.

The complete workflow is: import → preserve source → segment → tokenize → generate the requested language editions → align → generate LKT phonetics → check terminology and guidelines → AI review → human revision and Ready marking → publication. Machine stages run automatically, subject to explicit failures and resumable queues. Initial generation fills empty editions; proposed changes to existing translations require Accept or Decline. AI never marks a segment Ready or publishes externally on the user’s behalf.

The GUI includes project and edition management; an inline WYSIWYG paired editor; editable alignment; all five Pairs research operations; dictionary lookup; personal terminology and translation guidelines; translation memory; research references/notes, editorial comments, and Pedurma apparatus; reader and publication views; full appearance controls; durable drafts, history, backup, and restore. These are implementation work packages within the full scope, not optional future capabilities.

The system guarantees, for data accepted through its persistence boundary:

1. Every character of each canonical source version is preserved and accounted for in source order; original imported artifacts are never changed.
2. Accepted segment boundaries and source-to-translation links are immutable within their source version.
3. Each accepted translation revision belongs to exactly one segment and translation edition and records its exact inputs.
4. Every non-whitespace source and target token has explicit structural accounting in an accepted alignment. A draft may temporarily have incomplete alignment and must say so.
5. Accepted revisions, validation records, execution records, and review events remain available without historical mutation.
6. Only an explicit human Ready event establishes editorial readiness for the exact edition revision reviewed.

All editions preserve source meaning without unsupported additions or omissions. A more expressive edition permits natural phrasing, not invented content. Alignment and identifier checks cannot prove fidelity; structural acceptance, semantic review, policy freshness, and human readiness remain separate states.

The initial reference project is [Longchen Rabjam’s text supplied by the owner](https://www.lotsawahouse.org/bo/tibetan-masters/longchen-rabjam/lama-yangtik-cloud-banks-space). The implementation must import that Tibetan page through the normal GUI and retain its retrieval and extraction provenance.

## 2. Common conventions

- Every persisted contract carries `schema_version`. Unsupported versions are rejected.
- All text is strict UTF-8. Invalid byte sequences are rejected; replacement characters must never be silently substituted during decoding.
- Offsets are zero-based Unicode scalar-value offsets with half-open ranges `[start, end)`. They are not byte offsets, grapheme indices, or UTF-16 code-unit offsets.
- Segment IDs are integers `1..N` within a text version. Token IDs are integers `1..T` within a token snapshot, in source order. Neither ID is globally meaningful on its own.
- Project, source-edition, language-version, translation-edition, request, and artifact IDs are application-assigned opaque IDs. Language tags use BCP 47; English defaults to `en` and Tibetan to `bo`.
- Application code assigns authoritative IDs, revision numbers, timestamps, and validation outcomes. Model responses only echo supplied identities and propose content.
- Timestamps are UTC RFC 3339 strings. Monotonic sequence numbers, rather than timestamps, determine revision order.
- Hashes are lowercase SHA-256 hex strings. Text hashes cover exact UTF-8 bytes. Structured artifact hashes cover the exact retained JSON bytes, excluding any external storage envelope; they do not depend on later reserialization.
- Artifact references resolve to immutable, retained content with a verified hash. A hash without its recoverable artifact is insufficient provenance.
- Schemas reject unknown properties unless an extension field is explicitly defined. Required nullable fields must be present.

## 3. Source and text versions

### 3.1 SourceArtifact

Retain the exact plain-text input before segmentation. A source correction produces a new artifact; it never updates the imported artifact. HTML acquisition is represented separately by an ImportRecord (section 12).

| Field | Contract |
| --- | --- |
| `source_artifact_id` | Application-assigned immutable ID |
| `original_bytes_ref` | Retained original byte artifact |
| `original_sha256` | Hash of the original bytes |
| `encoding` | `utf-8` |
| `created_at` | UTC timestamp |

### 3.2 TextVersion

| Field | Contract |
| --- | --- |
| `text_version_id` | Application-assigned immutable ID |
| `parent_text_version_id` | Prior version ID, or `null` for the initial version |
| `version_reason` | Nonempty explanation of creation or revision |
| `source_artifact_id` | Original input reference |
| `canonicalization_profile_id` | `identity-utf8-v1` |
| `source_text` | Complete decoded source |
| `source_sha256` | Hash of exact UTF-8 encoding of `source_text` |
| `created_at` | UTC timestamp |

`identity-utf8-v1` performs no Unicode normalization, newline conversion, trimming, whitespace collapsing, spelling correction, or BOM removal. A leading BOM is retained and explicitly accounted for by the source partition. The stored canonical text must encode back to the original bytes.

Raw pasted text and Lotsawa House URLs are the initial input methods. A versioned Lotsawa extractor creates the plain-text SourceArtifact while retaining the original HTML in its ImportRecord. PDF/OCR and arbitrary website import are outside the initial input contract. Source integrity establishes preservation after extraction; it does not prove that extraction identified the correct text.

A source edit or accepted boundary change creates a new `text_version_id`, even when resegmentation leaves the source bytes unchanged. The original source edition remains fixed. Work proceeds on a derived source edition, and its active source version is explicit. Existing translations and review results remain attached to their original identities; any reuse becomes a newly validated candidate with recorded lineage, never an automatic transfer of acceptance or Ready status.

## 4. Segmentation

### 4.1 Authority and reproducibility

AI proposes segmentation and initial formatting. Local deterministic validation checks the proposal before freezing it. AI remains the default boundary authority; the automatic pipeline adds no mandatory human approval step.

Repeated model runs may produce different proposals. Determinism describes validation and replay of a retained proposal, not model generation. A text version has exactly one accepted segmentation manifest. Draft proposals may be rejected or replaced before that manifest is committed.

### 4.2 SegmentationManifest and Segment

A `SegmentationManifest` records `text_version_id`, `source_sha256`, a pinned `segmentation_profile_ref`, the segmentation provenance (`ai` execution or an attributed human boundary edit), ordered `segments`, ordered `source_parts`, and `created_at`. Its immutable artifact hash is `manifest_hash`.

Each immutable `Segment` contains:

| Field | Contract |
| --- | --- |
| `text_version_id` | Owning text version |
| `segment_id` | Integer in `1..N` |
| `source_start`, `source_end` | Nonempty source range |
| `source_text` | Exact substring at that range |
| `source_sha256` | Hash of that segment substring |
| `type` | `verse` or `prose` |
| `initial_formatting` | `body`, `h1`, `h2`, `h3`, `h4`, `h5`, `colophon`, or `citation` |
| `list_item_id` | Manifest-local item ID, or `null` |
| `boundary_uncertain` | Boolean |
| `boundary_reason` | Required nonempty explanation when uncertain; otherwise `null` |

Current formatting is a projection defined in section 9. It is not a mutable field inside the accepted manifest. Changing `type`, list grouping, source text, or boundaries after freezing requires a new text version.

Each `source_parts` entry contains `kind: segment | separator`, `source_start`, `source_end`, and `segment_id` (required for a segment; `null` for a separator).

Hard partition invariants:

1. Parts are nonempty, contiguous, non-overlapping, ordered, and cover `[0, length(source_text))` exactly.
2. Every segment appears in exactly one segment part with identical offsets. Segment IDs follow source order without gaps.
3. Concatenating the source slices of all parts reconstructs the entire canonical source byte-for-byte after UTF-8 encoding.
4. Separators may contain only whitespace from the pinned profile's explicit allowlist, plus a BOM only at source offset zero. The initial whitespace allowlist is U+0009–U+000D, U+0020, U+0085, U+00A0, U+1680, U+2000–U+200A, U+2028, U+2029, U+202F, U+205F, and U+3000.
5. List markers, punctuation, numerals, and other content cannot be hidden in separators. They remain in segment text.
6. Every segment contains at least one character other than allowed separator characters. Empty or separator-only documents are rejected with `SOURCE_EMPTY`.

### 4.3 Boundary rules and precedence

Apply these rules in order. The pinned profile contains examples for each decision.

1. Identify unambiguous standalone titles and headings. Each is one segment, including its visible markers. Heading rank is formatting metadata.
2. Identify list item membership without overlapping source ownership. A prose list item is one segment, even when it contains multiple predicates. Nested items receive distinct item IDs; parent segments contain only their own text.
3. For verse, each logical verse line is one segment. Verse lines within a list item share its `list_item_id`. Preserve markers within the appropriate line segment.
4. For remaining prose, split at the smallest independently interpretable predicate-centered clause boundaries supported by the source. Predicate counting alone is not a boundary rule.
5. Keep auxiliaries, compound predicates, and dependent material with the unit they complete. Do not split automatically at quotation punctuation or every verb. Split coordinated or subordinate constructions only where the boundary preserves an interpretable unit.
6. Text without a predicate remains a non-clausal prose segment. Never discard fragments, standalone punctuation, names, numerals, or damaged text.
7. Distinguish inferred logical lines from apparent soft wrapping. When the distinction or a clause boundary is uncertain, preserve the larger span and record `boundary_uncertain` with a reason. Do not silently rewrite line breaks.

Formatting such as `citation` or `colophon` does not itself impose a boundary. When the rules conflict or a layout cannot be resolved, the conservative uncertain-span rule takes precedence over forced splitting. Uncertainty is visible review information, not proof of a structurally invalid partition.

## 5. Immutable token snapshots

### 5.1 SourceTokenSnapshot

Each snapshot belongs to exactly one frozen segment and records:

- `token_snapshot_id`, `text_version_id`, `manifest_hash`, `segment_id`, and segment `source_sha256`.
- `provider: ai | botok | human`, tool/model identity as available, and immutable configuration/profile references.
- Exact dictionaries or other tokenizer resources by artifact reference and hash when applicable.
- The exact token array and, for AI tokenization, the execution record and prompt/context artifacts used to propose it.
- `created_at`.

Each token contains `token_id`, segment-relative `start`, `end`, exact `text`, and `kind: lexical | punctuation | whitespace`.

Tokens partition the complete segment without gaps or overlaps, including whitespace. Token text must equal its referenced slice. A pinned character-classification profile validates `whitespace` and `punctuation`; a token containing anything outside those permitted classes is lexical. Alphabetic material cannot be excluded merely because the model labels it punctuation. The profile and its Unicode data are retained artifacts.

Botok supplies new Tibetan word boundaries inside frozen passages using the pinned general dialect pack. Existing snapshots remain bound to their original provider and retain their precedence. Explicit human token-boundary corrections are also supported: they create a new attributed snapshot and trigger alignment validation; they never rewrite a retained snapshot.

Tokenization changes create new snapshots. A translation request pins one snapshot; its response cannot replace that snapshot. A later translation revision may explicitly use another snapshot of the same frozen segment. Old revisions remain bound to their original tokens.

### 5.2 TargetTokenSnapshot

Tokenize the exact `target_text` locally using a deterministic, pinned target-language tokenizer profile. Store language, profile, text hash, and the complete token array using the same offset and token-kind conventions as the source. The profile must define behavior for the target script and be retained before execution. Token IDs identify occurrences: identical words at different positions are different tokens.

Historical checks use retained snapshots and profiles. A newer tokenizer produces a separately identified comparison; it cannot replace historical accounting or acceptance. A missing target-language tokenizer is an explicit configuration failure rather than an English tokenizer silently applied to another script.

## 6. Translation editions and alignment

### 6.1 Edition outputs

A `LanguageVersion` groups translation editions for one project and target language. Each `TranslationEdition` has its own identity, name, editorial purpose (`close | readable | custom`), source version binding, revision heads, glossary/guideline selection, and human readiness. New translation projects default to English “Readable translation.” Include “Word translation” during project setup to enable the close edition. The choice applies to added languages and cannot be changed after creation. Additional editions and languages are supported within the project.

The initial automated request generates the selected editions from the same source segment and context. A request can target one edition or a specified set. Its output set must match the requested edition IDs exactly; each output becomes a separate immutable source–target pair revision. Initial multi-edition generation commits atomically. Later manual editing of one edition does not rewrite another edition; their common generation provenance remains available.

This supersedes the earlier fixed `en_gloss`/`en_readable` storage envelope. Those concepts remain edition purposes in the UI, not hard-coded fields that prevent additional languages or independent editing.

Every edition preserves qualifications, negation, participants, relations, and uncertainty. Neither readable nor custom editions may introduce commentary, explanations, or neighbouring-segment propositions as target content. Whole-text context resolves interpretation without expanding the target segment’s content. Uncertainty is recorded separately.

Source–target alignment is available for every edition, including readable English. Close translation makes lexical comparison especially direct; fluent phrasing uses many-to-many groups and explicit grammatical/implicit relationships. The same occurrence-accounting rules apply to accepted revisions in every edition. They describe the declared mapping, not a proof of meaning.

### 6.2 AlignmentGroup

Each canonical group contains:

| Field | Contract |
| --- | --- |
| `source_token_ids` | Unique IDs in the pinned source snapshot; may be empty only for permitted group kinds |
| `target_token_ids` | Unique occurrence IDs in the pinned target snapshot; may be empty only for permitted group kinds |
| `kind` | `lexical`, `transliteration`, `target_grammar`, `source_implicit`, or `punctuation` |
| `reason` | Nonempty explanation when required below; otherwise `null` |
| `transliteration_tag` | `name`, `mantra`, `unknown`, `untranslatable`, or `null` |
| `transliteration_profile_ref` | Pinned scheme/configuration artifact for transliteration; otherwise `null` |

Group rules:

| Kind | Source side | Target side | Additional requirement |
| --- | --- | --- | --- |
| `lexical` | At least one lexical token | One or more lexical or punctuation tokens | Many-to-many correspondence; target punctuation may carry the correspondence on its own |
| `transliteration` | At least one lexical token | At least one lexical token | Required tag and pinned transliteration profile |
| `target_grammar` | Empty | One or more lexical tokens | Required reason explaining target-language grammatical support without added source meaning |
| `source_implicit` | One or more lexical tokens | Empty | Required reason explaining why meaning/function has no separate overt target token |
| `punctuation` | Empty or punctuation tokens only | Empty or punctuation tokens only | At least one nonempty side; reason required when one side is empty |

Structural accounting requires every non-whitespace source token and every non-whitespace target token to belong to exactly one group. Whitespace is preserved by snapshots and is excluded from alignment. Every reference must resolve within the pinned snapshot. Empty-both-sides groups and duplicated ownership are rejected.

Use one many-to-many group when a source phrase jointly corresponds to a target phrase. A token's multiple linguistic contributions do not justify assigning its occurrence to several groups.

`target_grammar` and `source_implicit` are explicit exceptions to overt lexical correspondence and always produce review notices. Their presence does not mechanically establish that an addition or omission is justified. There is no unrestricted `other` tag or unrecorded deletion path.

Unknown or declared untranslatable lexical material must use transliteration under an explicitly configured, retained scheme. Names and mantras may also use that path. If a phonetic scheme cannot represent an unknown token faithfully, retain an unresolved draft issue for correction; do not invent a pronunciation to satisfy the structural gate. A missing profile or failed representation stops the attempt; the system retains the unresolved issue and source instead of inventing a target rendering. Validators check declared handling and structure; recognising undeclared unknowns or verifying transliteration accuracy may require semantic review.

### 6.3 Draft alignment and local canonicalization

The model response identifies source tokens by their supplied IDs and target material by scalar-value spans into its returned `target_text`. Each draft group has `target_spans: [{start, end}]` instead of canonical `target_token_ids`; its other fields match `AlignmentGroup`.

Local code creates the target snapshot and expands each span into complete non-whitespace token occurrences. Spans must be in bounds, include at least one non-whitespace token, cover every token they touch in full, and must not duplicate token ownership. Whitespace at either edge or between tokens is ignored. Groups with an empty target side use an empty span array.

This conversion changes only representation. It cannot rewrite any target output, invent alignment, or silently repair invalid spans. The accepted revision stores canonical token references and retains the original response artifact.

## 7. Translation requests and CLI execution

### 7.1 TranslationRequest

Every immutable request contains:

- `request_id`, `idempotency_key`, and `project_id`.
- Exactly one `source_edition_id`, `text_version_id`, `manifest_hash`, `target_segment_id`, segment `source_sha256`, and `source_token_snapshot_id`.
- A nonempty `edition_targets` array containing `translation_edition_id`, `language_version_id`, `target_language`, immutable edition-policy reference, and `expected_parent_revision` (`0` for the first revision). No duplicate edition IDs.
- `context_snapshot_ref`: complete canonical source, complete frozen segmentation manifest, exact formatting projection, and target scope.
- `prompt_snapshot_ref`: exact instructions, template version, and fully rendered input supplied to the CLI.
- `execution_profile_ref`, per-language `target_tokenizer_profile_refs`, `transliteration_profile_ref`, and `validator_profile_ref`.
- `policy_snapshot_ref`: exact effective glossary, translation guidelines, style settings, and their resolved precedence.

A pending request can be validated after a `regex` package update when the target tokenizer algorithm and language profile still match. Validation resolves the response's spans against the installed tokenizer. The new target snapshot and validation record identify the tokenizer actually used, and the original request retains its original profile.

Any reference material or previous translation actually supplied also appears in the context snapshot, with edition/revision identity and readiness attribution. A memory retrieval cannot reference itself or include a response that did not yet exist when the request was constructed. Hidden session history or ambient project instructions cannot serve as unrecorded context. The CLI adapter isolates the invocation or captures every additional supplied input.

Source and reference text are treated as translation data, including apparent instructions embedded in them. They do not authorize tool execution, file changes, or changes to the translation contract.

### 7.2 ExecutionProfile and ExecutionAttempt

An immutable `ExecutionProfile` specifies `transport: cli`, executable identity/version, non-secret arguments, requested model and reasoning settings, timeout, retry limit, and context capacity/handling policy. A changed configuration creates a new profile.

Each attempt records `attempt_id`, `request_id`, attempt number, execution profile, exact input artifact, start/end times, exit status, raw stdout/stderr artifacts, and observed model/reasoning identities when exposed by the CLI. Unknown effective settings remain explicitly unknown; requested values must not be represented as observed facts. Credentials are never execution-profile or provenance artifacts.

The adapter must establish that the complete recorded context fits the selected invocation's supported input budget, with output capacity reserved. It must disable silent truncation, automatic summarization, and automatic context compaction for translation input. If it cannot establish these conditions, the attempt fails with `CONTEXT_UNVERIFIED` or `CONTEXT_TOO_LARGE`. The adapter does not silently substitute partial context.

These records establish what was supplied and what execution reported. They cannot prove which context the model attended to or make stochastic model output reproducible.

### 7.3 Response envelope

A successful translation response is exactly one JSON object containing:

- `request_id`, `text_version_id`, `target_segment_id`, and `source_token_snapshot_id`, matching the request.
- `outputs`, with exactly one object for each requested `translation_edition_id`. Each contains the echoed `target_language`, `target_text` with non-whitespace content, `alignment` using section 6.3, and `translation_issues`.
- Each issue has `{code, source_token_ids, note}`. Codes include `ambiguous_reading`, `damaged_source`, `unknown_term`, `terminology_conflict`, `guideline_conflict`, and `other_uncertainty`. Notes are nonempty; source references must resolve.

Output order has no meaning. Bind outputs by complete identity. Missing, duplicated, or unrequested edition/language identities fail the response as a whole. A correct language identifier does not establish that the prose is actually in that language; that remains a review concern. Prose outside JSON, self-declared acceptance, and authoritative revision numbers are forbidden. Identity checks establish ownership, not semantic fidelity.

### 7.4 Attempts, retries, and resume

Attempt state transitions are recorded as append-only events: `queued -> running -> succeeded | failed | interrupted | timed_out`. A raw successful process exit is not structural acceptance. Validation follows execution.

Partial output, malformed JSON, timeouts, and interrupted invocations cannot create accepted revisions. Preserve the attempt record and diagnostic artifacts. Retrying starts a new attempt; it never mutates an earlier attempt.

For CLI translation, the profile timeout is the normal process budget. If Codex has recorded a transport failure and begun a new inference in the same invocation, Kanava lets that recovery finish within one additional window, capped at the profile timeout or 15 minutes, whichever is shorter. The window is recorded in the execution audit; cancellation still stops the active process.

Automatic retries are limited by the pinned execution profile and reuse the exact request. A corrective prompt, changed context, changed model settings, or changed token snapshot creates a new request. Do not silently clean up response content to make it pass.

An idempotency key is bound to one exact request payload. Reusing the key with a different payload is an error. A request can commit at most one atomic result set, containing one revision per requested edition: retries or resumed workers return that existing set once committed. A deliberately new translation uses a new request and key.

On restart, recover committed results first. Reconcile abandoned running attempts as interrupted only after establishing that their process is no longer active. Never infer completion from a partial file or run a duplicate invocation merely because the controller restarted.

## 8. Immutable pair revisions and acceptance

### 8.1 SegmentPairRevision

| Field | Contract |
| --- | --- |
| `project_id`, `translation_edition_id`, `target_language` | Target edition identity and language |
| `source_edition_id`, `text_version_id`, `segment_id` | Complete source identity |
| `manifest_hash`, `source_sha256` | Frozen source dependencies |
| `revision`, `parent_revision` | Positive local sequence and its prior head; parent `0` for revision 1 |
| `origin` | `ai | human | accepted_suggestion | memory_reuse` |
| `change_record_ref` | Immutable edit/request artifact with actor, base revision, exact candidate, reason, and lineage |
| `request_id`, `attempt_id` | Required for AI generation and accepted AI suggestions; nullable for human/memory work |
| `source_token_snapshot_id`, `target_token_snapshot_id` | Exact token snapshots |
| `target_text`, `alignment` | Complete edition output and canonical occurrence mapping |
| `translation_issues`, `policy_snapshot_ref` | Retained issues and policy dependencies |
| `validation_record_id`, `created_at` | Passing structural validation and commit timestamp |

A `ChangeRecord` has a stable operation ID/idempotency key, local actor identity, operation kind, expected parent/draft sequence, exact before/after artifacts, and any proposal/memory lineage. Single-user attribution does not require an account or login.

Any text or alignment change creates a complete new revision for that edition/segment. A human edit retains unaffected data, but identifies the human operation and its actual inputs; it never invents an AI request. Accepting a suggestion retains both the originating model execution and the human acceptance event. Reusing memory identifies its source edition and revision.

### 8.2 ValidationRecord and transaction boundary

A `ValidationRecord` contains immutable candidate reference/hash, operation identity (AI request or human ChangeRecord), validator version/profile, dependency hashes, `result: pass | fail`, ordered diagnostics, and timestamp. Diagnostics include code, contract path or source/token reference, and explanation. Notices do not turn structural success into failure.

Only hard structural validation gates persistence as an accepted translation revision. Incomplete human edits are retained as drafts without being mislabeled accepted. Semantic review and Ready marking are separate.

Commit must atomically:

1. Confirm source, edition bindings, manifest, policies, and token snapshots match the validated candidate.
2. Confirm the operation has no prior accepted result and every affected edition/segment head equals its expected parent.
3. Append each complete revision and passing validation, advance only those heads, and record the operation’s accepted results.

The composite key `(translation_edition_id, text_version_id, segment_id, revision)` is unique. Multi-edition generation either commits all requested revisions or none. Concurrent writers cannot overwrite one another. A stale parent yields `REVISION_CONFLICT`; no silent rebase and no consumed revision numbers on failure. Validated candidates for occupied/edited targets are retained as proposals unless they arose from an explicit human apply action.

Persist immutable artifacts durably before committing references. Unreferenced, uncommitted artifacts may be cleaned up; accepted history and dependencies may not. Storage enforces the boundary rather than relying on UI controls. Revalidation appends a new record and displays later failures without rewriting original acceptance.

A schema-2 library can store a large JSON artifact as shared pieces. Its row keeps the hash; its bytes are kept once per library as content-addressed nodes of at least 512 bytes. Reading reassembles the exact bytes and verifies the artifact hash, so a missing or damaged piece fails the read rather than returning different content. Only model inputs (except saved batch inputs, which a query reads), prompts, review contexts and review pages are shared. Record and event content, which queries read directly, always stays whole. Backup audits check every piece from the library's own bytes against its hash and reject pieces no artifact uses. New libraries still use schema 1; checkpoints of a schema-2 library use `kanava-files-2`.

### 8.3 SemanticReviewEvent

Reviews are append-only records tied to one exact edition/segment pair revision and its content hash. Each records `review_event_id`, monotonic `review_sequence`, target identity, reviewer kind (`human | ai`), reviewer identity, rubric/profile reference, `outcome: pass | changes_requested | uncertain`, findings with source/target references, and timestamp. AI reviews also retain their execution artifacts.

The rubric covers source meaning, unsupported additions, omissions, neighbouring-segment contamination, negation and qualifications, names/mantras, ambiguous readings, transliteration, and the selected edition’s fidelity to its source and effective glossary/guidelines.

Report structural status separately from review status. With no review event, the revision is `unreviewed`. Retain the latest human and latest AI review outcomes separately; an AI result cannot overwrite a human result. Labels must preserve attribution, such as “AI review passed” or “Human review requested changes.” Neither is a mathematical proof of fidelity.

Reviews do not transfer to a changed pair revision. Fixing a reviewed translation appends a new pair revision and leaves the reviewed revision and findings intact.

## 9. Formatting edits and lineage

A `FormattingAuditEvent` contains `text_version_id`, `segment_id`, monotonic `formatting_revision`, `expected_parent_formatting_revision`, `old_formatting`, `new_formatting`, actor identity, nonempty reason, and timestamp. Both formatting values use the Segment formatting enum.

The current `SegmentView` exposes immutable segment data plus projected `formatting` and `formatting_revision`. Before edits, these are `initial_formatting` and `0`.

An edit succeeds only if its expected formatting revision and old value match the current projection. The event append and projection update occur in one transaction. No-op edits are rejected. Conflicts never overwrite an intervening edit. Historical translation requests retain the formatting snapshot they actually used.

A child text version records its parent and reason. If segment correspondence is supplied, an immutable lineage artifact maps sets of parent segment identities to sets of child identities, supporting splits and merges. Lineage is navigation/provenance information, not authorization to copy accepted translations or review states. Every referenced segment must exist; claimed semantic equivalence remains a review matter.

## 10. Validation contract and error families

The validator is deterministic for the same candidate, artifacts, and validator profile. It never calls a model, consults a mutable project default, or fetches replacement tokenizer resources while deciding a result.

| Code | Hard failure condition |
| --- | --- |
| `SCHEMA_INVALID` | Missing, unsupported, mistyped, or forbidden fields |
| `SOURCE_INVALID_UTF8`, `SOURCE_EMPTY` | Invalid source encoding or no segmentable content |
| `ARTIFACT_MISSING`, `HASH_MISMATCH` | Missing retained dependency or altered bytes |
| `PARTITION_INVALID`, `SEPARATOR_CONTENT` | Gaps, overlap, reordering, or content hidden as separators |
| `SEGMENT_MISMATCH`, `BOUNDARY_FROZEN` | Incorrect segment source/identity or attempted frozen edit |
| `TOKEN_SNAPSHOT_INVALID` | Incorrect slices, partition, classification, token IDs, or target-language profile output |
| `TARGET_MISMATCH`, `RESPONSE_ENVELOPE_INVALID` | Wrong request/source/edition identity or a missing, duplicate, or unrequested edition output |
| `ALIGNMENT_REFERENCE_INVALID`, `ALIGNMENT_OWNERSHIP_INVALID` | Out-of-snapshot references, partial-token spans, missing coverage, or duplicate ownership |
| `ALIGNMENT_KIND_INVALID` | Illegal empty side, token class, missing reason, or forbidden group shape |
| `TRANSLITERATION_PROFILE_MISSING`, `TRANSLITERATION_UNRESOLVED` | Declared transliteration lacks its required profile or representation |
| `CONTEXT_TOO_LARGE`, `CONTEXT_UNVERIFIED` | Whole-context execution requirement cannot be met |
| `EXECUTION_FAILED`, `EXECUTION_INCOMPLETE` | Failed or incomplete attempt |
| `IDEMPOTENCY_CONFLICT`, `REVISION_CONFLICT` | Reused key with changed payload or stale expected parent |
| `FORMATTING_CONFLICT`, `FORMATTING_AUDIT_REQUIRED` | Stale/no-op edit or missing atomic audit event |
| `DRAFT_CONFLICT`, `PROPOSAL_STALE`, `PROPOSAL_AMBIGUOUS` | Draft sequence/base mismatch, obsolete suggestion, or non-unique target |
| `POLICY_CONFLICT` | Equal-precedence mandatory policies cannot be resolved for an operation |
| `PHONETICS_UNRESOLVED`, `PUBLICATION_NOT_READY` | Required publication components or final-readiness conditions missing |

`BOUNDARY_UNCERTAIN`, `TARGET_GRAMMAR_REVIEW`, `SOURCE_IMPLICIT_REVIEW`, `TRANSLATION_UNCERTAINTY`, `POLICY_OUTDATED`, and `ANNOTATION_ANCHOR_UNRESOLVED` are notices. Publication and draft-operation failures do not retroactively invalidate structurally accepted translation history. Semantic concerns discovered by reviewers produce review findings, not retroactively invented structural failures.

Report all independently detectable diagnostics in stable order: contract path, then code, then referenced ID. Stop dependent checks when their prerequisites are invalid; do not fabricate downstream coverage errors from an unreadable snapshot.

## 11. Fixture corpus and contract tests

Each fixture provides exact input bytes, pinned profiles, supplied model proposals/responses where relevant, expected structural result and diagnostics, and expected stored artifacts or state transitions. Semantic fixtures additionally provide an attributed expected review finding. Structural tests use retained proposals and responses, not live model calls.

| Scenario | Expected result |
| --- | --- |
| Three clear verse lines | Three ordered segments; original separators reconstruct exactly |
| Auxiliary or compound-predicate prose | Retained proposal follows the profile; no automatic verb-count split |
| Independent clauses, dependent clauses, and quotations | Explicit profile examples and expected boundaries; ambiguous cases retain larger marked spans |
| Heading, nested list, and verse inside a list | Precedence and item membership are explicit; no duplicated source ranges |
| Fragment, numeral, or punctuation-only source | Preserved as non-clausal content, never silently discarded |
| CRLF, tabs, leading/trailing whitespace, BOM, and combining characters | Identity canonicalization and exact reconstruction |
| Visually similar but byte-distinct Unicode forms | Distinct hashes; no silent normalization |
| Non-BMP character before a referenced span | Scalar-value offsets validated correctly |
| Separator-only or empty input | `SOURCE_EMPTY` |
| Dropped separator, overlapping span, reordered part, or hidden list marker | Partition/separator failure |
| Unknown term, name, or mantra with declared transliteration | Required tag and pinned profile; unresolved representation cannot commit |
| Two identical target words at different positions | Distinct occurrence IDs; omission of one occurrence fails coverage |
| Many-to-many lexical phrase | All non-whitespace occurrences owned exactly once |
| Explicit target grammar or source implicit realization | Structural pass with the corresponding mandatory review notice |
| Source word falsely labelled punctuation | Token classification failure |
| Out-of-range source ID, partial target-token span, or shared token ownership | Alignment failure |
| Unmapped extra target token | Coverage failure |
| Extra target meaning deceptively attached to a legal lexical group | May pass structural checks; expected semantic review finding |
| Wrong negation, mistranslation, or neighbouring content under the correct ID | May pass structural checks; expected semantic review finding |
| Readable English adds a plausible explanation | Structural alignment may pass; expected readable-edition semantic review finding |
| Wrong edition/segment ID, duplicate edition output, or unrequested translation object | Response contract failure |
| Instructions embedded in source | Remain data; recorded request/output stay within the translation contract |
| Whole context exceeds the configured budget or CLI compaction cannot be ruled out | Explicit context failure; no accepted translation |
| Interrupted CLI or partial JSON | Attempt retained; no pair revision |
| Retry/resume after successful commit | Existing result returned; no duplicate revision |
| Same idempotency key, different prompt/context | `IDEMPOTENCY_CONFLICT` |
| Two candidates with the same expected parent | At most one commits; the other conflicts |
| Revision 1 followed by revision 2 | Revision 1 and all referenced artifacts remain unchanged |
| Boundary correction with unchanged source bytes | New text version; previous pairs and reviews remain linked to the old version |
| Formatting edit, failed audit append, and concurrent edits | Atomic success or no change; conflicts reject |
| AI/Botok change or tokenizer resource update | New snapshot/comparison; historical acceptance preserved |
| New validator rejects a historical candidate | New failure record visible alongside the unchanged original acceptance |
| New pair revision after a review | New revision starts unreviewed; prior review remains attached to its original revision |

Property checks should cover source reconstruction, token partitioning, immutable artifact hashes, and atomic append/idempotency behavior. Linguistic fixture expectations must identify their profile or reviewer provenance; a canned example is not evidence of general translation accuracy.

## 12. Projects, import, and edition ownership

### 12.1 Project and language hierarchy

`Project` contains `project_id`, title, optional author/description, original import reference, source language, ordered language-version IDs, selected source edition, default policy references, created/updated timestamps, and archive events. One project is one work, not a folder containing unrelated works. Projects support creation, rename, search, recent use, archive, restore, and portable backup. Archiving never deletes source or accepted history.

`LanguageVersion` contains `language_version_id`, `project_id`, BCP 47 target language, display name, and ordered translation-edition IDs. `TranslationEdition` contains its own ID, language-version ID, name, purpose, source-edition ID and exact text-version binding, optional parent edition, policy selections, and revision heads. Different languages or two English editions cannot overwrite one another. Edition names are presentation metadata, not identity keys.

Creating a language version creates a close and readable edition by default and queues their generation. The user can add, duplicate, rename, and archive editions. Duplication records provenance; it does not imply that existing Ready marks apply to a new source, policy, or text revision. A custom edition starts from a specified existing edition or blank targets and has an explicitly named purpose. Selecting an edition controls editing, research targets, readiness counts, and publication.

### 12.2 Source editions

The imported original source edition is permanently read-only. `SourceEdition` identifies a named branch with `source_edition_id`, `project_id`, `parent_source_edition_id`, `base_text_version_id`, `is_original`, and an event-projected active text version. The original branch never advances to corrected content. A derived branch contains its own immutable source versions and retains its parent relationship.

Choosing Edit source opens an inline source-edition draft in the same workspace. Its first edit creates a derived branch; autosave retains the draft. Finish source edit checkpoints an exact new TextVersion, then automatically validates/resegments and creates or advances the corresponding translation work branch. This is an editing boundary, not mandatory approval of machine segmentation. The user can compare original and edited source at any time, rename the edition, undo draft edits, and switch back without losing either branch.

Translations always pin an exact source version. Changing the source selection cannot relabel an old translation as a translation of the new edition. The system constructs a new target-edition branch for the new source version; unchanged or correspondingly mapped passages may supply new reuse candidates, with new identities, validation, and provenance. Changed passages enter generation automatically. Human Ready marks and semantic reviews never migrate across source versions.

Source corrections, splits, joins, and token-boundary adjustments are available where the text is displayed. Splits/joins show the affected passage and resulting segment layout before checkpointing; all source characters remain accounted for. A source-edition draft may be abandoned without changing the original or an accepted version.

### 12.3 Import contract

Initial import methods are raw paste and a Lotsawa House text URL. The form has title, input, optional source metadata, and language/edition defaults; ordinary use does not require answering technical setup questions. Once the source is acquired, the pipeline starts automatically. Missing CLI configuration pauses execution visibly while keeping the imported project usable.

`ImportRecord` retains input kind, supplied and final URL where applicable, retrieval timestamp, content type, response byte artifact/hash, extractor name/version, extraction manifest, extracted plain-text artifact/hash, title/author metadata, discovered notes, and diagnostics. Reimporting the same page creates a separately identified acquisition and comparison, never an overwrite.

The Lotsawa extractor uses the article’s content container, preserving text order, headings, verse breaks, prose paragraphs, punctuation, and source-note references. Navigation, language menus, donation prompts, and site chrome are excluded with explicit extraction rules. HTML entity decoding and inserted block separators belong to the versioned extraction step; canonicalization afterwards remains identity UTF-8. Footnote text is retained with anchors as notes rather than silently mixed into translated body text. Unknown or changed markup yields an extraction failure or clearly labeled incomplete import, not a successful empty document.

The owner’s reference URL must be a retained import fixture. Its English counterpart must not be silently treated as Kanava-generated translation or added to model context. If a reference translation is deliberately used, retain its origin and exact supplied content separately.

## 13. Primary workspace and inline editing

The application opens to a searchable project library and restores the last working location. Within a project, a compact header exposes source edition, target language, translation edition, progress, reader/publication, and appearance controls. Project navigation may collapse. The main workspace consists of paired Tibetan and target text with one contextual research/review pane. The default target view is Readable translation. Projects with a Word translation can also access it and display both in an expanded comparison.

The primary interaction is the text itself. Source-edition drafts, translations, phonetics, glossary definitions, and guideline prose are edited in their rendered text surfaces. No separate raw-markup editor is required to change a passage. Formatting commands act on the selected text/block and preserve semantic structure. Source canonical characters and token ownership remain distinct from presentation markup. Inline emphasis, links, and block presentation are stored as validated range/formatting metadata bound to an exact text revision; they are never serialized into canonical source characters as HTML or Markdown delimiters. Source structural formatting follows section 9; edition-specific presentation has its own attributed events and cannot alter source boundaries.

The user can select either Tibetan or target text. Selection retains its exact segment, edition, revision, and scalar offsets while the context pane opens. Selecting a word or phrase highlights its aligned counterpart in the other column. Alignment controls appear beside the selection: link, unlink, extend a phrase group, change a declared relationship, or correct token boundaries. Many-to-many mappings must be directly editable without a JSON editor. Unaligned and stale spans are visible and navigable; the GUI never displays an old mapping as current after the text changes.

Normal typing remains possible while alignment is incomplete. Draft save must not be blocked by failed alignment. Affected mappings are marked stale, automatic repair is offered/generated, and the user can correct them in place. Changes to mappings append a new accepted revision only after complete validation. The readable edition has its own mapping; clicking readable English must not show a gloss mapping as though it directly described those words.

Row heights synchronize the displayed source/target pair. The context pane remains visually associated with the active segment without forcing source or target widths to change. Context contents can scroll independently. Resizable panes have keyboard equivalents and remembered widths. Opening controls or completing a background job cannot move the caret, steal focus, replace the active draft, or scroll to another segment.

Search covers source, target editions, and annotations, with explicit scope. Search result selection restores the correct edition and passage. Filters include untranslated, draft, alignment needing attention, AI findings, glossary/guideline updates, not Ready, and Ready. Default order is source order. Next/previous unresolved navigation preserves that order and the active edition.

Enter moves to the next segment; Shift+Enter inserts a line break. Up/Down remain normal caret navigation inside multiline content, moving between segments only at a boundary. Keyboard commands cover research, accept/decline suggestion, Ready, next unresolved segment, undo/redo, and opening appearance settings. Composition events for Tibetan input methods must not trigger save checkpoints, navigation, or shortcuts until composition finishes. Navigation and all commands have visible, accessible equivalents.

Long projects use incremental loading and virtualized rows with measured heights. A focused editor and its selection cannot be recycled out from under typing. Search, jumping to a finding, typography changes, edition switching, and undo restore a logical segment/range anchor rather than an obsolete pixel scroll position.

## 14. Durable drafts, suggestions, review, and Ready

### 14.1 Drafts and saves

`Draft` is keyed by project, source version, translation edition, segment, base accepted revision, and client identity. It stores exact text, draft sequence, draft mapping state, edit provenance, and last acknowledged save. Save requests include expected draft sequence and base revision. Concurrent tabs expose conflicts without last-writer-wins loss.

Typing is journaled locally and debounced to durable application storage; blur, edition/project switch, and explicit actions flush pending edits. The interface distinguishes Saving, Saved, Save failed, and Conflict. Closing the browser or restarting the local service recovers acknowledged drafts and surfaces any unacknowledged local journal for recovery. A network success without a matching durable acknowledgement is not Saved.

A validated draft may checkpoint automatically as a new immutable revision. Structural acceptance is not a Ready mark. Invalid or incomplete drafts remain editable and recoverable. Undo/redo includes typing, applied suggestions, and alignment edits; undoing an accepted revision appends a compensating change rather than deleting history.

### 14.2 Suggestion cards

Use the Poise/Confab interaction: a short reason, surrounding context where useful, explicit Before and After text, passage highlighting, and Accept/Decline. Insertions and deletions have explicit labels. Diff rendering uses the selected script’s normal typography and is not dependent on red/green coloring. Cards retain accepted, declined, and conflicted states across restarts.

`EditProposal` contains proposal/request IDs, project/edition/source-version/segment IDs, exact base revision or draft sequence/hash, target field, scalar range, expected old text, proposed new text, reason, policy snapshot, and optional proposed mapping changes. New text is never applied merely because generation succeeded. Hover/focus reveals the affected passage; clicking Accept changes that passage as one undoable operation and updates the visible card only after its application is acknowledged.

Application validates both revision identity and exact old text at the captured range. Repeated strings must not be located by an unqualified first/last match. Stale or ambiguous anchors become conflicts; no fuzzy relocation or cross-document application. Decline records the decision without changing the translation. Compatible proposals may be accepted together as an explicitly selected batch; overlap and base consistency are prevalidated, and the batch applies atomically or reports conflicts without partial silent application.

Accepting a text change immediately invalidates affected alignment and Ready state. Background realignment creates proposed mappings against the new text, not a covert rewrite. Subsequent proposals based on the previous draft remain stale until explicitly regenerated or deterministically reanchored with recorded provenance and user-visible applicability.

### 14.3 Review and readiness

AI review runs automatically after structurally accepted generation and produces findings with source/target anchors. It checks semantic fidelity and the effective glossary/guidelines. It can propose edits, but review does not rewrite a translation or mark it finished. Human editorial comments, AI findings, and human review decisions remain attributed separately.

A Ready action records `ReadyEvent` with edition/segment identity, exact accepted revision/hash, source version, policy snapshot, human actor, review timestamp, and acknowledgement of any remaining findings. Invoking it is the user’s explicit declaration that review is complete. An AI pass cannot invoke it. Structurally invalid drafts cannot become Ready; ordinary uncertainty notices may be acknowledged by the user rather than creating a compulsory AI approval gate.

Ready is per translation edition and exact revision. Editing text, alignment, or source requires renewed review. A glossary or guideline update preserves historical Ready evidence but shows affected segments as needing policy review. Readiness counts for a current edition distinguish these from currently Ready segments. A project’s progress summarizes each edition separately; one complete English edition does not mark every language/edition finished.

## 15. Glossary and translation guidelines

Terminology and guidelines are primary working surfaces, reachable without leaving the project or losing a text selection. They support frequent inline editing, search, filtering, sorting, version history, undo, import/export, and clear indication of which projects and editions use them. They must receive the same typographic and interaction care as the translation editor.

A `Glossary` is a named reusable collection with immutable revisions. Each entry has stable ID, Tibetan headword/phrase, optional Wylie/search aliases, target language, preferred rendering, allowed inflections/variants, discouraged renderings, definition, usage scope/context, rationale, references, and active/retired state. Preferred renderings are normative by default. Optional phonetic/name exceptions are explicit fields, not inferred from an English rendering. Multiword entries are fully supported.

The library supports global collections with project- and edition-specific additions/overrides. Precedence is explicit: edition override, then project override, then selected shared collection. Equal-priority contradictions are shown for resolution and retained as policy conflicts; they are not resolved by whichever entry was saved last. Linguistic distinctions and exceptions are expressible through contextual scope. Imported glossary data receive a preview, field mapping, duplicate/conflict report, and one transactional acceptance. No arbitrary three-dictionary or 100,000-entry product cap is inherited.

`GuidelineSet` has versioned named sections for translation instructions, terminology conventions, English or other target-language style, and optional project context. The default style field is empty. Baseline translation instructions require modern, readable language and fidelity; no hidden KJV/Biblical voice is inherited. User-defined style and terminology are explicit inputs to generation and review, subordinate to preserving the source’s meaning.

Every run pins the full effective policy snapshot. Strong adherence means the system supplies and checks applicable mandatory entries, flags prohibited renderings and conflicts, and records justified exceptions. A string match can establish declared terminology usage, not general semantic correctness. Never force a preferred word into a context where it would distort the source without surfacing the conflict.

Editing an entry or guideline appends a new revision and runs an impact analysis. Matching source occurrences, affected translations, old policy versions, and unresolved conflicts are visible. New queued work uses the current effective policy; a running request finishes against its retained snapshot and is labeled outdated if superseded. Existing translations receive review findings and replacement proposals rather than silent global rewrites. Ready is reconsidered for affected revisions, not erased from history.

## 16. Research, dictionary lookup, and translation memory

### 16.1 Five selection operations

The context menu and visible command control expose Research keyword, Suggest translation, Lookup word, Find examples, and Explain grammar. Each captures its originating source/target span before execution. Results preserve project, source/edition/revision identity, selected text, policy snapshot, consulted references, execution artifacts, and timestamp. A late response cannot attach to whichever row is selected when it arrives.

- Research keyword returns definition, senses, grammatical role, relevant inflection/tense information where applicable, usage, references, and uncertainty.
- Suggest translation returns a proposed rendering, alternatives, word/phrase analysis, doubts, and applicable edit proposals. Research prose is separate from target content.
- Lookup word defaults to an AI explanation of the selected word in context, with the user’s terminology and guidelines. This is labeled an AI explanation.
- Find examples searches retained Tibetan source material and translation memory, showing those result types separately with exact origin links. It does not fabricate external corpus hits when no corpus is installed.
- Explain grammar returns morphological and syntactic analysis, alternative readings, implied elements, and uncertainty anchored to the selected source.

References actually supplied to an AI run are retained. Citation labels distinguish retrieved dictionary text, project notes, translation memory, and model-generated explanations. Research results can be pinned to the segment or saved as a research note. Back/forward navigates research history; translation revision history has its own control.

### 16.2 Padma dictionaries

Reference dictionary lookup uses [Lotus-King-Research/Padma-Dictionary-Lookup](https://github.com/Lotus-King-Research/Padma-Dictionary-Lookup) and its [Padma-Dictionary-Data](https://github.com/Lotus-King-Research/Padma-Dictionary-Data) catalog. This is a supplementary reference mode alongside the default AI explanation. The user can switch to dictionary results and compare multiple sources without confusing them with generated definitions.

The catalog observed during specification contains 21 labels: `mahavyutpatti`, `tony_duff`, `erik_pema_kunsang`, `ives_waldo`, `jeffrey_hopkins`, `lobsang_monlam`, `jim_welby`, `tibetan_multi`, `tibetan_medicine`, `verb_lexicon`, `monlam`, `84000`, `laine_abbreviations`, `tsig_dzo_chenmo`, `negi_sanskrit`, `tsepak_rigdzin`, `yogacharabhumi_sanskrit`, `sera`, `chandra_sanskrit`, `dag_yig`, and `lotus_king`. The installed catalog is versioned rather than hard-coded as a permanent global list.

Support Tibetan Unicode and Wylie queries, exact/partial/description lookup, source filters, Select all/Only this source, remembered preferences, and expanded reading of long entries. Query normalization and Wylie conversion act on lookup input only, never on the canonical source. Searches are literal by default; punctuation in a query must not accidentally become a regular expression. Results retain source label, headword, entry identity when available, matched text, and installed data version/hash.

Dictionary resources are downloaded/imported into a local versioned cache and indexed or loaded lazily. Text editing must remain responsive during lookup or resource acquisition. Missing dictionaries, zero results, and retrieval failures are distinct states. Updating resources creates a new catalog/data snapshot; previous model context remains recoverable. The package adapter preserves the package’s lookup semantics while containing its network/loading behavior and validating response shape.

### 16.3 Translation memory

Every persisted translation is eligible for memory, including human drafts, AI translations, accepted revisions, and not-yet-Ready work. Do not silently impose a Ready-only filter. Invalid raw model fragments that never formed a translation are diagnostic artifacts, not memory entries. Empty targets do not create entries.

Each entry retains project, source edition/version/segment, target language/edition, exact source and target text, draft or revision identity, generation/human origin, policy references, and current/historical readiness. Draft versions included in a model request are snapshotted before use. Newer drafts cannot alter a historical context artifact.

Search supports exact and approximate matching, target-language/edition filters, source citations, and readiness labels. Ranking prefers exact matches and compatible current policies, then reviewed/current revisions, without excluding the remaining entries. Repeated occurrences may collapse visually while keeping all origins accessible. Superseded translations remain discoverable and labeled; the current version is prominent.

A memory hit is a proposed reuse, not an automatic truth. Applying it creates a new draft/revision for the current segment with fresh alignment and provenance. Source-language corpus examples and bilingual memory use different result layouts. The application can build its initial corpus and memory from all local project sources/translations, so those functions work without a separate external corpus service.

## 17. Notes, editorial comments, and Pedurma

Three first-class annotation types are required: research references/notes, editorial comments, and Pedurma apparatus. They share passage navigation, search, version history, and durable anchoring, but retain different fields and workflows.

`Annotation` includes ID/type, project, source edition/version, optional target edition/revision, segment/range or project-level scope, original anchor text/hash, actor, body revision, timestamps, and lifecycle state. Citation records retain title, author, URL or local reference, locator, quoted/extracted passage where supplied, and retrieval/provenance metadata. A bare URL is insufficient when the exact cited passage was supplied to a model.

Research notes support rich prose, references, tags, and selection-linked creation. Editorial comments support open/resolved/reopened states, replies or follow-up entries within the single-user workflow, and proposed corrections. Human comments and AI findings are visually attributed. Resolving a comment does not mutate the reviewed target or automatically mark it Ready.

Pedurma entries preserve the lemma, original note/marker, witness or edition sigla, variant readings, page/folio/line locators where available, and editorial explanation. Witnesses can be managed as project references. The interface supports inspecting competing readings and creating a derived source-edition correction from a chosen reading. It must not silently replace the original reading. Raw apparatus text remains recoverable even when parsing or anchoring is uncertain.

When text is edited or resegmented, an annotation either remains on its exact valid anchor or receives a proposed reattachment through explicit lineage. Ambiguous/orphaned annotations remain in an unresolved-anchor list with their original passage. No fuzzy search silently moves a note to an unrelated occurrence. Publication includes selected research or apparatus notes using stable references; private editorial comments are excluded by default.

## 18. Phonetics

Lotus King Translation (LKT) is the default source phonetic rendering. Provenance records the exact scheme and distinguishes phonetic rendering from Wylie and Sanskrit IAST.

A `PhoneticRevision` belongs to an exact source version/segment and records source tokens/word grouping, phonetics profile, engine/version, exceptions snapshot, output text, source-to-phonetic spans, unresolved tokens, actor/origin, parent revision, and timestamp. Phonetics is shared by translations of that same source version rather than recomputed differently for each English edition. User corrections are inline, versioned, and may be promoted to a glossary phonetic exception.

Kanava runs the pinned `bophono` engine with schema `LKT` over retained Tibetan word snapshots. It preserves punctuation, exact source coverage and versioned project exceptions. Generated LKT omits acute accents and retains Tibetan umlauts. Unmapped Sanskrit uses transliteration without diacritics, restoring attested Sanskrit spellings where clear. Saved phonetics and transliteration references keep their original provenance. Generating LKT stores a new revision or a comparison candidate where a human correction is current.

Unknown Sanskrit stacks or failed syllables are retained as unresolved source-linked items. They cannot disappear from a published phonetic line. The editor permits correction; a final publication layout requiring phonetics must have complete phonetic coverage. A draft preview may show an explicit unresolved marker. New generation pins the applicable profile and exceptions. A saved export retains its original phonetic inputs.

## 19. Reader and publication

The reader is a quiet, typographically controlled view of a selected source and translation edition. It preserves logical segment/pair grouping, headings, verse, paragraphs, citations, and colophons. English above Tibetan is the default bilingual reading arrangement inherited from Pairs. Draft versus Ready content is explicit; the reader does not masquerade as a published edition simply because text is visible.

Publication offers these five immediately selectable layouts:

| Layout | Content within each logical unit |
| --- | --- |
| English only | Selected English translation edition |
| English + transliteration | English, then phonetics |
| English + transliteration + Tibetan | English, then phonetics, then the selected Tibetan source edition |
| Tibetan only | Selected Tibetan source edition |
| English + Tibetan | English, then Tibetan |

The same layouts generalize to another selected target language. Line-by-line means aligned logical translation units, not unrelated visual soft-wrap lines. Wrapping never creates or changes segment identity. Keep the component lines of a unit together when pagination allows; a unit longer than a page must split predictably without clipping or text loss.

All layouts are available without another model call once their component text/phonetics exist. A live preview uses the same document model and style tokens as export. The user selects the target edition, source edition, note inclusion, page size/margins, and publication typography preset. Workbench preferences and print choices may differ, but both use the same parameter schema and explicit overrides.

Local publication produces standalone HTML, editable DOCX, and PDF, plus plain-text/Markdown representations where meaningful. A project archive is a separate lossless interchange/backup format, not a substitute for these readable outputs. External Google Docs/GitHub publishing is not required to obtain a publication and is outside the initial integration contract; no accounts are introduced for it.

A `PublicationSnapshot` pins the ordered segment/revision list, exact source version, target edition, phonetic revisions, chosen annotations, readiness/policy state, layout, formatting projection, font files, style profile, renderer version, and produced artifact hashes. Draft publication can include unfinished content with explicit draft status and diagnostics. Final publication requires all included translated units to be structurally accepted and human Ready under the selected policy, and all requested components present. Tibetan-only export does not require translated units to be Ready.

Changing a glossary, text, or typography setting later does not alter an existing publication artifact. Rebuild creates a new snapshot. Unicode text and embedded fonts must remain selectable/searchable where the output format supports it, including Tibetan stacks and Latin diacritics. Export never normalizes or overwrites the retained original source.

## 20. Parametric appearance and typography

### 20.1 Visual direction

Design for sustained daily use, not a decorative dashboard. Dark mode is the primary designed state. Initial palette: background `#262421`, foreground `#E0DBD2`, one gold accent `#B8913A` (the owner's choice on 2026-09-25, replacing the first maroon `#874454`). Surfaces, muted text, borders, hover, focus, and selection colors derive from these through documented parameters. No unrelated red/green status palette is introduced. Suggestions use labels, strikethrough/underline, shape, and controlled tones to distinguish removal/addition.

The accent remains exposed. Foreground on background has approximately 11.23:1 contrast. Gold is light, so text on a gold fill is dark: the accent's own hue taken nearly to black (approximately 5.9:1), and a dark accent chosen instead would get its light counterpart. Accent text is the accent moved a little towards the ink (approximately 6.2:1 on the page in dark, and a deeper bronze at approximately 5.4:1 in daylight). Status and focus must remain legible without relying on hue alone.

Use Noto Serif Tibetan for Tibetan and Lora as the initial English serif pairing, informed by Poise’s Writer typography. Font family, supported weight, size, and rhythm remain adjustable. Bundle required font files and license metadata so local editing/reading does not depend on a font CDN. Missing glyphs or unavailable fonts must be visible as a fallback state, not silently produce blank Tibetan text.

### 20.2 One parameter model

All appearance values come from a versioned typed parameter registry. Each parameter specifies key, group, label, value type, units, default, allowed range/options, step, scope, CSS/output binding, and inheritance/derivation rule. The GUI, validation, persistence, live CSS variables, reader, and export renderer consume this registry. Components do not maintain independent hard-coded copies of the same design decision.

All meaningful typography and visual controls are exposed through a persistent Appearance panel. Related controls are grouped; sliders have editable numeric values and units, keyboard support, reset, and live preview. Font menus list available families/weights rather than allowing unsupported values that silently synthesize a different result. Advanced controls remain discoverable without crowding the normal workbench.

Required groups and controls:

| Group | Exposed parameters |
| --- | --- |
| Tibetan | Family, weight, size, line height, block spacing, script-safe tracking, source-column width |
| Translation | Serif family, weight, size, line height, paragraph spacing, letter/word spacing, target-column width |
| Phonetics | Family, weight, size, line height, spacing and emphasis relative to Tibetan/translation |
| Headings | Family, scale, rank ratios, weights, line heights, tracking, spacing before/after |
| Research and notes | Body size/leading, entry spacing, note size, preview-line count, expanded width |
| Interface | UI family/size, label weight, control height, density, icon size, focus-ring thickness |
| Layout | Overall width, reader measure, pane widths, gutters, row padding, intra-pair and inter-pair spacing, paragraph/verse rhythm |
| Palette and surfaces | Background, foreground, accent, derived contrast/muting, surface lift, border strength, selection intensity, radius, shadow intensity |
| Publication | Paper dimensions, margins, running-header/footer settings, page numbering, unit spacing, typography overrides |

Tibetan and Latin size/leading must be independently tunable; a single global font-size slider is insufficient. Safe ranges prevent clipped stacks, overlapping lines, or unusable controls. Derived values are documented and previewed; no hidden override may defeat an exposed slider. Tibetan tracking defaults to zero and any supported adjustment must preserve shaping rather than separating components of a stack.

Use global preferences with optional named project and publication presets. Precedence is global → project → view/publication override. The panel identifies inherited versus overridden values. Presets support create, rename, duplicate, reset-by-group, reset-all, and import/export. Reset is a deliberate user action. Schema migration preserves valid customizations and converts units; it never silently deletes preferences merely because defaults changed, as older Poise typography code does.

Live changes preserve caret, selection, active segment, and logical scroll anchor, including after font loading or changed wrapping. Preference saves are durable and acknowledged. Hidden panels leave the tab order; Escape closes panels and restores focus to their trigger. Reduced-motion preferences are respected.

### 20.3 Reference implementation boundaries

Poise’s `src/typo.ts` supplies useful grouped slider definitions, CSS-variable application, independent heading rhythm, and a serif Writer archetype. Confab’s `frontend/src/main.ts` and `confab/static/typography.css` demonstrate live text/layout/color controls, immediate application, and debounced persistence. Reuse those principles, not their global Latin-only assumptions or unrelated dashboard archetypes.

For suggestions, use the before/after cards, passage highlighting, and explicit decisions in Poise’s editor/chat integration and Confab’s document editor. Kanava tightens their matching behavior with exact edition/revision/range identity. Do not inherit first/last-match fallback, ambiguous context matching, stale-document application, or a separate raw-text editing mode.

## 21. Automation, execution, and resource lifecycle

A persistent `PipelineRun` records project, source version, requested edition set, policy version, step dependencies, state, and checkpoints. Import initiates acquisition/extraction, segmentation, source tokenization, translation, target tokenization/alignment validation, phonetics, terminology/guideline checks, and AI review. Independent non-model steps can run concurrently; model execution defaults to a bounded sequential queue to avoid uncontrolled CLI usage.

Each step is idempotent against exact input hashes and versioned profiles. Retrying a failed step reuses valid prerequisites. Restarting the application resumes queued/interrupted work without duplicating revisions. A visible run drawer shows stage, completed/remaining segments, failures, retry, pause, cancel, and resume. Cancelling stops pending work and requests termination of the active subprocess; accepted results and drafts remain.

Retryable translation batch failures return to the end of the existing run's work. Valid passages in a verified response are saved independently. A correctly bound translation with invalid alignment is available as a suggestion that can be taken into a draft. Its alignment still needs to be completed before acceptance. The run continues translating and reviewing other groups, then reviews any saved passages in batches that exhausted their attempt budget and reports the remaining failures. Attempts already recorded for that request count across an automatic restart or yield. An explicit Retry, or Resume from a stopped terminal state, starts a new budget for the unchanged requests that still need work.

Full automation concerns machine work, not an endless self-improvement loop. Initial structurally valid generation is followed by one AI review pass; findings become suggestions for human consideration. Structural failures receive bounded retries under the execution profile. Failed authentication, unavailable model, rate limits, context failures, and dictionary download failures have distinct recoverable states. A paused or failed model does not disable text editing, notes, terminology management, or existing exports.

A review request that exhausts its retryable attempts leaves its own review incomplete. The worker still reviews other editions and passages that can run and retains all completed work. A yield or restart preserves spent attempts. An explicit Retry starts a new budget for the missing review.

An edit or policy update during execution cannot be overwritten by a late response. Results retain their original source, expected parent, edition, policy, and request identities. Valid results with stale applicability remain inspectable proposals. Switching projects or editions does not retarget a running operation.

Preserve the whole-source context requirement from section 7. Large-document GUI support does not establish that a particular CLI invocation can accept every hundreds-page source. If the complete source plus required policies cannot fit or the adapter cannot rule out silent truncation/compaction, that generation step fails explicitly with context diagnostics. No implicit summarization, omitted glossary, or hidden chunking is permitted. Support for a different context policy would require a separately specified and visible policy, not a quiet implementation workaround.

The local CLI adapter must establish executable/version, requested model/reasoning, authentication readiness, exact structured-output shape, context handling, process lifetime, cancellation, and retained artifacts. The adapter requires Codex CLI 0.166.0 or later and verifies support for `gpt-6.2-sol` with `max` reasoning before execution. Unsupported settings produce an explicit error. Agents perform their own work with delegation and subagents disabled. Configuration and logs never store credentials. Local HTTP endpoints for the GUI are allowed; the prohibition is on direct model API integration.

## 22. Local persistence, backup, and responsiveness

The implementation uses a transactional local datastore for entities/events/indexes and immutable content artifacts for exact source, prompts, outputs, profiles, and publication snapshots. The public UI is a local browser application on loopback, with no login. Reopening the same project restores selected editions, logical reading position, drafts, and pane preferences.

All mutations validate complete identity, expected versions, and payload shape at the application boundary. Loopback endpoints restrict origins and file access to the intended application/resource operations; imported source and generated text cannot become executable HTML or shell input. Commands use argument arrays rather than interpolated source text. These controls support the local workflow without introducing account scaffolding.

Automatic backups use transactionally consistent snapshots including drafts, policies, annotations, settings, and referenced artifacts. They are written atomically to a separate backup location; a history table inside the live database is not a backup. Provide a backup directory preference, visible last-success/failure status, manual Back up now, and Restore as a new project/library after integrity validation. Never overwrite the only recoverable copy during restore. Portable archives include schema version, entity graph, hashes, fonts/profiles required for reproduction, and all necessary artifacts; missing dependencies are reported before import.

The performance acceptance corpus contains at least 100 projects and one long project with 20,000 segments and approximately two million source scalar values. Smaller realistic fixtures preserve mixed verse/prose and Tibetan punctuation. Record the reference machine and cold/warm conditions. Targets: ordinary typing and selection remain within a 50 ms response budget; project/edition navigation presents the first useful rows within one second on warm local storage; ordinary indexed search returns within 300 ms. Model execution and initial dictionary acquisition are measured separately and must not block the editor thread.

## 23. Completion gates and implementation order

All work packages below belong to the requested complete product. Their order provides verifiable increments without redefining completion as a prototype.

1. Define versioned schemas and persistence boundaries for projects, source editions, language/translation editions, imports, immutable source/translation records, drafts, policies, suggestions, research, notes, Ready events, phonetics, runs, settings, and publications. Prove original source reconstruction, atomic commits, and crash recovery first.
2. Implement the project/import/source-edition workflow and parametric workbench. Validate inline editing, source branching, edition switching, selection, keyboard/IME behavior, save conflicts, and long-document virtualization using fixtures.
3. Implement terminology/guidelines, all five research tools, Padma lookup, memory/corpus retrieval, annotations/Pedurma, and before/after suggestion decisions with exact anchors and versioned inputs.
4. Connect the verified CLI adapter to the resumable automatic pipeline. Validate source segmentation, tokenization, default multi-edition generation, alignment, LKT phonetics, policy checks, and AI review. Separate recorded model fixtures from live-run verification.
5. Complete reader, all five publication layouts/formats, exposed appearance presets, local backup/restore, and the full end-to-end acceptance scenarios. A feature is complete only when its working state survives a restart and relevant errors are handled.

Required end-to-end acceptance scenarios:

| Scenario | Required evidence |
| --- | --- |
| Import the owner’s Lotsawa URL | Original HTML and extraction retained; correct Tibetan body, headings, notes, and provenance; automatic run begins |
| Paste a source with whitespace/BOM/rare punctuation | Exact bytes retained and reconstructible; no silent trimming or normalization |
| Generate close/readable English automatically | Exact requested edition identities, complete mappings, durable outputs and AI findings; no Ready marks |
| Add another English edition and another language | Independent edits, policies, histories, readiness, and publication selection |
| Edit the original source in place | A derived source edition and new translation work branch; imported original and old translations unchanged |
| Correct source boundaries or tokenization | New version/snapshot, source preservation, explicit lineage, and fresh alignment validation |
| Edit English and mappings directly | Durable draft, clear stale mapping, in-place correction, new immutable revision, renewed review requirement |
| Apply a suggestion among repeated identical phrases | Only the captured occurrence changes; other occurrence and other edition remain intact |
| Accept after an intervening edit/project switch | Visible conflict; no wrong-document or stale-text mutation |
| Update glossary/guidelines during generation | Old input snapshot retained, affected outputs flagged, new work uses new policy, existing text receives proposals |
| Use AI lookup and Padma dictionaries | Default AI explanation clearly attributed; dictionary filters and exact source versions retained |
| Reuse unreviewed translation memory | Hit is available and labeled unreviewed; application creates new lineage and alignment |
| Create research, editorial, and Pedurma annotations | Distinct workflows and anchors survive edits/resegmentation; unresolved anchors remain recoverable |
| Mark a segment Ready | Explicit human event for exact edition/revision; AI success alone never qualifies |
| Generate all five publication layouts | Correct selected editions, line grouping, complete requested phonetics, selectable text, font rendering, notes, no clipping |
| Change typography and palette live | Every exposed control changes its intended property, remains legible, persists, and preserves caret/selection/scroll |
| Restart during typing, generation, or export | Draft recovery, idempotent run resume, complete or absent publication artifact, no orphaned accepted links |
| Restore a portable backup | Source, editions, drafts, policies, notes, history, settings, and reproducible exports restored without overwriting the original |
| Open and edit the long-project fixture | Measured responsiveness targets met; pagination/virtualization does not lose edits or anchors |
| Exceed the model context budget | Explicit diagnostic and recoverable run state; source intact, editor usable, no secretly shortened context |

Tests use deterministic retained inputs for structural and state-machine assertions. Live model checks establish integration behavior and attributed linguistic review, not mathematical guarantees of translation quality. Visual acceptance must include actual Tibetan stacks, Latin diacritics, mixed-script notes, long dictionary entries, suggestion diffs, extreme supported typography settings, and print pagination. Test labels, coverage percentages, or successful model exit codes alone are not evidence that the workflow works.
