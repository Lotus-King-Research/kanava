"""Project, source-edition and translation-edition lifecycle."""

from __future__ import annotations

from contextlib import nullcontext

from .contracts import (
    EditionCreate,
    ImportRecord,
    LanguageVersion,
    Manifest,
    Project,
    ProjectCreate,
    SegmentProposal,
    SourceArtifact,
    SourceEdition,
    TextVersion,
    TokenSnapshot,
    TranslationEdition,
    current_processing,
)
from .domain import Workspace
from .errors import KanavaError, fail
from .imports import EXTRACTOR_PROFILE, Imported, fetch_lotsawa, pasted
from .integrity import digest, json_bytes, materialize_segments, tokens_from_chunks
from .source_tokenization import retain_profile, word_chunks
from .storage import editor_actor, identity, now

PROCESSING_PRIORITY = "processing_priority"


def listed(editions: list[dict]) -> list[dict]:
    """Editions in the one order they are listed in: by name, then the oldest first. A project opens on the
    first one of its source. One that another has taken the place of, since passages were split or merged, is
    not listed."""
    return sorted(
        (e for e in editions if not e.get("continued_by")),
        key=lambda e: (e["name"].casefold(), e["created_at"], e["translation_edition_id"]),
    )


class Projects:
    def __init__(self, workspace: Workspace):
        self.w = workspace
        self.r = workspace.repo

    def processing_priority(self, db):
        data, version = self.r.setting(db, "global", PROCESSING_PRIORITY, {})
        return data.get("project_id"), version

    def create_source_in(
        self,
        db,
        imported: Imported,
        parent: str | None,
        reason: str,
        *,
        preserve_source_lines: bool = False,
        golden_edition_ref: str | None = None,
    ):
        original_ref = self.r.artifact(db, imported.text.encode(), "text/plain; charset=utf-8")
        source = SourceArtifact(
            source_artifact_id=identity("src_"),
            original_bytes_ref=original_ref,
            original_sha256=digest(imported.text),
            created_at=now(),
        )
        self.r.record(db, source.source_artifact_id, "source_artifact", source)
        version = TextVersion(
            text_version_id=identity("text_"),
            parent_text_version_id=parent,
            version_reason=reason,
            source_artifact_id=source.source_artifact_id,
            source_text=imported.text,
            source_sha256=source.original_sha256,
            created_at=now(),
            preserve_source_lines=preserve_source_lines,
            golden_edition_ref=golden_edition_ref,
        )
        self.r.record(db, version.text_version_id, "text_version", version)
        record = ImportRecord(
            import_id=identity("import_"),
            kind=imported.kind,
            supplied_url=imported.supplied_url,
            final_url=imported.final_url,
            retrieved_at=now(),
            content_type=imported.content_type,
            original_response_ref=self.r.artifact(db, imported.raw, imported.content_type),
            extractor_profile_ref=self.r.artifact(
                db,
                EXTRACTOR_PROFILE
                if imported.kind == "lotsawa"
                else {
                    "schema_version": 1,
                    "profile_id": "paired-text/2"
                    if imported.kind == "completed_package"
                    else "identity-utf8-v1",
                },
            ),
            extraction_manifest_ref=self.r.artifact(db, imported.extraction),
            source_artifact_id=source.source_artifact_id,
            title=imported.title,
            author=imported.author,
            notes=imported.notes,
            diagnostics=imported.diagnostics,
        )
        self.r.record(db, record.import_id, "import", record)
        return version, record

    def _language(self, db, project_id: str, language: str) -> LanguageVersion:
        language = language.lower()
        for item in self.r.entities(db, "language_version", project_id):
            if item["language"].lower() == language:
                return LanguageVersion.model_validate(
                    {k: v for k, v in item.items() if k != "entity_version"}
                )
        result = LanguageVersion(
            language_version_id=identity("language_"),
            project_id=project_id,
            language=language,
            display_name={"en": "English", "bo": "Tibetan"}.get(language, language),
            created_at=now(),
        )
        self.r.put_entity(db, result.language_version_id, "language_version", result, 0, project_id)
        return result

    def add_edition_in(self, db, project_id: str, request: EditionCreate) -> TranslationEdition:
        source, _ = self.r.entity(db, request.source_edition_id, SourceEdition, "source_edition")
        if source.project_id != project_id or source.active_text_version_id != request.text_version_id:
            fail(
                "TARGET_MISMATCH", "The translation edition must bind to its project's active source edition."
            )
        if request.parent_edition_id:
            parent = self.w.edition(db, request.parent_edition_id)
            if parent.project_id != project_id:
                fail("TARGET_MISMATCH", "The parent translation edition belongs to a different project.")
        language = self._language(db, project_id, request.language)
        edition = TranslationEdition(
            translation_edition_id=identity("edition_"),
            project_id=project_id,
            language_version_id=language.language_version_id,
            target_language=language.language,
            source_edition_id=request.source_edition_id,
            text_version_id=request.text_version_id,
            name=request.name,
            parent_edition_id=request.parent_edition_id,
            created_at=now(),
        )
        self.r.put_entity(db, edition.translation_edition_id, "translation_edition", edition, 0, project_id)
        return edition

    def default_editions(
        self, db, project: Project, source: SourceEdition, language: str
    ) -> list[TranslationEdition]:
        """A language starts with one translation."""
        return [
            self.add_edition_in(
                db,
                project.project_id,
                EditionCreate(
                    name="Translation",
                    language=language,
                    source_edition_id=source.source_edition_id,
                    text_version_id=source.active_text_version_id,
                ),
            )
        ]

    @staticmethod
    def pipeline_settings(db, project):
        if isinstance(project, Project):
            project = project.model_dump()
        translate = project.get("auto_translate")
        if translate is None:
            initial = db.execute(
                """SELECT kind FROM events WHERE entity_id=?
                AND kind IN ('pipeline.queued','pipeline.paused') ORDER BY sequence LIMIT 1""",
                (project["project_id"],),
            ).fetchone()
            translate = initial is None or initial[0] == "pipeline.queued"
        return {
            "auto_translate": translate,
            "auto_review": project.get("auto_review", True),
            "auto_fix": bool((project.get("auto_fix") or {}).get("enabled")),
            "final_edit": bool(project.get("final_edit_cycle")),
            "prepare_signoff": bool(project.get("signoff_cycle")),
            # Not a stage. A window opened before word links were removed takes a project that does not say
            # this to link its words, and would ask for links that are no longer made.
            "word_matching": False,
        }

    def enqueue_processing_in(
        self,
        db,
        project_id: str,
        source_edition_id: str,
        edition_ids: list[str],
        *,
        auto_process: bool = True,
        automatic: bool = True,
        max_parallel_segments: int = 1,
        processing=None,
    ):
        job_id, timestamp = identity("job_"), now()
        source, _ = self.r.entity(db, source_edition_id, SourceEdition, "source_edition")
        payload = {
            "schema_version": 1,
            "source_edition_id": source_edition_id,
            "text_version_id": source.active_text_version_id,
            "edition_ids": edition_ids,
        }
        project, _ = self.r.entity(db, project_id, Project, "project")
        if project.golden_preparation_id:
            fail("SOURCE_PREPARATION", "Finish the Golden Edition before starting translation.", 409)
        paused = not auto_process or (automatic and not self.pipeline_settings(db, project)["auto_translate"])
        state = "paused" if paused else "queued"
        payload["automatic"] = automatic
        if paused and automatic:
            payload["pipeline_paused"] = True
        processing = processing or current_processing(project.processing)
        if processing is not None:
            payload["processing"] = processing.model_dump()
        if max_parallel_segments != 1:
            payload["max_parallel_segments"] = max_parallel_segments
        db.execute(
            "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                project_id,
                identity("run_"),
                "pipeline",
                json_bytes(payload).decode(),
                state,
                None,
                None,
                timestamp,
                timestamp,
            ),
        )
        self.w.audit(
            db,
            project_id,
            "pipeline.queued" if auto_process else "pipeline.paused",
            {"job_id": job_id, **payload},
        )
        return job_id

    def create(
        self,
        request: ProjectCreate,
        operation_id: str,
        imported: Imported | None = None,
        *,
        db=None,
        golden_preparation_id: str | None = None,
        finish_setup=None,
    ) -> dict:
        from .dictionary_access import KEY, require_user, validate

        def receipt(data):
            if golden_preparation_id is None:
                return data
            return {"request": data, "golden_preparation_id": golden_preparation_id}

        payload = receipt(request.model_dump())

        def replay(connection):
            try:
                return self.r.operation(connection, operation_id, payload)
            except KanavaError as exc:
                if exc.code != "IDEMPOTENCY_CONFLICT":
                    raise
                # A project made while each project chose whether to link words recorded that choice in its
                # receipt when it was off. A retry of that creation no longer states it.
                return self.r.operation(
                    connection, operation_id, receipt({**request.model_dump(), "word_matching": False})
                )

        if request.reference_dictionaries:
            require_user()
        if (request.text is None) == (request.url is None):
            fail("SCHEMA_INVALID", "Provide either pasted source text or one Lotsawa House URL.")
        if request.preserve_source_lines and request.text is None:
            fail("SCHEMA_INVALID", "Keeping source line breaks requires pasted text.")
        # Exact retries return the original result before making another network request.
        with self.r.connection() if db is None else nullcontext(db) as read_db:
            previous = replay(read_db)
            if previous is not None and finish_setup is None:
                return previous
        if previous is None and imported is None:
            imported = fetch_lotsawa(request.url) if request.url is not None else pasted(request.text)
        with self.r.transaction() if db is None else nullcontext(db) as db:
            previous = replay(db)
            if previous is not None:
                return finish_setup(db, previous) if finish_setup else previous
            version, import_record = self.create_source_in(
                db,
                imported,
                None,
                "Initial source import",
                preserve_source_lines=request.preserve_source_lines,
            )
            project_id, source_id = identity("project_"), identity("source_edition_")
            validate(self.r, db, request.reference_dictionaries, project=True)
            if request.reference_dictionaries:
                self.r.save_setting(db, project_id, KEY, {'sources': request.reference_dictionaries}, 0)
            source = SourceEdition(
                source_edition_id=source_id,
                project_id=project_id,
                name="Original source",
                parent_source_edition_id=None,
                base_text_version_id=version.text_version_id,
                active_text_version_id=version.text_version_id,
                is_original=True,
                created_at=now(),
            )
            project = Project(
                project_id=project_id,
                title=request.title.strip() or imported.title or "Untitled text",
                author=request.author or imported.author,
                original_import_id=import_record.import_id,
                processing=request.processing,
                approach=request.approach,
                auto_fix=request.auto_fix,
                auto_translate=request.auto_translate,
                auto_review=request.auto_review,
                final_edit_cycle=identity("cycle_") if request.final_edit else None,
                signoff_cycle=identity("cycle_") if request.prepare_signoff else None,
                selected_source_edition_id=source_id,
                golden_preparation_id=golden_preparation_id,
                word_matching=False,  # Retained field: see Project.word_matching.
                created_at=now(),
                updated_at=now(),
            )
            self.r.put_entity(db, project_id, "project", project, 0, project_id)
            self.r.put_entity(db, source_id, "source_edition", source, 0, project_id)
            if finish_setup is None:
                default_policies, _ = self.r.setting(db, "global", "shared_policies")
                if not default_policies:
                    shared = db.execute(
                        "SELECT id, json_extract(data, '$.selected_only') FROM entities "
                        "WHERE kind='policy' AND project_id IS NULL "
                        "AND json_extract(data, '$.scope')='global' AND json_extract(data, '$.active')=1 "
                        "ORDER BY id"
                    ).fetchall()
                    # Preserve the live library default unless it would omit a shared collection.
                    if any(selected_only for _, selected_only in shared):
                        default_policies = [policy_id for policy_id, _ in shared]
                if default_policies:
                    self.r.save_setting(db, project_id, "shared_policies", default_policies, 0)
            editions = self.default_editions(db, project, source, request.target_language)
            result = {
                "project": project.model_dump(),
                "source_edition": source.model_dump(),
                "editions": [e.model_dump() for e in editions],
                "job_id": None
                if golden_preparation_id
                else self.enqueue_processing_in(
                    db,
                    project_id,
                    source_id,
                    [e.translation_edition_id for e in editions],
                    auto_process=request.auto_process,
                    max_parallel_segments=request.max_parallel_segments,
                ),
            }
            self.r.finish_operation(db, operation_id, payload, result, project_id=project_id)
            return finish_setup(db, result) if finish_setup else result

    def add_edition(self, project_id: str, request: EditionCreate, operation_id: str):
        payload = {"project_id": project_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            try:
                previous = self.r.operation(db, operation_id, payload)
            except KanavaError as exc:
                # An edition made while editions had a purpose recorded it in its receipt: the one its
                # request named, which a window or agent started then still sends, or "custom".
                if exc.code != "IDEMPOTENCY_CONFLICT":
                    raise
                recorded = {**request.model_dump(), "purpose": request.purpose or "custom"}
                previous = self.r.operation(db, operation_id, {"project_id": project_id, "request": recorded})
            if previous is not None:
                return previous
            self.r.entity(db, project_id, Project, "project")
            edition = self.add_edition_in(db, project_id, request)
            result = {
                "edition": edition.model_dump(),
                "job_id": self.enqueue_processing_in(
                    db, project_id, edition.source_edition_id, [edition.translation_edition_id]
                ),
            }
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def derive_source(
        self,
        source_id: str,
        text: str,
        name: str,
        reason: str,
        expected_version: int,
        operation_id: str,
        proposals: list[SegmentProposal] | None = None,
        *,
        db=None,
        golden_edition_ref: str | None = None,
    ) -> dict:
        if not name.strip() or not reason.strip():
            fail("SCHEMA_INVALID", "Source editions need a name and an explanation of the changes.")
        payload = {
            "source_id": source_id,
            "text": text,
            "name": name,
            "reason": reason,
            "expected_version": expected_version,
            "proposals": [p.model_dump() for p in proposals] if proposals else None,
        }
        if golden_edition_ref:
            payload["golden_edition_ref"] = golden_edition_ref
        imported = pasted(text, "source_edit")
        with self.r.transaction() if db is None else nullcontext(db) as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            parent, entity_version = self.r.entity(db, source_id, SourceEdition, "source_edition")
            if entity_version != expected_version:
                fail("REVISION_CONFLICT", "The source edition changed since it was opened.", 409)
            version, record = self.create_source_in(
                db, imported, parent.active_text_version_id, reason, golden_edition_ref=golden_edition_ref
            )
            child = SourceEdition(
                source_edition_id=identity("source_edition_"),
                project_id=parent.project_id,
                name=name,
                parent_source_edition_id=source_id,
                base_text_version_id=parent.active_text_version_id,
                active_text_version_id=version.text_version_id,
                is_original=False,
                created_at=now(),
            )
            self.r.put_entity(db, child.source_edition_id, "source_edition", child, 0, parent.project_id)
            self.w.audit(
                db,
                child.source_edition_id,
                "source.derived",
                {
                    "parent_source_edition_id": source_id,
                    "parent_text_version_id": parent.active_text_version_id,
                    "text_version_id": version.text_version_id,
                    "reason": reason,
                    "import_id": record.import_id,
                },
            )
            if proposals is not None:
                provenance = self.r.artifact(
                    db,
                    {
                        "schema_version": 1,
                        "actor": editor_actor(),
                        "reason": reason,
                        "operation_id": operation_id,
                        "proposals": [p.model_dump() for p in proposals],
                    },
                )
                segments, parts = materialize_segments(version, proposals)
                self.w.freeze(
                    db,
                    Manifest(
                        text_version_id=version.text_version_id,
                        source_sha256=version.source_sha256,
                        segmentation_profile_ref=self.w.segmentation_ref,
                        provenance_ref=provenance,
                        segments=segments,
                        source_parts=parts,
                        created_at=now(),
                    ),
                )
            project, project_version = self.r.entity(db, parent.project_id, Project, "project")
            if golden_edition_ref:
                project.golden_preparation_id = None
            project.selected_source_edition_id, project.updated_at = child.source_edition_id, now()
            self.r.put_entity(db, project.project_id, "project", project, project_version, project.project_id)
            editions = []
            for previous_edition in self.r.entities(db, "translation_edition", parent.project_id):
                if (
                    previous_edition["source_edition_id"] == source_id
                    and previous_edition["text_version_id"] == parent.active_text_version_id
                    and not previous_edition["archived"]
                ):
                    edition = self.add_edition_in(
                        db,
                        parent.project_id,
                        EditionCreate(
                            name=previous_edition["name"],
                            language=previous_edition["target_language"],
                            source_edition_id=child.source_edition_id,
                            text_version_id=version.text_version_id,
                            parent_edition_id=previous_edition["translation_edition_id"],
                        ),
                    )
                    # Its own glossary and guidelines govern the new edition before any translation is queued.
                    self.copy_edition_policies(
                        db,
                        previous_edition["translation_edition_id"],
                        edition.translation_edition_id,
                        parent.project_id,
                    )
                    editions.append(edition)
            result = {
                "source_edition": child.model_dump(),
                "editions": [e.model_dump() for e in editions],
                "job_id": self.enqueue_processing_in(
                    db,
                    parent.project_id,
                    child.source_edition_id,
                    [e.translation_edition_id for e in editions],
                    auto_process=golden_edition_ref is None,
                ),
            }
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def copy_edition_policies(self, db, parent_id: str, edition_id: str, project_id: str):
        (
            """Give a new edition exact copies of its parent edition's own collections, each linked to the """
            "copied revision."
        )
        for policy in self.r.entities(db, "policy", project_id):
            if policy["scope"] == "edition" and policy["scope_id"] == parent_id:
                parent_ref = self.r.reference(
                    db,
                    db.execute(
                        "SELECT record_id FROM entities WHERE id=?", (policy["policy_id"],)
                    ).fetchone()[0],
                )
                policy.pop("entity_version", None)
                policy.update(
                    policy_id=identity("policy_"), scope_id=edition_id, revision=1, updated_at=now()
                )
                self.r.put_entity(db, policy["policy_id"], "policy", policy, 0, project_id)
                self.w.audit(
                    db,
                    policy["policy_id"],
                    "policy.copied",
                    {"parent_policy_ref": parent_ref, "parent_edition_id": parent_id},
                )

    def segment(
        self,
        version_id: str,
        proposals: list[SegmentProposal],
        provenance_ref: str,
        operation_id: str | None = None,
        guard=None,
    ) -> str:
        payload = {
            "version_id": version_id,
            "proposals": [p.model_dump() for p in proposals],
            "provenance_ref": provenance_ref,
        }
        with self.r.transaction() as db:
            if guard:
                guard(db)
            if operation_id:
                prior = self.r.operation(db, operation_id, payload)
                if prior is not None:
                    return prior["manifest_ref"]
            version = self.w.version(db, version_id)
            segments, parts = materialize_segments(version, proposals)
            result = self.w.freeze(
                db,
                Manifest(
                    text_version_id=version_id,
                    source_sha256=version.source_sha256,
                    segmentation_profile_ref=self.w.segmentation_ref,
                    provenance_ref=provenance_ref,
                    segments=segments,
                    source_parts=parts,
                    created_at=now(),
                ),
            )
            if operation_id:
                self.r.finish_operation(db, operation_id, payload, {"manifest_ref": result})
            return result

    def ensure_words(self, version_id: str, segment_id: int, *, guard=None, db=None) -> TokenSnapshot:
        if db is not None:  # Within the caller's transaction.
            if existing := self.w.latest_source_snapshot(db, version_id, segment_id):
                return existing
            chunks, dictionary = word_chunks(self.w.segment(db, version_id, segment_id).source_text)
            profile_ref = retain_profile(self.r, db, dictionary)
            return self.tokenize(
                version_id, segment_id, chunks, profile_ref, provider="botok", profile_ref=profile_ref, db=db
            )
        with self.r.connection() as db:
            if existing := self.w.latest_source_snapshot(db, version_id, segment_id):
                return existing
            segment = self.w.segment(db, version_id, segment_id)
        chunks, dictionary = word_chunks(segment.source_text)
        with self.r.transaction() as db:
            if guard:
                guard(db)
            if existing := self.w.latest_source_snapshot(db, version_id, segment_id):
                return existing
            profile_ref = retain_profile(self.r, db, dictionary)
            return self.tokenize(
                version_id, segment_id, chunks, profile_ref, provider="botok", profile_ref=profile_ref, db=db
            )

    def tokenize(
        self,
        version_id: str,
        segment_id: int,
        chunks: list[str],
        provenance_ref: str,
        provider: str = "ai",
        profile_ref: str | None = None,
        operation_id: str | None = None,
        guard=None,
        *,
        db=None,
    ) -> TokenSnapshot:
        payload = {
            "version_id": version_id,
            "segment_id": segment_id,
            "chunks": chunks,
            "provenance_ref": provenance_ref,
            "provider": provider,
            "profile_ref": profile_ref,
        }
        with nullcontext(db) if db is not None else self.r.transaction() as db:
            if guard:
                guard(db)
            if operation_id:
                prior = self.r.operation(db, operation_id, payload)
                if prior is not None:
                    return TokenSnapshot.model_validate(prior)
            segment = self.w.segment(db, version_id, segment_id)
            _, manifest_ref = self.w.manifest(db, version_id)
            current = self.w.latest_source_snapshot(db, version_id, segment_id)
            snapshot = TokenSnapshot(
                token_snapshot_id=identity("tokens_"),
                text_version_id=version_id,
                manifest_hash=manifest_ref,
                segment_id=segment_id,
                text_sha256=segment.source_sha256,
                side="source",
                language="bo",
                provider=provider,
                profile_ref=profile_ref or self.w.source_tokenizer_ref,
                character_profile_ref=self.w.character_ref,
                provenance_ref=provenance_ref,
                tokens=tokens_from_chunks(segment.source_text, chunks, self.w.character(db)),
                created_at=now(),
            )
            self.w.snapshot(db, snapshot, segment.source_text)
            if current is None or provider == "human":
                _, preference_version = self.r.setting(db, version_id, f"source_tokens:{segment_id}", None)
                self.r.save_setting(
                    db,
                    version_id,
                    f"source_tokens:{segment_id}",
                    {"snapshot_id": snapshot.token_snapshot_id},
                    preference_version,
                )
            self.w.audit(
                db,
                version_id,
                "source.tokens.created",
                {"snapshot_id": snapshot.token_snapshot_id, "segment_id": segment_id, "provider": provider},
            )
            if operation_id:
                self.r.finish_operation(db, operation_id, payload, snapshot.model_dump())
            return snapshot
