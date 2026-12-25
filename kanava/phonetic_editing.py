"""Portable phonetic drafts, explicit engine-candidate adoption and exception editing."""

from __future__ import annotations

from .contracts import PhoneticRevision, PhoneticUnit, SourceEdition
from .errors import fail
from .integrity import digest, strict_text
from .phonetics import validate_correction
from .storage import editor_actor, identity, now


class PhoneticEditing:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def _source(self, db, source_id, version_id, segment_id=None):
        source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
        if source.active_text_version_id != version_id:
            fail('TARGET_STALE', 'The phonetic edit belongs to a different source version.', 409)
        if segment_id is not None:
            self.w.segment(db, version_id, segment_id)
        return source

    @staticmethod
    def draft_id(version_id, segment_id, client_id):
        return 'phonetic_draft_' + digest(f'{version_id}:{segment_id}:{client_id}')

    def _draft(self, db, version_id, segment_id, client_id):
        draft_id = self.draft_id(version_id, segment_id, client_id)
        exists = db.execute('SELECT 1 FROM entities WHERE id=?', (draft_id,)).fetchone()
        if not exists:
            return None, 0
        return self.r.entity(db, draft_id, kind='phonetic_draft')

    def state(self, source_id, segment_id, version_id, client_id, before=0, limit=20, candidate_before=0):
        if before < 0 or candidate_before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid phonetic recovery page.')
        with self.r.connection() as db:
            self._source(db, source_id, version_id, segment_id)
            current = self.s.phonetics.current(db, version_id, segment_id)
            draft, sequence = self._draft(db, version_id, segment_id, client_id)
            rows = db.execute(
                """SELECT rowid,id,version,updated_at,json_extract(data,'$.client_id') client_id,
                json_extract(data,'$.base_revision') base_revision FROM entities WHERE kind='phonetic_draft'
                AND json_extract(data,'$.text_version_id')=? AND json_extract(data,'$.segment_id')=?
                AND json_extract(data,'$.state')='active' AND (?=0 OR rowid<?)
                ORDER BY rowid DESC LIMIT ?""",
                (version_id, segment_id, before, before, limit + 1),
            ).fetchall()
            candidates = []
            candidate_rows = db.execute(
                """SELECT e.rowid,e.id FROM entities e
                JOIN records r ON r.id=json_extract(e.data,'$.record_id')
                JOIN artifacts a ON a.hash=r.artifact_ref
                WHERE e.kind='phonetic_candidate' AND json_extract(a.content,'$.text_version_id')=?
                AND json_extract(a.content,'$.segment_id')=? AND (?=0 OR e.rowid<?)
                ORDER BY e.rowid DESC LIMIT 21""",
                (version_id, segment_id, candidate_before, candidate_before),
            ).fetchall()
            for item in candidate_rows[:20]:
                holder, candidate_version = self.r.entity(db, item['id'], kind='phonetic_candidate')
                candidate = self.r.load(db, holder['record_id'], PhoneticRevision, 'phonetic_revision')
                candidates.append(
                    {
                        **candidate.model_dump(),
                        'candidate_id': item['id'],
                        'entity_version': candidate_version,
                    }
                )
            return {
                'candidates': candidates,
                'candidate_next_before': candidate_rows[19]['rowid'] if len(candidate_rows) > 20 else None,
                'current': current.model_dump() if current else None,
                'draft': draft,
                'version': sequence,
                'recoverable': [dict(row) for row in rows[:limit]],
                'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None,
            }

    def draft(self, draft_id):
        with self.r.connection() as db:
            value, version = self.r.entity(db, draft_id, kind='phonetic_draft')
            return {**value, 'entity_version': version}

    def _save(self, db, source_id, segment_id, request, recovered_from_ref=None):
        source = self._source(db, source_id, request.text_version_id, segment_id)
        current = self.s.phonetics.current(db, request.text_version_id, segment_id)
        if current is None:
            fail('PHONETICS_UNRESOLVED', 'Generate the initial phonetics before opening a correction draft.')
        draft, version = self._draft(db, request.text_version_id, segment_id, request.client_id)
        if version != request.expected_version:
            fail('REVISION_CONFLICT', 'This phonetic draft changed in another window.', 409)
        if draft and draft['state'] == 'active' and recovered_from_ref is None:
            if draft['base_revision'] != request.base_revision:
                fail(
                    'REVISION_CONFLICT',
                    'Use explicit recovery comparison before rebasing a phonetic draft.',
                    409,
                )
            base_ref = draft['base_ref']
        else:
            if current.revision != request.base_revision:
                fail('REVISION_CONFLICT', 'The phonetic revision changed before the draft was opened.', 409)
            base_ref = self.r.reference(db, current.phonetic_revision_id)
        value = {
            'schema_version': 1,
            'draft_id': self.draft_id(request.text_version_id, segment_id, request.client_id),
            'project_id': source.project_id,
            'source_edition_id': source_id,
            'text_version_id': request.text_version_id,
            'segment_id': segment_id,
            'client_id': request.client_id,
            'base_revision': request.base_revision,
            'base_ref': base_ref,
            'text': strict_text(request.text),
            'reason': request.reason,
            'state': 'active',
            'recovered_from_ref': recovered_from_ref or (draft or {}).get('recovered_from_ref'),
            'updated_at': now(),
        }
        saved = self.r.put_entity(db, value['draft_id'], 'phonetic_draft', value, version, source.project_id)
        return {**value, 'entity_version': saved}

    def save(self, source_id, segment_id, request):
        payload = {'source_id': source_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            result = self._save(db, source_id, segment_id, request)
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def recover(self, source_id, segment_id, request):
        from .completion_contracts import PhoneticDraftSave

        payload = {'source_id': source_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            self._source(db, source_id, request.text_version_id, segment_id)
            current = self.s.phonetics.current(db, request.text_version_id, segment_id)
            old, version = self.r.entity(db, request.recovery_draft_id, kind='phonetic_draft')
            if (
                version != request.expected_recovery_version
                or old['text_version_id'] != request.text_version_id
                or old['segment_id'] != segment_id
            ):
                fail(
                    'REVISION_CONFLICT',
                    'The selected phonetic recovery belongs to another base or changed.',
                    409,
                )
            if not current or current.revision != request.expected_head_revision:
                fail('REVISION_CONFLICT', 'The saved phonetics changed after recovery comparison.', 409)
            record_id = db.execute(
                'SELECT record_id FROM entities WHERE id=?', (request.recovery_draft_id,)
            ).fetchone()[0]
            result = self._save(
                db,
                source_id,
                segment_id,
                PhoneticDraftSave(
                    text_version_id=request.text_version_id,
                    operation_id=request.operation_id,
                    client_id=request.client_id,
                    expected_version=request.expected_version,
                    base_revision=request.expected_head_revision,
                    text=old['text'],
                    reason=old['reason'],
                ),
                recovered_from_ref=self.r.reference(db, record_id),
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def commit(self, source_id, segment_id, request):
        payload = {'source_id': source_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            self._source(db, source_id, request.text_version_id, segment_id)
            draft, version = self._draft(db, request.text_version_id, segment_id, request.client_id)
            if not draft or version != request.expected_version or draft['state'] != 'active':
                fail('REVISION_CONFLICT', 'The phonetic draft changed before acceptance.', 409)
            current = self.s.phonetics.current(db, request.text_version_id, segment_id)
            if (
                not current
                or current.revision != draft['base_revision']
                or self.r.reference(db, current.phonetic_revision_id) != draft['base_ref']
            ):
                fail(
                    'REVISION_CONFLICT',
                    'Compare this draft with the changed phonetic revision before accepting it.',
                    409,
                )
            validate_correction(draft['text'], draft['reason'])
            segment = self.w.segment(db, request.text_version_id, segment_id)
            tokens = self.w.load_snapshot(
                db, current.source_token_snapshot_id, request.text_version_id, segment_id, 'source'
            )
            actor = editor_actor()
            origin = 'agent' if actor == 'agent' else 'human'
            revision = current.model_copy(
                update={
                    'phonetic_revision_id': identity('phonetic_'),
                    'parent_revision': current.revision,
                    'output_text': draft['text'],
                    'unresolved_token_ids': [],
                    'origin': origin,
                    'actor': actor,
                    'change_reason': draft['reason'],
                    'created_at': now(),
                    'units': [
                        PhoneticUnit(
                            source_token_ids=[t.token_id for t in tokens.tokens],
                            source_start=0,
                            source_end=len(segment.source_text),
                            output_start=0,
                            output_end=len(draft['text']),
                            output_text=draft['text'],
                            origin=origin,
                            unresolved=False,
                        )
                    ],
                }
            )
            self.s.phonetics.store_in(db, revision)
            record_id = db.execute(
                'SELECT record_id FROM entities WHERE id=?', (draft['draft_id'],)
            ).fetchone()[0]
            self.r.event(
                db,
                revision.phonetic_revision_id,
                'phonetic.draft_accepted',
                {'draft_ref': self.r.reference(db, record_id), 'actor': actor},
            )
            draft.update(
                state='applied',
                applied_ref=self.r.reference(db, revision.phonetic_revision_id),
                updated_at=now(),
            )
            saved = self.r.put_entity(
                db, draft['draft_id'], 'phonetic_draft', draft, version, draft['project_id']
            )
            result = {'revision': revision.model_dump(), 'draft': {**draft, 'entity_version': saved}}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def accept_candidate(self, source_id, segment_id, request):
        payload = {'source_id': source_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            source = self._source(db, source_id, request.text_version_id, segment_id)
            holder, version = self.r.entity(db, request.candidate_id, kind='phonetic_candidate')
            candidate = self.r.load(db, holder['record_id'], PhoneticRevision, 'phonetic_revision')
            current = self.s.phonetics.current(db, request.text_version_id, segment_id)
            if not current or current.revision != request.expected_revision:
                fail('REVISION_CONFLICT', 'The current phonetics changed after candidate comparison.', 409)
            if (
                candidate.text_version_id != request.text_version_id
                or candidate.segment_id != segment_id
                or candidate.unresolved_token_ids
            ):
                fail('PHONETICS_UNRESOLVED', 'Choose a complete candidate for this exact source passage.')
            if not request.reason.strip():
                fail('SCHEMA_INVALID', 'Explain the explicit candidate choice.')
            actor = editor_actor()
            accepted = candidate.model_copy(
                update={
                    'phonetic_revision_id': identity('phonetic_'),
                    'parent_revision': current.revision,
                    'origin': 'agent' if actor == 'agent' else 'human',
                    'actor': actor,
                    'change_reason': request.reason,
                    'created_at': now(),
                }
            )
            self.s.phonetics.store_in(db, accepted)
            candidate_record = db.execute(
                'SELECT record_id FROM entities WHERE id=?', (request.candidate_id,)
            ).fetchone()[0]
            self.r.event(
                db,
                accepted.phonetic_revision_id,
                'phonetic.candidate_accepted',
                {
                    'candidate_ref': self.r.reference(db, candidate_record),
                    'candidate_version': version,
                    'source_edition_id': source.source_edition_id,
                    'actor': actor,
                },
            )
            result = accepted.model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def exceptions(self, source_id, version_id, request=None):
        with self.r.transaction() as db:
            self._source(db, source_id, version_id)
            entries, version = self.r.setting(db, source_id, 'phonetic_exceptions', [])
            if request is not None:
                payload = {'source_id': source_id, 'request': request.model_dump()}
                prior = self.r.operation(db, request.operation_id, payload)
                if prior is not None:
                    return prior
                seen_ids, seen_sources = set(), set()
                for entry in request.entries:
                    if (
                        not entry.source.strip()
                        or not entry.phonetic.strip()
                        or entry.entry_id in seen_ids
                        or entry.source in seen_sources
                    ):
                        fail(
                            'SCHEMA_INVALID',
                            'Each exception needs a unique ID/source and nonblank phonetics.',
                        )
                    seen_ids.add(entry.entry_id)
                    seen_sources.add(entry.source)
                entries = [e.model_dump() for e in request.entries]
                version = self.r.save_setting(
                    db, source_id, 'phonetic_exceptions', entries, request.expected_version
                )
                result = {'entries': entries, 'version': version}
                self.r.finish_operation(db, request.operation_id, payload, result)
                return result
            return {'entries': entries, 'version': version}
