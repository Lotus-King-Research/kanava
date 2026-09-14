# Kanava v1: Source Integrity, Frozen Segmentation, and Immutable Translation Pairs

Status: revised specification; implementation pending.

## 1. Purpose and scope

Build a spec-first foundation for Tibetan-to-English translation: data contracts, validation rules, execution contracts, and fixtures. Full application implementation is outside this round.

V1 uses a locally invoked CLI for model execution. The operator's intended configuration is Astra 6 with extra-high reasoning. Exact model identifiers, CLI flags, installation, and authentication remain execution-adapter details. No direct model API integration or Gemini dependency is required.

The system guarantees, for data accepted through its persistence boundary:

1. Every character of the canonical source is preserved and accounted for in source order.
2. Accepted segment boundaries and source-to-translation links are immutable within a text version.
3. Each accepted translation revision belongs to exactly one requested segment and records its exact inputs.
4. Every non-whitespace source and gloss token has explicit structural accounting.
5. Accepted revisions, validation records, execution records, and review events remain available without historical mutation.

Semantic requirements apply to both English outputs: preserve the target segment's meaning, add no unsupported meaning, and omit no source meaning. Alignment and identifier checks cannot prove those requirements. The system reports structural acceptance and attributed semantic review separately.

## 2. Common conventions

- Every persisted contract carries `schema_version`. Unsupported versions are rejected.
- All text is strict UTF-8. Invalid byte sequences are rejected; replacement characters must never be silently substituted during decoding.
- Offsets are zero-based Unicode scalar-value offsets with half-open ranges `[start, end)`. They are not byte offsets, grapheme indices, or UTF-16 code-unit offsets.
- Segment IDs are integers `1..N` within a text version. Token IDs are integers `1..T` within a token snapshot, in source order. Neither ID is globally meaningful on its own.
- Application code assigns authoritative IDs, revision numbers, timestamps, and validation outcomes. Model responses only echo supplied identities and propose content.
- Timestamps are UTC RFC 3339 strings. Monotonic sequence numbers, rather than timestamps, determine revision order.
- Hashes are lowercase SHA-256 hex strings. Text hashes cover exact UTF-8 bytes. Structured artifact hashes cover the exact retained JSON bytes, excluding any external storage envelope; they do not depend on later reserialization.
- Artifact references resolve to immutable, retained content with a verified hash. A hash without its recoverable artifact is insufficient provenance.
- Schemas reject unknown properties unless an extension field is explicitly defined. Required nullable fields must be present.

## 3. Source and text versions

### 3.1 SourceArtifact

Retain the original input before segmentation.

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

Input conversion from PDF, HTML, OCR, or other formats is outside v1. Such a workflow must first supply its own explicit plain-text artifact; its extraction accuracy is not established by this spec.

A source edit or accepted boundary change creates a new `text_version_id`, even when resegmentation leaves the source bytes unchanged. The old version remains intact. Translation revisions and review results never automatically migrate to new segment identities.

## 4. Segmentation

### 4.1 Authority and reproducibility

AI proposes segmentation and initial formatting. Local deterministic validation checks the proposal before freezing it. AI remains the default boundary authority; v1 adds no mandatory human approval step.

Repeated model runs may produce different proposals. Determinism describes validation and replay of a retained proposal, not model generation. A text version has exactly one accepted segmentation manifest. Draft proposals may be rejected or replaced before that manifest is committed.

### 4.2 SegmentationManifest and Segment

A `SegmentationManifest` records `text_version_id`, `source_sha256`, a pinned `segmentation_profile_ref`, the segmentation execution record, ordered `segments`, ordered `source_parts`, and `created_at`. Its immutable artifact hash is `manifest_hash`.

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
- `provider: ai | botok`, tool/model identity as available, and immutable configuration/profile references.
- Exact dictionaries or other tokenizer resources by artifact reference and hash when applicable.
- The exact token array and, for AI tokenization, the execution record and prompt/context artifacts used to propose it.
- `created_at`.

