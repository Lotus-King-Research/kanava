# Completed-work import: bounded Blazing Lamp migration

This implements the owner-authorized **one-book import**, not completion of issue #22. No translation, segmentation, tokenization, or review execution is inferred from a delivered package. Fresh external Phase D assignment/submission remains a separate #22 slice. Delivered review reports are retained evidence. No semantic assessment of the English was performed.

## Supported API and CLI

All writes use the existing backend repository, transactions, drafts, annotations and policy services. The mapping adapter only reads Git objects and builds JSON; it never opens a library database. `/openapi.json` and `schemas/CompletedPackage.json` describe the strict input contract.

| Operation | API | CLI |
| --- | --- | --- |
| Inspect extraction and inventory; no writes | `POST /api/completed-packages/inspect` | `kanava agent completed-inspect --input package.json` |
| Validate bytes, mapping, content and dependencies; no writes | `POST /api/completed-packages/validate` | `kanava agent completed-validate --input package.json` |
| Atomic native import | `POST /api/completed-packages/import` with `{operation_id, package}` | `kanava agent completed-import --input package.json --operation-id OWNER_SELECTED_ID` |
| Read native identities and provenance mapping | `GET /api/completed-packages/{package_id}` | Supported API |
| Export exact **original input** as portable JSON | `GET /api/completed-packages/{package_id}/export` | `kanava agent completed-export PACKAGE_ID --output new-file.json` |
| Read retained original file/asset bytes | `GET /api/completed-packages/{package_id}/files/{path}` | Supported API |

Every write requires the normal `X-Kanava-Client` header. CLI uses the existing authenticated HTTP adapter; no credentials are part of the package. Retained files are served from the selected native library, including account routing when hosted. Arbitrary HTML/SVG is downloaded as an attachment, not executed in the account origin. Empty/unrelated libraries cannot retrieve these package IDs. No filesystem paths are accepted for backend input or retrieval.

`--base-url URL` selects the already authorized backend. The following is a **supervisor runbook**, not an instruction to execute production migration during development:

```sh
.venv/bin/python scripts/build_blazing_package.py \
  --source-repo /READ_ONLY/Sgron-Ma-Bar-Ba \
  --policy-repo /READ_ONLY/tibetan-text-project-template \
  --output /LOCAL/package.json
.venv/bin/python -m kanava agent completed-inspect --base-url AUTHORIZED_API --input /LOCAL/package.json
.venv/bin/python -m kanava agent completed-validate --base-url AUTHORIZED_API --input /LOCAL/package.json
.venv/bin/python -m kanava agent completed-import --base-url AUTHORIZED_API --input /LOCAL/package.json --operation-id OWNER_SELECTED_ID
.venv/bin/python -m kanava agent completed-export --base-url AUTHORIZED_API PACKAGE_ID --output /LOCAL/export.json
```

The adapter requires source commit `49924adc6a9ddc27abcc34deb18dd35d09e7c337` and policy commit `882454cb2576d0b2529296bd7a3a7c87371ab4cf`; it uses only `git show`/`ls-tree`. It retains original source/status/handoff/decision/review documents, historical translation/notes files, golden objects, all referenced source evidence, and the template's policy documents. It does not overwrite Kanava AGENTS.md. Historical “PR2 open” prose remains exact evidence; the user identifies PR2 as merged at the pinned input.

## Identity and losslessness

There are three separate identities:

1. **Original containers:** each repository file retains exact bytes, path and SHA-256. The portable JSON envelope is canonicalized; its whitespace is not a repository artifact. Source and English Markdown, current/historical note JSON and policy inputs remain independently retrievable.
2. **Extracted payloads:** paired-text/2 front matter, pair comments and boundary newlines are containers. The source projection removes exactly one terminal LF per golden text and joins members with LF, matching the supplied pair plan. Between native passages it uses two LF. English extraction removes supported emphasis delimiters and zero-width note calls into native marks and attachment metadata, preserving every other scalar, including whitespace preceding a removed call. The original Markdown-body hash and extracted-payload hash are distinct. Tibetan quotations inside notes are **note content**, not extra canonical source passages.
3. **Native identities:** ordered external pair IDs map explicitly to native text-version/segment IDs and one English edition. External note IDs map to one annotation identity with multiple source-passage attachments. No fine token alignment is fabricated. Exact imported English is a durable native draft with import provenance, an absent head, no human Ready, and no native execution records.

