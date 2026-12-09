"""Portable unfinished policies, exact draft checkpoints, and reviewed three-way merges."""

from __future__ import annotations

from copy import deepcopy

from .contracts import PolicyDraft, PolicyDraftContent
from .errors import fail
from .integrity import digest, json_bytes
from .policy_prose import prose_part, set_prose
from .storage import SHARED_PROJECT, identity, now

DRAFT_SCOPE = """((? AND json_extract(data,'$.policy.scope')='global') OR project_id=?
    AND (json_extract(data,'$.policy.scope')='project' OR json_extract(data,'$.policy.scope_id')=?))"""


class PolicyDrafts:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def load_in(self, db, draft_id):
        draft, version = self.r.entity(db, draft_id, PolicyDraft, 'policy_draft')
        if project := SHARED_PROJECT.get():
            if draft.project_id != project:
                fail('NOT_FOUND', 'The requested item does not exist.', 404)
            self._require_project_policy(draft.policy)
        return draft, version

    @staticmethod
    def _require_project_policy(policy):
        if policy.scope == 'global':
            fail('PROJECT_OWNER_REQUIRED', 'Only the owner can access drafts for library collections.', 403)

    def get(self, draft_id):
        with self.r.connection() as db:
            draft, _ = self.load_in(db, draft_id)
            return draft

    def guard(self, draft, request, *, owner=True):
        if draft.sequence != request.expected_sequence or draft.state != 'active':
            fail('REVISION_CONFLICT', 'Draft changed elsewhere.', 409)
        if owner and draft.client_id != request.client_id:
            fail('REVISION_CONFLICT', 'Continue these changes in this window before editing them.', 409)

    def base_policy_ref(self, db, policy, project_id, edition_id):
        if shared := SHARED_PROJECT.get():
            if project_id != shared:
                fail('TARGET_MISMATCH', 'These changes belong to a different project.')
            self._require_project_policy(policy)
        edition = self.w.edition(db, edition_id)
        if edition.project_id != project_id:
            fail('TARGET_MISMATCH', 'These changes belong to a different text.')
        expected_scope = {'global': None, 'project': project_id, 'edition': edition_id}[policy.scope]
        if policy.scope_id != expected_scope:
            fail('TARGET_MISMATCH', 'The collection applies to a different text or edition.')
        if len({e.entry_id for e in policy.entries}) != len(policy.entries):
            fail('SCHEMA_INVALID', 'Draft glossary entry IDs must be unique.')
        if not policy.revision:
            return None
        base, record_id = self.s.policies.revision_in(db, policy.policy_id, policy.revision)
        if (base['scope'], base['scope_id']) != (policy.scope, policy.scope_id):
            fail(
                'POLICY_CONFLICT', 'A saved collection has a fixed scope; duplicate it to use another scope.'
            )
        return self.r.reference(db, record_id)

    def write_in(self, db, draft, version):
        draft.sequence, draft.updated_at = version + 1, now()
        self.r.put_entity(db, draft.draft_id, 'policy_draft', draft, version, draft.project_id)
        return draft

    def save(self, draft_id, request, operation_id):
        payload = {'draft_id': draft_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            exists = db.execute('SELECT 1 FROM entities WHERE id=?', (draft_id,)).fetchone()
            if exists:
                draft, version = self.load_in(db, draft_id)
                self.guard(draft, request)
                if (
                    draft.project_id,
                    draft.translation_edition_id,
                    draft.policy.policy_id,
                    draft.policy.revision,
                ) != (
                    request.project_id,
                    request.translation_edition_id,
                    request.policy.policy_id,
                    request.policy.revision,
                ):
                    fail(
                        'TARGET_MISMATCH',
                        'Use an explicit copy or conflict comparison to change a draft base.',
                    )
                draft.policy = request.policy
            else:
                if request.expected_sequence:
                    fail('REVISION_CONFLICT', 'These changes have not been saved in this library yet.', 409)
                version = 0
                draft = PolicyDraft(
                    draft_id=draft_id,
                    client_id=request.client_id,
                    project_id=request.project_id,
                    translation_edition_id=request.translation_edition_id,
                    sequence=1,
                    state='active',
                    policy=request.policy,
                    base_policy_ref=None,
                    created_at=now(),
                    updated_at=now(),
                )
            draft.base_policy_ref = self.base_policy_ref(
                db, draft.policy, draft.project_id, draft.translation_edition_id
            )
            result = self.write_in(db, draft, version).model_dump()
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def list(self, edition_id, before=0, limit=30):
        if before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid page of collection drafts.')
        with self.r.connection() as db:
            edition = self.w.edition(db, edition_id)
            rows = db.execute(
                (
                    "SELECT rowid,id,version,updated_at,json_extract(data,'$.client_id') client_id,\n"
                    "                json_extract(data,'$.policy.policy_id') policy_id,json_extract(data,"
                    "'$.policy.name') name,\n"
                    "                json_extract(data,'$.policy.revision') base_revision,"
                    "json_array_length(json_extract(data,'$.policy.entries')) entry_count\n"
                    "                FROM entities WHERE kind='policy_draft' AND json_extract(data,'$.state')"
                    "='active'\n"
                    "                AND "
                )
                + DRAFT_SCOPE
                + """
                AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?""",
                (not SHARED_PROJECT.get(), edition.project_id, edition_id, before, before, limit + 1),
            ).fetchall()
            items = [dict(row) for row in rows[:limit]]
            return {'items': items, 'next_before': items[-1]['rowid'] if len(rows) > limit else None}

    def action(self, draft_id, request, operation_id, action):
        payload = {'draft_id': draft_id, 'request': request.model_dump(), 'action': action}
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            draft, version = self.load_in(db, draft_id)
            if (
                action == 'apply'
                and draft.state == 'applied'
                and draft.applied_from_sequence == request.expected_sequence
            ):
                result = self.r.document(db, draft.applied_result_ref)
            else:
                self.guard(draft, request, owner=action != 'copy')
                if action == 'copy':
                    draft.recovered_from_ref = self.r.reference(
                        db, db.execute('SELECT record_id FROM entities WHERE id=?', (draft_id,)).fetchone()[0]
                    )
                    draft.project_id, draft.translation_edition_id = (
                        request.project_id,
                        request.translation_edition_id,
                    )
                    self.base_policy_ref(db, draft.policy, draft.project_id, draft.translation_edition_id)
                    draft.draft_id, draft.client_id, draft.created_at = (
                        identity('policy_draft_'),
                        request.client_id,
                        now(),
                    )
                    result = self.write_in(db, draft, 0).model_dump()
                elif action == 'discard':
                    draft.state = 'discarded'
                    result = self.write_in(db, draft, version).model_dump()
                else:
                    content = draft.policy.model_dump()
                    content['expected_revision'] = content.pop('revision')
                    policy_id = content.pop('policy_id')
                    from .glossary_tables import apply_policy_draft

                    result = apply_policy_draft(self.s, db, policy_id, content)
                    draft.state, draft.applied_from_sequence = 'applied', draft.sequence
                    draft.applied_result_ref = self.r.artifact(db, result)
                    self.write_in(db, draft, version)
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def compare(self, draft_id, request, operation_id):
        payload = {'draft_id': draft_id, 'request': request.model_dump(), 'action': 'compare'}
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            draft, _ = self.load_in(db, draft_id)
            self.guard(draft, request)
            local = draft.policy.model_dump()
            blank = {
                **local,
                'name': '',
                'entries': [],
                'guidelines': {k: '' for k in local['guidelines'] if k != 'prose_marks'},
                'active': True,
            }
            base = self.r.document(db, draft.base_policy_ref) if draft.base_policy_ref else blank
            exists = db.execute(
                "SELECT record_id FROM entities WHERE id=? AND kind='policy'", (local['policy_id'],)
            ).fetchone()
            current = self.r.load(db, exists[0], kind='policy') if exists else blank
            if SHARED_PROJECT.get() and (current['scope'], current['scope_id']) != (
                local['scope'],
                local['scope_id'],
            ):
                fail('NOT_FOUND', 'The requested collection does not belong to this draft.', 404)
            current_ref = self.r.reference(db, exists[0]) if exists else None
            conflicts = []

            def merge(path, before, mine, saved):
                if mine == before:
                    return deepcopy(saved)
                if saved == before or mine == saved:
                    return deepcopy(mine)
                conflicts.append(
                    {
                        'conflict_id': digest(json_bytes(path))[:24],
                        'path': path,
                        'base': before,
                        'local': mine,
                        'current': saved,
                    }
                )
                return deepcopy(mine)

            candidate = {**local, 'revision': current.get('revision', 0)}
            for key in ('name', 'active'):
                candidate[key] = merge([key], base[key], local[key], current[key])
            candidate['guidelines'] = {}
            for key in ('translation', 'terminology', 'style', 'context'):
                parts = [prose_part(value['guidelines'], key) for value in (base, local, current)]
                if any(part['marks'] for part in parts):
                    set_prose(candidate['guidelines'], key, merge(['guidelines', key, '__prose__'], *parts))
                else:
                    candidate['guidelines'][key] = merge(
                        ['guidelines', key], *(part['text'] for part in parts)
                    )
            maps = [{e['entry_id']: e for e in value['entries']} for value in (base, local, current)]
            order = list(
                dict.fromkeys(
                    [e['entry_id'] for e in current['entries']]
                    + [e['entry_id'] for e in local['entries']]
                    + list(maps[0])
                )
            )
            entries = {}
            for eid in order:
                a, b, c = (items.get(eid) for items in maps)
                if a is not None and b is not None and c is not None:
                    entry = {
                        key: merge(['entries', eid, key], a.get(key), b[key], c.get(key))
                        for key in b
                        if key != 'prose_marks'
                    }
                    for key in ('definition', 'context', 'rationale'):
                        parts = [prose_part(value, key) for value in (a, b, c)]
                        if any(part['marks'] for part in parts):
                            conflicts[:] = [
                                item for item in conflicts if item['path'] != ['entries', eid, key]
                            ]
                            set_prose(entry, key, merge(['entries', eid, key, '__prose__'], *parts))
                    entries[eid] = entry
                else:
                    entries[eid] = merge(['entries', eid], a, b, c)
            candidate['entries'] = [entries[eid] for eid in order if entries[eid] is not None]
            preview_id = identity('policy_merge_')
            preview = {
                'schema_version': 1,
                'preview_id': preview_id,
                'draft_id': draft_id,
                'draft_sequence': draft.sequence,
                'draft_ref': self.r.reference(
                    db, db.execute('SELECT record_id FROM entities WHERE id=?', (draft_id,)).fetchone()[0]
                ),
                'current_policy_ref': current_ref,
                'current_revision': candidate['revision'],
                'candidate': candidate,
                'entry_order': order,
                'conflicts': conflicts,
                'created_at': now(),
            }
            self.r.record(db, preview_id, 'policy_merge_preview', preview)
            self.r.finish_operation(db, operation_id, payload, preview)
            return preview

    def merge(self, draft_id, request, operation_id):
        payload = {'draft_id': draft_id, 'request': request.model_dump(), 'action': 'merge'}
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            draft, version = self.load_in(db, draft_id)
            self.guard(draft, request)
            preview = self.r.load(db, request.preview_id, kind='policy_merge_preview')
            if (preview['draft_id'], preview['draft_sequence']) != (draft_id, draft.sequence):
                fail('REVISION_CONFLICT', 'Compare this exact draft again before merging.', 409)
            current = db.execute(
                "SELECT record_id FROM entities WHERE id=? AND kind='policy'", (draft.policy.policy_id,)
            ).fetchone()
            current_ref = self.r.reference(db, current[0]) if current else None
            if current_ref != preview['current_policy_ref']:
                fail('REVISION_CONFLICT', 'Saved version changed. Compare again.', 409)
            if set(request.choices) != {c['conflict_id'] for c in preview['conflicts']}:
                fail('POLICY_MERGE_CHOICES', 'Choose the draft or saved value for every conflicting field.')
            candidate = deepcopy(preview['candidate'])
            entries = {e['entry_id']: e for e in candidate['entries']}
            for conflict in preview['conflicts']:
                path, chosen = conflict['path'], conflict[request.choices[conflict['conflict_id']]]
                if path[-1] == '__prose__':
                    container = candidate['guidelines'] if path[0] == 'guidelines' else entries[path[1]]
                    set_prose(container, path[-2], chosen)
                elif path[0] == 'entries':
                    if len(path) == 2:
                        entries[path[1]] = chosen
                    else:
                        entries[path[1]][path[2]] = chosen
                elif path[0] == 'guidelines':
                    candidate['guidelines'][path[1]] = chosen
                else:
                    candidate[path[0]] = chosen
            candidate['entries'] = [
                entries[eid] for eid in preview['entry_order'] if entries.get(eid) is not None
            ]
            draft.policy = PolicyDraftContent.model_validate(candidate)
            draft.base_policy_ref = self.base_policy_ref(
                db, draft.policy, draft.project_id, draft.translation_edition_id
            )
            draft.merge_preview_ref = self.r.reference(db, request.preview_id)
            result = self.write_in(db, draft, version).model_dump()
            self.r.finish_operation(db, operation_id, payload, result)
            return result
