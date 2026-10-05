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

Existing guarded draft APIs remain authoritative: `GET /api/editions/{edition}/segments/{id}` and `PUT .../draft` require the observed sequence and parent revision. Fine alignment can subsequently be supplied through existing source-boundary/alignment operations. Accepted-revision and final-publication validation are unchanged. Draft publication can use imported working text and current notes immediately; Final correctly rejects it.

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
