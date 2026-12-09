"""Bibliography, witnesses, annotation history and exact Pedurma draft application."""

from __future__ import annotations

from urllib.parse import urlsplit

from .contracts import AnnotationInput, AnnotationSave, Project, SourceDraft, SourceEdition, SourcePassageEdit
from .errors import fail
from .integrity import digest
from .storage import editor_actor, identity, now


class Editorial:
    def __init__(self, services):
        self.s = services
        self.w, self.r = services.workspace, services.workspace.repo

    def _entity_ref(self, db, entity_id):
        row = db.execute('SELECT record_id FROM entities WHERE id=?', (entity_id,)).fetchone()
        if not row:
            fail('NOT_FOUND', 'This note or reference is no longer available.', 404)
        return self.r.reference(db, row[0])

    def save_reference(self, project_id, reference_id, request):
        payload = {'project_id': project_id, 'reference_id': reference_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            self.r.entity(db, project_id, Project, 'project')
            if not request.reference.title.strip():
                fail('SCHEMA_INVALID', 'A bibliography reference needs a title.')
            scheme = urlsplit(request.reference.url).scheme.lower()
            if scheme and scheme not in {'http', 'https', 'doi', 'file'}:
                fail('SCHEMA_INVALID', 'Use a web URL, DOI, or local file reference.')
            if request.expected_version:
                current, _ = self.r.entity(db, reference_id, kind='bibliography')
                if current['project_id'] != project_id:
                    fail('TARGET_MISMATCH', 'The reference belongs to another project.')
            value = {
                'schema_version': 1,
                'reference_id': reference_id,
                'project_id': project_id,
                'reference': request.reference.model_dump(),
                'active': request.active,
                'actor': editor_actor(),
                'updated_at': now(),
            }
            version = self.r.put_entity(
                db, reference_id, 'bibliography', value, request.expected_version, project_id
            )
            result = {**value, 'entity_version': version}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def save_witness(self, project_id, witness_id, request):
        payload = {'project_id': project_id, 'witness_id': witness_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            self.r.entity(db, project_id, Project, 'project')
            siglum = request.siglum.strip()
            if not siglum:
                fail('SCHEMA_INVALID', 'A witness needs a siglum.')
            duplicate = db.execute(
                "SELECT id FROM entities WHERE project_id=? AND kind='witness' AND id!=? "
                "AND json_extract(data,'$.siglum_key')=?",
                (project_id, witness_id, siglum.casefold()),
            ).fetchone()
            if duplicate:
                fail('WITNESS_CONFLICT', 'This project already has that witness siglum.', 409)
            reference_ref = None
            if request.reference_id:
                ref, _ = self.r.entity(db, request.reference_id, kind='bibliography')
                if ref['project_id'] != project_id:
                    fail('TARGET_MISMATCH', 'The witness reference belongs to another project.')
                reference_ref = self._entity_ref(db, request.reference_id)
            if request.expected_version:
                old, _ = self.r.entity(db, witness_id, kind='witness')
                if old['project_id'] != project_id:
                    fail('TARGET_MISMATCH', 'The witness belongs to another project.')
            value = {
                'schema_version': 1,
                'witness_id': witness_id,
                'project_id': project_id,
                'siglum': siglum,
                'siglum_key': siglum.casefold(),
                'description': request.description,
                'reference_id': request.reference_id,
                'reference_ref': reference_ref,
                'active': request.active,
                'actor': editor_actor(),
                'updated_at': now(),
            }
            version = self.r.put_entity(
                db, witness_id, 'witness', value, request.expected_version, project_id
            )
            result = {**value, 'entity_version': version}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def resources(self, project_id, kind, before=0, limit=40):
        if kind not in {'bibliography', 'witness'}:
            fail('SCHEMA_INVALID', 'Choose bibliography or witnesses.')
        with self.r.connection() as db:
            self.r.entity(db, project_id, Project, 'project')
            count = max(1, min(100, limit))
            rows = db.execute(
                'SELECT rowid,id FROM entities WHERE project_id=? AND kind=? '
                'AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?',
                (project_id, kind, before, before, count + 1),
            ).fetchall()
            entries = []
            for row in rows[:count]:
                value, version = self.r.entity(db, row['id'], kind=kind)
                entries.append({**value, 'entity_version': version})
            return {
                'entries': entries,
                'next_before': rows[count - 1]['rowid'] if len(rows) > count else None,
            }

    def describe_note(self, db, annotation, version):
        status = 'project' if not annotation['anchor_ref'] else 'attached'
        if annotation['anchor_side'] == 'target':
            draft = self.w.draft(db, annotation['translation_edition_id'], annotation['segment_id'])
            head = self.w.head(db, annotation['translation_edition_id'], annotation['segment_id'])
            text = draft['text'] if draft else head['target_text'] if head else ''
            if digest(text) != annotation['anchor_text_sha256']:
                status = 'unresolved'
        return {**annotation, 'entity_version': version, 'anchor_status': status}

    def note(self, project_id, annotation_id):
        with self.r.connection() as db:
            note, version = self.r.entity(db, annotation_id, kind='annotation')
            if note['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'This note belongs to another project.')
            return self.describe_note(db, note, version)

    def notes(self, project_id, *, kind=None, state=None, query='', before=0, limit=40, segment_id=None):
        if kind not in {None, 'research', 'editorial', 'pedurma'} or state not in {
            None,
            'open',
            'resolved',
            'completed',
            'closed',
        }:
            fail('SCHEMA_INVALID', 'Choose a valid note filter.')
        if len(query) > 1000:
            fail('SCHEMA_INVALID', 'Use a query of at most 1,000 characters.')
        clauses, args = ["project_id=?", "kind='annotation'"], [project_id]
        if kind:
            clauses.append("json_extract(data,'$.type')=?")
            args.append(kind)
        if state in {'completed', 'resolved'}:
            clauses.append("json_extract(data,'$.state') IN ('completed','resolved')")
        elif state:
            clauses.append("json_extract(data,'$.state')=?")
            args.append(state)
        if segment_id is not None:
            clauses.append(
                "(json_extract(data,'$.segment_id')=? OR EXISTS(SELECT 1 FROM json_each(data,"
                "'$.additional_segments') WHERE value=?))"
            )
            args.extend([segment_id, segment_id])
        if query:
            clauses.append(
                "instr(json_extract(data,'$.body') || char(10) || "
                "coalesce(json_extract(data,'$.raw_apparatus'),'') || char(10) || "
                "coalesce(json_extract(data,'$.anchor_text'),''),?)>0"
            )
            args.append(query)
        with self.r.connection() as db:
            self.r.entity(db, project_id, Project, 'project')
            where, count = ' AND '.join(clauses), max(1, min(100, limit))
            total = db.execute('SELECT count(*) FROM entities WHERE ' + where, args).fetchone()[0]
            rows = db.execute(
                'SELECT rowid,id FROM entities WHERE '
                + where
                + ' AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?',
                [*args, before, before, count + 1],
            ).fetchall()
            entries = [
                self.describe_note(db, *self.r.entity(db, row['id'], kind='annotation'))
                for row in rows[:count]
            ]
            return {
                'entries': entries,
                'total': total,
                'next_before': rows[count - 1]['rowid'] if len(rows) > count else None,
            }

    def history(self, project_id, entity_id, before=0, limit=30):
        with self.r.connection() as db:
            row = db.execute('SELECT kind,project_id FROM entities WHERE id=?', (entity_id,)).fetchone()
            if (
                not row
                or row['kind'] not in {'annotation', 'bibliography', 'witness'}
                or row['project_id'] != project_id
            ):
                fail('TARGET_MISMATCH', 'The editorial history belongs to another project.')
            count = max(1, min(100, limit))
            rows = db.execute(
                'SELECT sequence,artifact_ref,created_at FROM events WHERE entity_id=? AND kind=? '
                'AND (?=0 OR sequence<?) ORDER BY sequence DESC LIMIT ?',
                (entity_id, row['kind'] + '.saved', before, before, count + 1),
            ).fetchall()
            entries = []
            for item in rows[:count]:
                event = self.r.document(db, item['artifact_ref'])
                value = self.r.load(db, event['record_id'], kind=row['kind'])
                entries.append(
                    {
                        'sequence': item['sequence'],
                        'entity_version': event['version'],
                        'record_ref': self.r.reference(db, event['record_id']),
                        'created_at': item['created_at'],
                        'value': value,
                    }
                )
            return {
                'entries': entries,
                'next_before': rows[count - 1]['sequence'] if len(rows) > count else None,
            }

    def reattach(self, project_id, annotation_id, request):
        from .annotations import attachment_fingerprint, previous_operation

        payload = attachment_fingerprint(
            {
                'project_id': project_id,
                'annotation_id': annotation_id,
                'action': 'reattach',
                'request': request.model_dump(),
            },
            request.anchor,
        )
        with self.r.transaction() as db:
            prior = previous_operation(self.r, db, request.operation_id, payload)
            if prior is not None:
                return prior
            old, _ = self.r.entity(db, annotation_id, kind='annotation')
            if old['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'The note belongs to another project.')
            # The new anchor brings its own other passages; otherwise they are kept only within the same
            # source version.
            value = {
                k: old[k] for k in AnnotationInput.model_fields if k in old and k != 'additional_segments'
            }
            from .annotations import ANCHOR_FIELDS

            for name in ANCHOR_FIELDS:
                value[name] = getattr(request.anchor, name)
            if 'additional_segments' in request.anchor.model_fields_set:
                value['additional_segments'] = request.anchor.additional_segments
            value['reattachment_reason'] = request.reason
            result = self.s.annotations.save_in(
                db,
                project_id,
                annotation_id,
                AnnotationSave(
                    operation_id=identity('reattach_'),
                    expected_revision=request.expected_revision,
                    annotation=AnnotationInput.model_validate(value),
                ),
                actor=editor_actor(),
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def variant_draft(self, project_id, annotation_id, request):
        payload = {'project_id': project_id, 'annotation_id': annotation_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            note, note_version = self.r.entity(db, annotation_id, kind='annotation')
            if note['project_id'] != project_id or note_version != request.expected_annotation_revision:
                fail('REVISION_CONFLICT', 'The apparatus changed after it was opened.', 409)
            if note['type'] != 'pedurma' or note['anchor_side'] != 'source' or note['start'] is None:
                fail('ANNOTATION_ANCHOR_UNRESOLVED', 'Apply a variant from an exact source-range anchor.')
            if request.variant_index >= len(note['variants']):
                fail('SCHEMA_INVALID', 'Choose a variant reading.')
            source, _ = self.r.entity(db, request.source_edition_id, SourceEdition, 'source_edition')
            if (
                source.project_id != project_id
                or source.archived
                or source.active_text_version_id != note['text_version_id']
            ):
                fail('TARGET_MISMATCH', 'The apparatus must match the exact current source edition.')
            segment = self.w.segment(db, note['text_version_id'], note['segment_id'])
            if (
                digest(segment.source_text) != note['anchor_text_sha256']
                or segment.source_text[note['start'] : note['end']] != note['anchor_text']
            ):
                fail('ANNOTATION_ANCHOR_UNRESOLVED', 'The apparatus source anchor is no longer exact.', 409)
            existing = db.execute(
                "SELECT id FROM entities WHERE project_id=? AND kind='source_draft' "
                "AND json_extract(data,'$.state')='editing' AND (json_extract(data,"
                "'$.parent_source_edition_id')=? "
                "OR json_extract(data,'$.working_source_edition_id')=?)",
                (project_id, source.source_edition_id, source.source_edition_id),
            ).fetchone()
            if existing:
                if request.expected_source_draft_id != existing['id']:
                    fail(
                        'DRAFT_CONFLICT', 'A source draft exists. Review it before adding this variant.', 409
                    )
                draft, draft_version = self.s.source_editing.get_in(db, existing['id'])
                self.s.source_editing.require_editable(
                    db, draft, draft_version, request.expected_source_draft_revision
                )
            else:
                if request.expected_source_draft_id or request.expected_source_draft_revision:
                    fail('DRAFT_CONFLICT', 'The selected source draft is no longer active.', 409)
                manifest = db.execute(
                    'SELECT artifact_ref FROM manifests WHERE text_version_id=?',
                    (source.active_text_version_id,),
                ).fetchone()
                if not manifest:
                    fail('SEGMENT_MISMATCH', 'The apparatus requires a frozen source layout.')
                draft = SourceDraft(
                    source_draft_id=identity('source_draft_'),
                    project_id=project_id,
                    parent_source_edition_id=source.source_edition_id,
                    working_source_edition_id=None if source.is_original else source.source_edition_id,
                    base_text_version_id=source.active_text_version_id,
                    base_manifest_ref=manifest[0],
                    name='Apparatus source' if source.is_original else source.name,
                    created_at=now(),
                    updated_at=now(),
                )
                draft_version = 0
            if draft.base_text_version_id != note['text_version_id']:
                fail('DRAFT_CONFLICT', 'The source draft and apparatus have different bases.', 409)
            patches = {p.segment_id: p for p in draft.passages}
            current = patches.get(segment.segment_id)
            text = current.text if current else segment.source_text
            if text != segment.source_text:
                fail(
                    'DRAFT_CONFLICT',
                    'This passage already has source edits. Review them before applying a variant.',
                    409,
                )
            variant = note['variants'][request.variant_index]
            replacement = text[: note['start']] + variant['reading'] + text[note['end'] :]
            if replacement == text:
                fail('SCHEMA_INVALID', 'The chosen variant is identical to the Tibetan text.')
            cuts = current.split_offsets if current else []
            if any(note['start'] < cut < note['end'] for cut in cuts):
                fail('PARTITION_INVALID', 'The chosen reading crosses an existing draft split.')
            delta = len(variant['reading']) - (note['end'] - note['start'])
            cuts = [cut + delta if cut >= note['end'] else cut for cut in cuts]
            patches[segment.segment_id] = SourcePassageEdit(
                segment_id=segment.segment_id, text=replacement, split_offsets=cuts
            )
            draft.passages = [patches[k] for k in sorted(patches)]
            if not draft.working_source_edition_id:
                child = SourceEdition(
                    source_edition_id=identity('source_edition_'),
                    project_id=project_id,
                    name=draft.name,
                    parent_source_edition_id=source.source_edition_id,
                    base_text_version_id=draft.base_text_version_id,
                    active_text_version_id=draft.base_text_version_id,
                    is_original=False,
                    created_at=now(),
                )
                self.r.put_entity(db, child.source_edition_id, 'source_edition', child, 0, project_id)
                draft.working_source_edition_id = child.source_edition_id
            draft.client_id = request.client_id
            draft.reason = (
                'Pedurma variant '
                + variant['witness']
                + ' at '
                + (variant.get('locator') or 'the retained source anchor')
                + '.'
            )
            draft.updated_at = now()
            saved = self.r.put_entity(
                db, draft.source_draft_id, 'source_draft', draft, draft_version, project_id
            )
            self.r.event(
                db,
                draft.source_draft_id,
                'source.variant_draft',
                {
                    'annotation_ref': self._entity_ref(db, annotation_id),
                    'variant_index': request.variant_index,
                    'source_start': note['start'],
                    'source_end': note['end'],
                    'actor': editor_actor(),
                },
            )
            result = {**draft.model_dump(), 'entity_version': saved}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result
