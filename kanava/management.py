"""Independent edition lifecycle, source comparison and portable workspace choices."""

from __future__ import annotations

from contextlib import nullcontext

from .contracts import AutoFixSettings, DraftSave, Mark, Project, SourceEdition
from .errors import fail
from .integrity import digest, json_bytes
from .projects import PROCESSING_PRIORITY
from .storage import SHARED_PROJECT, identity, now


class Management:
    def __init__(self, services):
        self.s = services
        self.w, self.r = services.workspace, services.workspace.repo

    def content_hash(self, db, edition_id):
        heads = [
            tuple(row)
            for row in db.execute(
                'SELECT segment_id,record_id FROM heads WHERE edition_id=? ORDER BY segment_id', (edition_id,)
            )
        ]
        drafts = [
            tuple(row)
            for row in db.execute(
                'SELECT segment_id,record_id FROM drafts WHERE edition_id=? ORDER BY segment_id',
                (edition_id,),
            )
        ]
        return digest(json_bytes({'heads': heads, 'drafts': drafts}))

    def edition_summary(self, edition_id):
        with self.r.connection() as db:
            edition, version = self.r.entity(db, edition_id, kind='translation_edition')
            return {
                'edition': {**edition, 'entity_version': version},
                'content_hash': self.content_hash(db, edition_id),
                'accepted': db.execute(
                    'SELECT count(*) FROM heads WHERE edition_id=?', (edition_id,)
                ).fetchone()[0],
                'drafts': db.execute(
                    'SELECT count(*) FROM drafts WHERE edition_id=?', (edition_id,)
                ).fetchone()[0],
            }

    def update_project(self, project_id, request):
        payload = {'project_id': project_id, 'request': request.model_dump()}
        backfill = None
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            project, version = self.r.entity(db, project_id, Project, 'project')
            if not request.title.strip():
                fail('SCHEMA_INVALID', 'The project needs a title.')
            if version != request.expected_version:
                fail('REVISION_CONFLICT', 'The project changed in another window.', 409)
            if SHARED_PROJECT.get() and request.archived != project.archived:
                fail('PROJECT_OWNER_REQUIRED', 'Only the owner can archive or restore the project.', 403)
            for name in ('title', 'author', 'description', 'archived'):
                setattr(project, name, getattr(request, name))
            if request.processing is not None:
                project.processing = request.processing
            if request.approach is not None:
                project.approach = request.approach
            was_fixing = bool(project.auto_fix and project.auto_fix.enabled)
            if request.auto_fix is not None:
                project.auto_fix = request.auto_fix
            fixing = bool(project.auto_fix and project.auto_fix.enabled)
            project.updated_at = now()
            saved = self.r.put_entity(db, project_id, 'project', project, version, project_id)
            if fixing != was_fixing and not (fixing and project.archived):
                backfill = self.s.pipeline.backfills.switched(db, project_id, 'auto_fix', fixing)
            result = {**project.model_dump(), 'entity_version': saved}
            self.r.finish_operation(db, request.operation_id, payload, result)
        if backfill:
            self.s.pipeline.backfills.start(backfill)
            self.s.pipeline.wake.set()
        return result

    def set_processing_priority(self, project_id, request, operation_id):
        if SHARED_PROJECT.get():
            fail('PROJECT_OWNER_REQUIRED', 'Only the project owner can change processing priority.', 403)
        payload = {'project_id': project_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            if (prior := self.r.operation(db, operation_id, payload)) is not None:
                return prior
            project, _ = self.r.entity(db, project_id, Project, 'project')
            if request.enabled and project.archived:
                fail('PROJECT_ARCHIVED', 'Restore this project to prioritize its processing.', 409)
            current, version = self.s.projects.processing_priority(db)
            if version != request.expected_version:
                fail('REVISION_CONFLICT', 'Processing priority changed in another window.', 409)
            selected = project_id if request.enabled else (None if current == project_id else current)
            if current != selected:
                version = self.r.save_setting(
                    db, 'global', PROCESSING_PRIORITY, {'project_id': selected}, version
                )
                self.w.audit(db, project_id, 'processing.priority_changed', {'enabled': request.enabled})
            result = {'enabled': selected == project_id, 'version': version}
            self.r.finish_operation(db, operation_id, payload, result)
            self.r.after_commit(db, self.s.pipeline.wake.set)
            return result

    def update_pipeline(self, project_id, request):
        payload = {'project_id': project_id, 'request': request.model_dump()}
        backfill = None
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            project, version = self.r.entity(db, project_id, Project, 'project')
            if project.archived:
                fail('PROJECT_ARCHIVED', 'Restore this project to change its pipeline.', 409)
            before = self.s.projects.pipeline_settings(db, project)
            stage, enabled = request.stage, request.enabled
            if before[stage] != enabled:
                if stage == 'auto_fix':
                    project.auto_fix = (project.auto_fix or AutoFixSettings()).model_copy(
                        update={'enabled': enabled}
                    )
                elif stage == 'final_edit':
                    project.final_edit_cycle = identity('cycle_') if enabled else None
                elif stage == 'prepare_signoff':
                    project.signoff_cycle = identity('cycle_') if enabled else None
                else:
                    setattr(project, stage, enabled)
                project.updated_at = now()
                version = self.r.put_entity(db, project_id, 'project', project, version, project_id)
                backfill = self.s.pipeline.automation_changed(db, project, stage, enabled)
            if stage == 'final_edit' and enabled:
                self.s.pipeline.final_edits.resume_restored_cycle(db, project_id, project.final_edit_cycle)
            if stage == 'prepare_signoff' and enabled:
                self.s.pipeline.signoff.resume_restored_cycle(db, project_id, project.signoff_cycle)
            result = {
                'pipeline': self.s.projects.pipeline_settings(db, project),
                'project': {**project.model_dump(), 'entity_version': version},
            }
            self.r.finish_operation(db, request.operation_id, payload, result)
        if backfill:
            # The switch has committed. Its backfill continues in bounded chunks of its own.
            self.s.pipeline.backfills.start(backfill)
        self.s.pipeline.wake.set()
        return result

    def update_edition(self, edition_id, request, *, db=None):
        payload = {'edition_id': edition_id, 'request': request.model_dump()}
        with self.r.transaction() if db is None else nullcontext(db) as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            edition, version = self.r.entity(db, edition_id, kind='translation_edition')
            if version != request.expected_version:
                fail('REVISION_CONFLICT', 'The edition changed in another window.', 409)
            if not request.name.strip():
                fail('SCHEMA_INVALID', 'The edition needs a name.')
            if SHARED_PROJECT.get() and request.archived != edition.get('archived', False):
                fail('PROJECT_OWNER_REQUIRED', 'Only the owner can archive or restore the edition.', 403)
            restored = edition.get('archived') and not request.archived
            edition.update(name=request.name.strip(), archived=request.archived)
            saved = self.r.put_entity(
                db, edition_id, 'translation_edition', edition, version, edition['project_id']
            )
            if restored:
                self.s.pipeline.backfills.restored(db, edition['project_id'], edition_id)
            result = {**edition, 'entity_version': saved}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def duplicate(self, edition_id, request):
        payload = {'edition_id': edition_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            parent, version = self.r.entity(db, edition_id, kind='translation_edition')
            if (
                version != request.expected_version
                or self.content_hash(db, edition_id) != request.expected_content_hash
            ):
                fail(
                    'REVISION_CONFLICT', 'The edition or its text changed after the duplication preview.', 409
                )
            if not request.name.strip():
                fail('SCHEMA_INVALID', 'The new edition needs a name.')
            # A copy can bind an older source. Never relabel it as the current source.
            new_id = identity('edition_')
            edition = {
                # A copy is one more translation: it leaves behind a purpose retained on an older edition, and
                # what took that edition's place.
                **{key: value for key, value in parent.items() if key not in {'purpose', 'continued_by'}},
                'translation_edition_id': new_id,
                'name': request.name.strip(),
                'parent_edition_id': edition_id,
                'archived': False,
                'created_at': now(),
            }
            self.r.put_entity(db, new_id, 'translation_edition', edition, 0, parent['project_id'])
            self.s.projects.copy_edition_policies(db, edition_id, new_id, parent['project_id'])
            copied = 0
            if request.mode == 'drafts':
                segments = db.execute(
                    'SELECT segment_id FROM heads WHERE edition_id=? UNION '
                    'SELECT segment_id FROM drafts WHERE edition_id=? ORDER BY segment_id',
                    (edition_id, edition_id),
                ).fetchall()
                for row in segments:
                    segment_id = row[0]
                    draft = self.w.draft(db, edition_id, segment_id)
                    head = self.w.head(db, edition_id, segment_id)
                    text = draft['text'] if draft else head['target_text']
                    marks = draft['marks'] if draft else self.s.editor.retained_marks(db, head)
                    record_id = (
                        db.execute(
                            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?',
                            (edition_id, segment_id),
                        ).fetchone()[0]
                        if draft
                        else head['pair_revision_id']
                    )
                    provenance = self.r.artifact(
                        db,
                        {
                            'schema_version': 1,
                            'kind': 'edition_duplication',
                            'parent_edition_id': edition_id,
                            'source_record_ref': self.r.reference(db, record_id),
                            'source_record_id': record_id,
                            'operation_id': request.operation_id,
                        },
                    )
                    self.s.editor.save_in(
                        db,
                        new_id,
                        segment_id,
                        DraftSave(
                            operation_id=identity('duplicate_draft_'),
                            client_id=request.client_id,
                            expected_sequence=0,
                            expected_parent_revision=0,
                            text=text,
                            source_token_snapshot_id=(draft or head).get('source_token_snapshot_id'),
                            marks=[Mark.model_validate(m) for m in marks],
                            origin='memory_reuse',
                            provenance_ref=provenance,
                        ),
                    )
                    copied += 1
            result = {
                'edition': {**edition, 'entity_version': 1},
                'copied_drafts': copied,
                'ready_marks_copied': 0,
                'accepted_revisions_copied': 0,
            }
            self.r.event(
                db,
                new_id,
                'edition.duplicated',
                {
                    'parent_edition_id': edition_id,
                    'parent_content_hash': request.expected_content_hash,
                    'mode': request.mode,
                    'copied_drafts': copied,
                },
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def language(self, project_id, request):
        payload = {'project_id': project_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            project, _ = self.r.entity(db, project_id, Project, 'project')
            source, _ = self.r.entity(db, request.source_edition_id, SourceEdition, 'source_edition')
            if (
                source.project_id != project_id
                or source.archived
                or source.active_text_version_id != request.expected_text_version_id
            ):
                fail('TARGET_STALE', 'Select this project’s current source edition.', 409)
            language = request.language.lower()
            if db.execute(
                "SELECT 1 FROM entities WHERE kind='language_version' AND project_id=? "
                "AND lower(json_extract(data,'$.language'))=?",
                (project_id, language),
            ).fetchone():
                fail(
                    'REVISION_CONFLICT',
                    'This language already exists. Add an edition within it instead.',
                    409,
                )
            self.w.target_profile(db, language)
            editions = self.s.projects.default_editions(db, project, source, language)
            result = {
                'editions': [e.model_dump() for e in editions],
                'job_id': self.s.projects.enqueue_processing_in(
                    db, project_id, source.source_edition_id, [e.translation_edition_id for e in editions]
                ),
            }
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def preferences(self, project_id, request=None):
        from .completion_contracts import WorkspacePreferences

        with self.r.transaction() if request is not None else self.r.connection() as db:
            if request is None:
                db.execute('BEGIN')
            self.r.entity(db, project_id, Project, 'project')
            key = self.r.personal_key('workspace')
            data, version = self.r.setting(db, project_id, key, {})
            if request is not None:
                prefs = request.preferences
                if prefs.editionId and self.w.edition(db, prefs.editionId).project_id != project_id:
                    fail('TARGET_MISMATCH', 'The workspace edition belongs to another project.')
                if prefs.projectSourceId:
                    source, _ = self.r.entity(db, prefs.projectSourceId, SourceEdition, 'source_edition')
                    if source.project_id != project_id:
                        fail('TARGET_MISMATCH', 'The workspace source belongs to another project.')
                    if prefs.projectSourceVersion:
                        pending = [source.active_text_version_id, source.base_text_version_id]
                        owned = set()
                        while pending:
                            candidate = pending.pop()
                            if candidate in owned:
                                continue
                            owned.add(candidate)
                            parent = self.w.version(db, candidate).parent_text_version_id
                            if parent:
                                pending.append(parent)
                        if prefs.projectSourceVersion not in owned:
                            fail('TARGET_MISMATCH', 'The workspace version belongs to another source.')
                elif prefs.projectSourceVersion:
                    fail('TARGET_MISMATCH', 'A workspace source version requires its source edition.')
                if prefs.sourceDraftId:
                    draft, _ = self.r.entity(db, prefs.sourceDraftId, kind='source_draft')
                    if draft['project_id'] != project_id:
                        fail('TARGET_MISMATCH', 'The workspace draft belongs to another project.')
                data = prefs.model_dump()
                version = self.r.save_setting(db, project_id, key, data, request.expected_version)
            preferences = WorkspacePreferences.model_validate(data)
            if preferences.editionId:
                # Splitting or merging passages gave the translation another edition: it opens there.
                preferences.editionId = self.w.latest_edition(
                    db, preferences.editionId
                ).translation_edition_id
            return {'preferences': preferences.model_dump(), 'version': version}

    def source_comparison(self, project_id, version_id, after=0, limit=40):
        with self.r.connection() as db:
            self.r.entity(db, project_id, Project, 'project')
            pending = [
                v
                for row in self.r.entities(db, 'source_edition', project_id)
                for v in [row['active_text_version_id'], row['base_text_version_id']]
            ]
            owned = set()
            while pending:
                value = pending.pop()
                if value in owned:
                    continue
                owned.add(value)
                parent = self.w.version(db, value).parent_text_version_id
                if parent:
                    pending.append(parent)
            if version_id not in owned:
                fail('TARGET_MISMATCH', 'This source version belongs to another project.')
            version = self.w.version(db, version_id)
            if not version.parent_text_version_id:
                return {
                    'parent_text_version_id': None,
                    'child_text_version_id': version_id,
                    'entries': [],
                    'next_after': None,
                    'total': 0,
                }
            setting, _ = self.r.setting(db, version_id, 'source_lineage', None)
            lineage = self.r.document(db, setting['lineage_ref']) if setting else None
            entries = lineage['entries'] if lineage else []
            start, count = max(0, after), max(1, min(100, limit))
            selected = []
            for entry in entries[start : start + count]:
                row = {**entry, 'parent': [], 'child': []}
                for side, source_id in [('parent', version.parent_text_version_id), ('child', version_id)]:
                    row[side] = [
                        self.w.segment(db, source_id, sid).model_dump()
                        for sid in entry[side + '_segment_ids']
                    ]
                selected.append(row)
            if not lineage:
                parent = self.w.version(db, version.parent_text_version_id)
                width = 4000
                selected = [
                    {
                        'relation': 'unmapped_versions',
                        'source_start': start,
                        'parent_text': parent.source_text[start : start + width],
                        'child_text': version.source_text[start : start + width],
                    }
                ]
                total, end = max(len(parent.source_text), len(version.source_text)), start + width
            else:
                total, end = len(entries), start + count
            return {
                'parent_text_version_id': version.parent_text_version_id,
                'child_text_version_id': version_id,
                'entries': selected,
                'total': total,
                'next_after': end if end < total else None,
                'lineage_ref': setting['lineage_ref'] if setting else None,
            }