The actual inventory is **110 pairs, 785 golden objects, five `golden:none` supplements, 73 current notes, 112 note/pair bindings and 97 inline calls**. Fifteen additional bindings are declared in notes without inline calls; they remain usable native attachments. Source title, closing roles, one h1, 87 verse and 22 prose pairs are retained. Supplement text stays the literal unresolved marker, never deciphered text. Facsimiles are retained as exact assets and expandable from native note cards.

Current notes retain their full original JSON, exact field values, source quotations, original status and native import actor. Human-facing bodies render field labels as native bold marks. Nine reviewed dispositions map to completed notes; open flags and documented source treatments remain open. This is note disposition, not approval of the English. Historical chapter notes remain original retained documents, not fabricated earlier native activity. Standard notes, thread views, passage counts/search, editor and reader note views include secondary attachments. Plain-text thread edits intentionally clear body formatting; advanced note edits preserve unchanged marks. Original provenance remains after edits.

One reusable native global policy collection is addressed by its source revision and file hashes. Its 283 rows preserve all eight native cells in order. Standard 2.1.0 is retained in full; P1/P2/P3, AGENTS operating context and the template handoff are retained in full. The collection requires explicit project selection (`selected_only`); importing it does not change other projects' inherited instructions or unrelated settings. A changed shared collection causes a conflict rather than silent replacement. Appearance has no import override and inherits existing native defaults/settings.

## Retry, editing, export and restore

An operation ID binds to the canonical manifest plus all file hashes. Repeating it with changed input fails; different operation IDs for the identical pinned package return the existing native mapping. A different package for the same pinned work fails rather than creating another book. Validation failures roll back/no-op before any durable import writes. Import itself is one transaction and starts zero jobs.

Existing guarded draft APIs remain authoritative: `GET /api/editions/{edition}/segments/{id}` and `PUT .../draft` require the observed sequence and parent revision. Fine alignment can subsequently be supplied through existing source-boundary/alignment operations; for a whole book, [Align and accept imported English](../IMPORTED-ACCEPTANCE.md) does it in one supported operation without changing the English. Accepted-revision and final-publication validation are unchanged. Draft publication can use imported working text and current notes immediately; Final correctly rejects it.

**Portable completed-package export returns the original imported package.** It does not serialize later edits as if they were the delivered English. Current native drafts, notes, policy revisions, appearance and history travel through the existing native backup API: `POST /api/backups`, task download, `POST /api/backups/import`, then `POST /api/backups/restore` into a distinct nonexistent destination. Backup audit additionally revalidates completed-package dependencies, extracted baselines, source mapping and original note identities. Existing no-replace and corruption controls remain active.

## Deliberate boundaries

This version supports paired-text/2, the mapped golden JSONL/pair-plan/coverage contract and structured note JSON used by Blazing Lamp. Ordinary emphasis, web links, stable linked notes and JSON-backed footnote calls are supported. Nested markup, unmapped links, wrapper headings outside pairs, embedded HTML, footnote definitions, repeated calls to one note inside one pair (MTP), image-only payloads (BMD), DTG wrapper/order variants and unknown/lossy structures reject explicitly. It is not a general Markdown parser or a claimed four-book importer. Original source text cannot be silently replaced to make an import fit.

## Local proof and remaining blockers

Reproduce the persistent, API-only actual-book proof without production access:

```sh
PYTHONPATH=. .venv/bin/python scripts/prove_completed_package.py /LOCAL/package.json /NEW/TEMP/proof
KANAVA_BLAZING_PACKAGE=/LOCAL/package.json .venv/bin/python -m pytest -o addopts='' -q tests/test_completed_packages.py
KANAVA_BLAZING_PACKAGE=/LOCAL/package.json npm run test:e2e -- tests/browser/completed-packages.spec.ts
```