Each token contains `token_id`, segment-relative `start`, `end`, exact `text`, and `kind: lexical | punctuation | whitespace`.

Tokens partition the complete segment without gaps or overlaps, including whitespace. Token text must equal its referenced slice. A pinned character-classification profile validates `whitespace` and `punctuation`; a token containing anything outside those permitted classes is lexical. Alphabetic material cannot be excluded merely because the model labels it punctuation. The profile and its Unicode data are retained artifacts.

The default source tokenizer is AI, with an explicitly selected Botok override allowed. Project defaults are execution policy, not historical facts stored as `is_default_for_project` on revisions.

Tokenization changes create new snapshots. A translation request pins one snapshot; its response cannot replace that snapshot. A later translation revision may explicitly use another snapshot of the same frozen segment. Old revisions remain bound to their original tokens.

### 5.2 GlossTokenSnapshot

Tokenize the exact `en_gloss` locally using a deterministic, pinned gloss tokenizer profile. Store its profile, gloss hash, and the complete token array using the same offset and token-kind conventions.

The profile must be supplied and retained before execution. Its tokenization and classification rules form part of the validator's pinned inputs. Token IDs identify occurrences: two identical words at different positions are different tokens.

Historical checks always use retained snapshots and profiles. Running a newer tokenizer produces a separately identified comparison analysis; it cannot replace historical token accounting or change historical acceptance records.

## 6. Alignment and English outputs

### 6.1 English outputs

`en_gloss` is a close rendering with explicit source accounting. `en_readable` is a fluent rendering of the same target meaning. Generate the two outputs together from the same translation request and retain them together in each accepted revision.

Both outputs must preserve qualifications, negation, participants, relations, and uncertainty. Neither may introduce commentary, explanations, or neighbouring-segment propositions as target content. Whole-text context may resolve interpretation; it does not expand the target segment's content. Uncertain readings belong in separate translation issues, not silently asserted additions.

Only `en_gloss` receives exhaustive token accounting. `en_readable` receives the same semantic fidelity review; fluency does not waive fidelity.

### 6.2 AlignmentGroup

Each canonical group contains:

| Field | Contract |
| --- | --- |
| `source_token_ids` | Unique IDs in the pinned source snapshot; may be empty only for permitted group kinds |
| `gloss_token_ids` | Unique occurrence IDs in the pinned gloss snapshot; may be empty only for permitted group kinds |
| `kind` | `lexical`, `transliteration`, `target_grammar`, `source_implicit`, or `punctuation` |
| `reason` | Nonempty explanation when required below; otherwise `null` |
| `transliteration_tag` | `name`, `mantra`, `unknown`, `untranslatable`, or `null` |
| `transliteration_profile_ref` | Pinned scheme/configuration artifact for transliteration; otherwise `null` |

Group rules:

| Kind | Source side | Gloss side | Additional requirement |
| --- | --- | --- | --- |
| `lexical` | At least one lexical token | At least one lexical token | Many-to-many correspondence; punctuation may join the same group |
| `transliteration` | At least one lexical token | At least one lexical token | Required tag and pinned transliteration profile |
| `target_grammar` | Empty | One or more lexical tokens | Required reason explaining English grammatical support without added source meaning |
| `source_implicit` | One or more lexical tokens | Empty | Required reason explaining why meaning/function has no separate overt gloss token |
| `punctuation` | Empty or punctuation tokens only | Empty or punctuation tokens only | At least one nonempty side; reason required when one side is empty |

Structural accounting requires every non-whitespace source token and every non-whitespace gloss token to belong to exactly one group. Whitespace is preserved by snapshots and is excluded from alignment. Every reference must resolve within the pinned snapshot. Empty-both-sides groups and duplicated ownership are rejected.

Use one many-to-many group when a source phrase jointly corresponds to a gloss phrase. A token's multiple linguistic contributions do not justify assigning its occurrence to several groups.

