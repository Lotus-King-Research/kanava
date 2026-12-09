"""Versioned guideline presets and portable, bounded policy-recovery history."""

from __future__ import annotations

from .contracts import PolicyDraft
from .errors import fail
from .policy_drafts import DRAFT_SCOPE
from .storage import SHARED_PROJECT, editor_actor, identity, now


class PolicyExtras:
    def __init__(self, services):
        self.s, self.r = services, services.workspace.repo

    def save_preset(self, preset_id, request):
        payload = {'preset_id': preset_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            if not request.name.strip():
                fail('SCHEMA_INVALID', 'A guideline preset needs a name.')
            value = {
                'schema_version': 1,
                'preset_id': preset_id,
                'name': request.name.strip(),
                'guidelines': request.guidelines.model_dump(),
                'active': request.active,
                'actor': editor_actor(),
                'updated_at': now(),
            }
            version = self.r.put_entity(db, preset_id, 'guideline_preset', value, request.expected_version)
            result = {**value, 'entity_version': version}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def import_preset(self, request):
        import json
        from pathlib import Path

        from pydantic import ValidationError

        from .completion_contracts import GuidelinePresetFile

        try:
            raw = request.text.encode('utf-8', 'strict')
            if len(raw) > 8_388_608:
                fail('SCHEMA_INVALID', 'A guideline preset import may contain at most 8 MiB of UTF-8 text.')
            parsed = GuidelinePresetFile.model_validate(json.loads(request.text.lstrip('\ufeff')))
        except (UnicodeError, ValueError, ValidationError) as exc:
            fail('SCHEMA_INVALID', f'The guideline preset is not valid strict UTF-8 JSON: {exc}')
        with self.r.transaction() as db:
            payload = request.model_dump()
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            preset_id = identity('guideline_preset_')
            value = {
                'schema_version': 1,
                'preset_id': preset_id,
                'name': parsed.name,
                'guidelines': parsed.guidelines.model_dump(),
                'active': True,
                'actor': editor_actor(),
                'updated_at': now(),
                'import_ref': self.r.artifact(db, raw, 'application/json'),
                'import_filename': Path(request.filename).name,
            }
            version = self.r.put_entity(db, preset_id, 'guideline_preset', value, 0)
            result = {**value, 'entity_version': version}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def presets(self, before=0, limit=30):
        if before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid preset page.')
        with self.r.connection() as db:
            rows = db.execute(
                "SELECT rowid,id FROM entities WHERE kind='guideline_preset' "
                'AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?',
                (before, before, limit + 1),
            ).fetchall()
            entries = []
            for row in rows[:limit]:
                value, version = self.r.entity(db, row['id'], kind='guideline_preset')
                record_id = db.execute('SELECT record_id FROM entities WHERE id=?', (row['id'],)).fetchone()[
                    0
                ]
                entries.append(
                    {**value, 'entity_version': version, 'preset_ref': self.r.reference(db, record_id)}
                )
            return {'items': entries, 'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None}

    def preset_use(self, draft_id, request):
        payload = {'draft_id': draft_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            draft, _ = self.s.policy_drafts.load_in(db, draft_id)
            self.s.policy_drafts.guard(draft, request)
            preset, version = self.r.entity(db, request.preset_id, kind='guideline_preset')
            if version != request.preset_revision:
                fail(
                    'REVISION_CONFLICT',
                    'The preset changed after comparison. Review its current revision.',
                    409,
                )
            if draft.policy.guidelines.model_dump() != preset['guidelines']:
                fail('TARGET_MISMATCH', 'Only the exact reviewed preset can be attributed to this draft.')
            refs = [
                self.r.reference(
                    db, db.execute('SELECT record_id FROM entities WHERE id=?', (entity_id,)).fetchone()[0]
                )
                for entity_id in (draft_id, request.preset_id)
            ]
            event_id = self.r.event(
                db,
                draft_id,
                'policy.guideline_preset_used',
                {
                    'draft_ref': refs[0],
                    'preset_ref': refs[1],
                    'preset_revision': version,
                    'actor': editor_actor(),
                },
            )
            result = {
                'event_id': event_id,
                'draft_id': draft_id,
                'sequence': draft.sequence,
                'preset_ref': refs[1],
            }
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def impact_page(self, policy_id, expected_revision, after_edition='', after_segment=0, limit=40):
        from .integrity import digest, json_bytes

        if after_segment < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid page of passages affected by the collection.')
        with self.r.connection() as db:
            db.execute('BEGIN')
            policy, revision = self.r.entity(db, policy_id, kind='policy')
            if revision != expected_revision:
                fail(
                    'REVISION_CONFLICT',
                    'The glossary or guidelines changed. Open the affected passages again.',
                    409,
                )
            clauses, args = [], []
            if policy['scope'] == 'project':
                clauses.append('e.project_id=?')
                args.append(policy['scope_id'])
            elif policy['scope'] == 'edition':
                clauses.append('h.edition_id=?')
                args.append(policy['scope_id'])
            clauses.append('(h.edition_id>? OR (h.edition_id=? AND h.segment_id>?))')
            args.extend([after_edition, after_edition, after_segment])
            rows = db.execute(
                (
                    'SELECT h.edition_id,h.segment_id,h.record_id FROM heads h JOIN entities e ON '
                    'e.id=h.edition_id WHERE '
                )
                + ' AND '.join(clauses)
                + ' ORDER BY h.edition_id,h.segment_id LIMIT ?',
                [*args, limit + 1],
            ).fetchall()
            editions, effective, old_snapshots, projects = {}, {}, {}, {}
            items = []
            for row in rows[:limit]:
                eid = row['edition_id']
                if eid not in editions:
                    editions[eid] = self.s.workspace.edition(db, eid)
                    effective[eid] = self.s.policies.effective(db, editions[eid])
                edition, current = editions[eid], effective[eid]
                pair = self.r.load(db, row['record_id'], kind='pair_revision')
                old_ref = pair['policy_snapshot_ref']
                if old_ref not in old_snapshots:
                    old_snapshots[old_ref] = self.r.document(db, old_ref)
                old = old_snapshots[old_ref]
                selected_before = any(c['policy_id'] == policy_id for c in old['collections'])
                selected_now = any(c['policy_id'] == policy_id for c in current['collections'])
                if not selected_before and not selected_now:
                    continue
                source = self.s.workspace.segment(db, edition.text_version_id, row['segment_id']).source_text
                outdated = self.s.policies.fingerprint(old, source) != self.s.policies.fingerprint(
                    current, source
                )
                conflicts = [c for c in current['conflicts'] if c['headword'] in source]
                if not outdated and not conflicts:
                    continue
                occurrences, seen = [], set()
                for collection in [
                    c
                    for snapshot in (old, current)
                    for c in snapshot['collections']
                    if c['policy_id'] == policy_id
                ]:
                    for entry in collection['entries']:
                        for term in [entry['headword'], *entry['aliases']]:
                            if not term:
                                continue
                            at = 0
                            while (at := source.find(term, at)) >= 0:
                                key = (entry['entry_id'], at, at + len(term))
                                if key not in seen:
                                    seen.add(key)
                                    occurrences.append(
                                        {
                                            'entry_id': entry['entry_id'],
                                            'term': term,
                                            'start': at,
                                            'end': at + len(term),
                                        }
                                    )
                                at += 1
                if edition.project_id not in projects:
                    projects[edition.project_id] = self.r.entity(db, edition.project_id, kind='project')[0]
                items.append(
                    {
                        'project_id': edition.project_id,
                        'project_title': projects[edition.project_id]['title'],
                        'translation_edition_id': eid,
                        'edition_name': edition.name,
                        'text_version_id': edition.text_version_id,
                        'source_edition_id': edition.source_edition_id,
                        'segment_id': row['segment_id'],
                        'revision': pair['revision'],
                        'pair_ref': self.r.reference(db, row['record_id']),
                        'source_text': source,
                        'source_sha256': digest(source),
                        'target_text': pair['target_text'],
                        'outdated': outdated,
                        'retained_policy_ref': old_ref,
                        'current_policy_hash': digest(json_bytes(current)),
                        'conflicts': conflicts,
                        'occurrences': sorted(
                            occurrences, key=lambda item: (item['start'], item['end'], item['entry_id'])
                        ),
                    }
                )
            last = rows[limit - 1] if len(rows) > limit else None
            return {
                'policy_id': policy_id,
                'policy_revision': revision,
                'items': items,
                'scanned': min(limit, len(rows)),
                'checked_at': now(),
                'next': {'after_edition': last['edition_id'], 'after_segment': last['segment_id']}
                if last
                else None,
            }

    def history_list(self, edition_id, before=0, limit=30):
        if before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid recovery-history page.')
        with self.r.connection() as db:
            edition = self.s.workspace.edition(db, edition_id)
            rows = db.execute(
                """SELECT rowid,id,version,updated_at,
                json_extract(data,'$.state') state,json_extract(data,'$.policy.name') name,
                json_extract(data,'$.policy.revision') base_revision,
                json_array_length(json_extract(data,'$.policy.entries')) entry_count
                FROM entities WHERE kind='policy_draft'
                AND """
                + DRAFT_SCOPE
                + """
                AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?""",
                (not SHARED_PROJECT.get(), edition.project_id, edition_id, before, before, limit + 1),
            ).fetchall()
            return {
                'items': [dict(row) for row in rows[:limit]],
                'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None,
            }

    def checkpoints(self, draft_id, before=0, limit=30):
        if before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid checkpoint page.')
        with self.r.connection() as db:
            _, version = self.s.policy_drafts.load_in(db, draft_id)
            rows = db.execute(
                "SELECT sequence,artifact_ref,created_at FROM events WHERE entity_id=? "
                "AND kind='policy_draft.saved' AND (?=0 OR sequence<?) ORDER BY sequence DESC LIMIT ?",
                (draft_id, before, before, limit + 1),
            ).fetchall()
            values = []
            for row in rows[:limit]:
                event = self.r.document(db, row['artifact_ref'])
                values.append(
                    {
                        'event_sequence': row['sequence'],
                        'draft_sequence': event['version'],
                        'record_id': event['record_id'],
                        'created_at': row['created_at'],
                    }
                )
            return {
                'current_version': version,
                'items': values,
                'next_before': rows[limit - 1]['sequence'] if len(rows) > limit else None,
            }

    def checkpoint(self, draft_id, record_id):
        with self.r.connection() as db:
            self.s.policy_drafts.load_in(db, draft_id)
            value = self.r.load(db, record_id, PolicyDraft, 'policy_draft')
            if value.draft_id != draft_id:
                fail('TARGET_MISMATCH', 'These saved changes belong to a different draft.')
            return value

    def recover(self, draft_id, request):
        payload = {'draft_id': draft_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            _, version = self.s.policy_drafts.load_in(db, draft_id)
            if version != request.expected_version:
                fail('REVISION_CONFLICT', 'The recovery history changed after it was opened.', 409)
            draft = self.r.load(db, request.record_id, PolicyDraft, 'policy_draft')
            if draft.draft_id != draft_id:
                fail('TARGET_MISMATCH', 'Choose saved changes from this draft’s history.')
            draft.recovered_from_ref = self.r.reference(db, request.record_id)
            draft.draft_id, draft.client_id = identity('policy_draft_'), request.client_id
            draft.project_id, draft.translation_edition_id = (
                request.project_id,
                request.translation_edition_id,
            )
            draft.base_policy_ref = self.s.policy_drafts.base_policy_ref(
                db, draft.policy, request.project_id, request.translation_edition_id
            )
            draft.state, draft.applied_from_sequence, draft.applied_result_ref = 'active', None, None
            draft.merge_preview_ref = None
            draft.created_at = now()
            result = self.s.policy_drafts.write_in(db, draft, 0).model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result