The proof directory contains `proof.json`, the original portable export, draft HTML/text, a native `.kanava` backup, the isolated library and a distinct restored library. Tests include negative import controls, concurrency guards, retry/duplicate conflict, policy isolation/reuse, current note edits/search/attachments, missing-note backup corruption and cross-library retrieval rejection. The actual package is not checked into this repository; the small browser fixture is explicitly synthetic and contains no accepted AI execution.

## Integrated verification — 5 October 2026

The supervising agent reconciled the live #22/#24 requirements and ran the installed local application outside the implementation worker's restricted browser environment. The real pinned Blazing package passed the normal Library file upload → inspect → import flow, with no route mocks, followed by native editor, outline, reader, notes/facsimile, guarded draft edit/reload, stale-edit rejection, and a draft HTML publication containing all 110 units and 73 notes. The 16 import/bookmark/real-package browser tests passed. This is an isolated local-library proof, not a hosted migration or semantic review.

The exact input package is 158 retained files and 110 pairs. The one selected shared policy preserves all 283 rows/eight cells, standard 2.1.0 and operating context. Native backup and restore into a distinct empty library retain source/payload identities, current notes, original mappings, draft history, assets, policy and appearance. The API-only proof script records those checks; the browser suite separately verifies presentation and interaction. Source repositories, historical tags and Dra Thal Gyur remain unchanged.

**Remaining boundaries:** completed export currently returns the original pinned package; updated English and history are recoverable through native backups, not a revised paired-text export. Required facsimiles are visible in the native Notes view and retained across restore; embedding facsimiles in publication outputs remains separate work. Full fresh external Phase D execution and other books' package variants remain #22 work. No human Ready, final publication or source authority transfer is inferred.

**Production gate:** translate.padma.io and the existing owner account were verified from the trusted deployment configuration. Automated hosted credential use and an on-demand hosted backup operation were blocked by the tool access boundary; no production project, policy or import was written. Before actual cutover, use an authorized signed-in session to inspect existing projects, obtain the normal native backup, import only Blazing Lamp, verify its actual hosted links and native views, then obtain/verify an off-server checkpoint and empty-library recovery. Do not add historical-repository handover notices or mark #24 complete before those checks. No alternative account or authentication mechanism is part of this implementation.

## Three additional local packages — core integration

The same API dispatches `tashi-v1`, `pearls-v1` and `root-v1` packages to the series adapter. An omitted `adapter` means `blazing-v1`; that default and an empty `local_context` are excluded from serialization, preserving existing Blazing package identities. Original manifest fields remain required. This extension is bounded to the three pinned owner-local imports, not fresh Phase D execution or revised paired export.

Native segments and publication units optionally carry typed `source_content`: original external pair ID, role/positional roles, chapter/part, a preceding wrapper heading, and hash-bound assets. Kinds are `text`, `image`, `empty`, `metadata` and `graphic`. Image-only source text is exactly empty. Empty objects may preserve original separator whitespace, including the LF joining multiple empty golden objects. Only explicit nontext objects permit empty or whitespace-only source partitions. Exact source slices, complete ordered partitioning, ordinary segmentation proposals and accepted-alignment checks remain strict. Wrapper headings do not add source objects or invented source text.

Import remains one transaction, one English draft edition, zero jobs, zero accepted alignments and zero human Ready events. Shared glossary/standard/context policy identity is unchanged; optional `local_context` files become a separate project policy with retained original provenance. Notes retain their entire normalized record and exact `original` content, while native editors use explicit `body` and `body_marks`. Multiple passage attachments, repeated original note calls, unbound project notes and all declared note assets are retained. External review evidence does not become native AI approval.

Editor and reader show original IDs/roles and wrapper headings using the existing appearance settings; outline headings navigate to the original pair. Image/graphic objects display essential source figures inline. Textual source evidence remains collapsed. Draft HTML/PDF and Word rendering embed essential raster figures and preserve metadata; text/Markdown include source-image identities and hashes. Original text/evidence bytes are always available in original-package export; current edits remain in native backups. Revised paired-text export is still outside scope.