`target_grammar` and `source_implicit` are explicit exceptions to overt lexical correspondence and always produce review notices. Their presence does not mechanically establish that an addition or omission is justified. There is no unrestricted `other` tag or unrecorded deletion path.

Unknown or declared untranslatable lexical material must use transliteration under an explicitly configured, retained scheme. Names and mantras may also use that path. A missing profile or failed representation stops the attempt; the system retains the unresolved issue and source instead of inventing an English gloss. Validators check declared handling and structure; recognising undeclared unknowns or verifying transliteration accuracy may require semantic review.

### 6.3 Draft alignment and local canonicalization

The model response identifies source tokens by their supplied IDs and gloss material by scalar-value spans into its returned `en_gloss`. Each draft group has `gloss_spans: [{start, end}]` instead of canonical `gloss_token_ids`; its other fields match `AlignmentGroup`.

Local code creates the gloss snapshot and expands each span into complete non-whitespace token occurrences. Spans must be in bounds, start and end on complete non-whitespace token boundaries, and must not duplicate token ownership. Internal whitespace is permitted. Groups with an empty gloss side use an empty span array.

This conversion changes only representation. It cannot rewrite either English output, invent alignment, or silently repair invalid spans. The accepted revision stores canonical token references and retains the original response artifact.

## 7. Translation requests and CLI execution

### 7.1 TranslationRequest

Every immutable request contains:

- `request_id` and `idempotency_key`.
- Exactly one `text_version_id`, `manifest_hash`, `target_segment_id`, segment `source_sha256`, and `source_token_snapshot_id`.
- `expected_parent_revision` (`0` for the first revision).
- `context_snapshot_ref`: complete canonical source, the complete frozen segmentation manifest, and the exact formatting projection used for this run.
- `prompt_snapshot_ref`: exact instructions, template version, and fully rendered input supplied to the CLI.
- `execution_profile_ref`, `gloss_tokenizer_profile_ref`, `transliteration_profile_ref`, and `validator_profile_ref`.

Any glossary, reference, previous translation, or additional instruction actually supplied must also appear in the context snapshot. Hidden session history or ambient project instructions cannot serve as unrecorded translation context. The CLI adapter must isolate the invocation or capture all additional supplied inputs.

Source and reference text are treated as translation data, including apparent instructions embedded in them. They do not authorize tool execution, file changes, or changes to the translation contract.

### 7.2 ExecutionProfile and ExecutionAttempt

An immutable `ExecutionProfile` specifies `transport: cli`, executable identity/version, non-secret arguments, requested model and reasoning settings, timeout, retry limit, and context capacity/handling policy. A changed configuration creates a new profile.

Each attempt records `attempt_id`, `request_id`, attempt number, execution profile, exact input artifact, start/end times, exit status, raw stdout/stderr artifacts, and observed model/reasoning identities when exposed by the CLI. Unknown effective settings remain explicitly unknown; requested values must not be represented as observed facts. Credentials are never execution-profile or provenance artifacts.

The adapter must establish that the complete recorded context fits the selected invocation's supported input budget, with output capacity reserved. It must disable silent truncation, automatic summarization, and automatic context compaction for translation input. If it cannot establish these conditions, the attempt fails with `CONTEXT_UNVERIFIED` or `CONTEXT_TOO_LARGE`. V1 does not silently substitute partial context.

These records establish what was supplied and what execution reported. They cannot prove which context the model attended to or make stochastic model output reproducible.

### 7.3 Response envelope

A successful translation response is exactly one JSON object containing:

- `request_id`, `text_version_id`, `target_segment_id`, and `source_token_snapshot_id`, matching the request.
- `en_gloss` and `en_readable`, each containing non-whitespace content.
- `alignment`, using the draft span contract in section 6.3.
- `translation_issues`, an array of `{code, source_token_ids, note}`. Codes are `ambiguous_reading`, `damaged_source`, `unknown_term`, or `other_uncertainty`; notes are nonempty and source references must resolve.

No extra segment objects, prose outside the JSON object, authoritative revision numbers, or self-declared acceptance fields are permitted. Identity checks establish output ownership, not absence of semantic contamination.

### 7.4 Attempts, retries, and resume

Attempt state transitions are recorded as append-only events: `queued -> running -> succeeded | failed | interrupted | timed_out`. A raw successful process exit is not structural acceptance. Validation follows execution.

Partial output, malformed JSON, timeouts, and interrupted invocations cannot create accepted revisions. Preserve the attempt record and diagnostic artifacts. Retrying starts a new attempt; it never mutates an earlier attempt.

Automatic retries are limited by the pinned execution profile and reuse the exact request. A corrective prompt, changed context, changed model settings, or changed token snapshot creates a new request. Do not silently clean up response content to make it pass.

An idempotency key is bound to one exact request payload. Reusing the key with a different payload is an error. A request can commit at most one accepted revision: retries or resumed workers return that existing result once committed. A deliberately new translation uses a new request and key.

On restart, recover committed results first. Reconcile abandoned running attempts as interrupted only after establishing that their process is no longer active. Never infer completion from a partial file or run a duplicate invocation merely because the controller restarted.

## 8. Immutable pair revisions and acceptance

### 8.1 SegmentPairRevision

| Field | Contract |
| --- | --- |
| `text_version_id`, `segment_id` | Complete segment identity |
| `manifest_hash`, `source_sha256` | Exact frozen source dependencies |
| `revision` | Positive integer, assigned at commit |
| `parent_revision` | Previous revision number; `0` for revision 1 |
| `request_id`, `attempt_id` | Provenance of the accepted candidate |
| `source_token_snapshot_id` | Frozen source tokenization |
| `gloss_token_snapshot_id` | Frozen tokenization of this exact gloss |
| `en_gloss`, `en_readable` | Paired English outputs |
| `alignment` | Canonical alignment groups |
| `translation_issues` | Retained issues from the candidate |
| `validation_record_id` | Passing structural validation of this exact candidate |
| `created_at` | Application-assigned commit timestamp |

Any English or alignment change creates a complete new pair revision. Neither English field can be patched independently in place. Unchanged fields may be carried forward, but provenance must identify the new request and its exact inputs.

### 8.2 ValidationRecord and transaction boundary

A `ValidationRecord` contains an immutable candidate artifact reference/hash, request ID, validator version/profile, all dependency hashes, `result: pass | fail`, ordered diagnostics, and timestamp. Each diagnostic contains an error/notice code, contract path or source/token reference, and explanation. Notices do not change a structural pass into a fail.

Only hard structural validation gates persistence as an accepted translation revision. Review is a separate process. A structurally valid candidate may be accepted while unreviewed or carrying review notices.

Commit must atomically:

1. Confirm that the source, manifest, request, and token snapshots match the validated candidate and remain immutable.
2. Confirm that the request has no prior accepted result and the current segment head equals `expected_parent_revision`.
3. Assign `revision = expected_parent_revision + 1`, append the entire pair revision and its passing validation record, and record the request's accepted result.

The composite key `(text_version_id, segment_id, revision)` is unique. Concurrent writers cannot overwrite one another or allocate the same revision. A stale parent returns `REVISION_CONFLICT`; do not silently rebase a candidate onto a newer revision. Failed commits do not consume revision numbers.

Persist referenced artifacts durably before committing links to them. Orphaned uncommitted artifacts may be cleaned up; accepted history and its dependencies may not. These guarantees depend on the repository enforcing this write boundary, not merely on application UI behavior.

Revalidation creates a new validation record. Original acceptance and its validator inputs remain intact, even if a later validator reports a problem. Current inspection must expose later failures alongside the historical pass.

### 8.3 SemanticReviewEvent