Assets use authenticated library artifact/file routes, verify retained hashes, and render only signature-identified PNG/JPEG/GIF/WebP. Other files, including HTML/SVG, are attachment-only with `nosniff` and sandbox CSP; publication HTML escapes content, embeds raster data URLs and forbids scripts. Word reports unsupported raster encodings rather than silently dropping them. Backup validation checks source metadata, original note inventories and resource bindings against retained originals.

Core regression coverage is in `tests/test_completed_nontext.py`: dispatch/default identity, exact nontext partitions, rejection before writes, native project notes, separate policies, image security, draft publication, backup/restore and a synthetic 2,667-pair/2,597-note scale case. Pair/annotation indexes and a transaction-scoped source-membership cache avoid repeated whole-work scans. Actual package extraction and browser presentation remain independently verified by the adapter worker and supervisor; synthetic coverage alone is not an actual-book completion claim.

## Verified three-book file delivery — 5 October 2026

The owner reported Blazing Lamp looking good and authorized preparation of the remaining three local files. Dra Thal Gyur's final review is merged; its earlier hold is lifted for this preparation. No source repository or hosted library is edited by this task. The packages are inputs for the owner's normal Library → Import completed work flow, not backup projections or a second active editing authority.

| Adapter | Exact reviewed input commit | Pairs | Golden objects | Native notes | Original note calls |
| --- | --- | ---: | ---: | ---: | ---: |
| `tashi-v1` | `663087289424f144d8966e5362635c72ed30c80c` | 117 | 539 | 80 | 149 |
| `pearls-v1` | `8d5b83a90b69309f4e4a635febc1d7583d6e274b` | 674 | 2053 | 2597 | 3814 |
| `root-v1` | `5479e9727f16d4bd0c2a593e29ce4373f0a6494a` | 2667 | 5484 | 529 | 3389 |

Dra Thal Gyur's 529 native records are 341 inherited notes (including the uncited project note), 173 golden-source notes, and 15 current review-section annotations carrying 21 explicit review links. Generated “Earlier notes:” and “Review note:” paragraphs become annotation relationships, not English sentences. The complete original Markdown, report sections, exact call slices and historical dispositions remain retained. The final current English container SHA-256 is `aaab16250bfb25a835a32e3ffb79ba8d946e07b2aa3b1ba251b1c1b62f68ae79`; older dated edition JSON English is not promoted over it. The LF joining two empty golden anchors in DTG-002666 is retained exactly.

Pearls' 109 required Git LFS objects are read only from the already-present local cache, checked against the pinned pointer SHA-256 and byte count, and retained with the exact original pointers and an explicit transport map. No network fetch or credential access occurs. Omitted redundant generated reading projections are disclosed in the selection manifest; all canonical files, eight authored current chapters, note maps, active notes and required evidence remain retained. Every prepared JSON is below the hosted 64 MiB request limit.

```sh
PYTHONPATH=. .venv/bin/python scripts/build_series_packages.py \
  --source-root /READ_ONLY/REPOSITORIES --policy-repo /READ_ONLY/TEMPLATE \
  --resolve-local-lfs --output-dir /NEW/LOCAL/PACKAGES
PYTHONPATH=. .venv/bin/python scripts/prove_series_packages.py \
  --output-dir /NEW/ISOLATED/PROOF /PACKAGES/Bkra-Shis-Mdzes-Ldan.json \
  /PACKAGES/Mu-Tig-Phreng-Ba.json /PACKAGES/Dra-Thal-Gyur.json
KANAVA_SERIES_DIR=/PACKAGES npm run test:e2e -- tests/browser/series-imports.spec.ts
```

The supervisor's independent source reconstruction, complete native API reads, original-byte export comparison, retry checks, full draft publication snapshots and normal backup/empty-library restoration passed on all three real packages. Native Library file uploads passed in Chromium for all three, through closing material and reload. Tashi's actual image-only title was displayed in the editor and saved HTML publication. The same pinned shared policy collection was reused across the three; no human Ready or model execution was created. Exact results and limits are in `docs/evidence/series-local-packages.json`. These import/structural checks are not a new semantic review, fresh external Phase D run or final-publication approval.