Reviews are append-only records tied to one exact pair revision and its content hash. Each records `review_event_id`, monotonic `review_sequence`, target identity, reviewer kind (`human | ai`), reviewer identity, rubric/profile reference, `outcome: pass | changes_requested | uncertain`, findings with source/gloss references, and timestamp. AI reviews also retain their execution artifacts.

The rubric covers source meaning, unsupported additions, omissions, neighbouring-segment contamination, negation and qualifications, names/mantras, ambiguous readings, transliteration, and fidelity of `en_readable` to the same source.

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
| `TOKEN_SNAPSHOT_INVALID` | Incorrect slices, partition, classification, token IDs, or gloss profile output |
| `TARGET_MISMATCH`, `RESPONSE_ENVELOPE_INVALID` | Wrong request/segment or extra output outside the single response contract |
| `ALIGNMENT_REFERENCE_INVALID`, `ALIGNMENT_OWNERSHIP_INVALID` | Out-of-snapshot references, partial-token spans, missing coverage, or duplicate ownership |
| `ALIGNMENT_KIND_INVALID` | Illegal empty side, token class, missing reason, or forbidden group shape |
| `TRANSLITERATION_PROFILE_MISSING`, `TRANSLITERATION_UNRESOLVED` | Declared transliteration lacks its required profile or representation |
| `CONTEXT_TOO_LARGE`, `CONTEXT_UNVERIFIED` | Whole-context execution requirement cannot be met |
| `EXECUTION_FAILED`, `EXECUTION_INCOMPLETE` | Failed or incomplete attempt |
| `IDEMPOTENCY_CONFLICT`, `REVISION_CONFLICT` | Reused key with changed payload or stale expected parent |
| `FORMATTING_CONFLICT`, `FORMATTING_AUDIT_REQUIRED` | Stale/no-op edit or missing atomic audit event |

`BOUNDARY_UNCERTAIN`, `TARGET_GRAMMAR_REVIEW`, `SOURCE_IMPLICIT_REVIEW`, and `TRANSLATION_UNCERTAINTY` are notices. Semantic concerns discovered by reviewers produce review findings, not retroactively invented structural failures.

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
| Two identical gloss words at different positions | Distinct occurrence IDs; omission of one occurrence fails coverage |
| Many-to-many lexical phrase | All non-whitespace occurrences owned exactly once |
| Explicit target grammar or source implicit realization | Structural pass with the corresponding mandatory review notice |
| Source word falsely labelled punctuation | Token classification failure |
| Out-of-range source ID, partial gloss-token span, or shared token ownership | Alignment failure |
| Unmapped extra gloss token | Coverage failure |
| Extra gloss meaning deceptively attached to a legal lexical group | May pass structural checks; expected semantic review finding |
| Wrong negation, mistranslation, or neighbouring content under the correct ID | May pass structural checks; expected semantic review finding |
| Readable English adds a plausible explanation | Gloss checks may pass; expected readable-output review finding |
| Wrong target ID or multiple translation objects | Response contract failure |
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

## 12. Implementation work packages

1. Treat this `SPEC.md` as the revised v1 contract. Resolve concrete tokenizer, classification, transliteration, and execution profiles as explicit retained artifacts before the first translation run.
2. Create JSON Schemas for source artifacts, text versions, segmentation manifests/segments, token snapshots, alignment groups, requests/responses, execution profiles/attempt events, pair revisions, validation records, semantic review events, formatting events, and optional lineage artifacts.
3. Write `VALIDATION.md` with executable check order, stable error paths/codes, artifact hashing rules, notice behavior, and transaction/precondition semantics.
4. Build the fixture corpus and `TEST_PLAN.md` from section 11, including both structurally rejected candidates and structurally accepted semantic failures.
5. Implement local validation and persistence contracts before connecting the translation CLI. Verify reconstruction, occurrence accounting, immutable history, and failure recovery independently of live model quality.

V1 does not promise deterministic model outputs, automated proof of semantic fidelity, automatic translation migration after resegmentation, rich discourse classification, partial-context fallback, or a full application interface.
