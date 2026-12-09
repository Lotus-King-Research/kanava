"""Eight-column glossary editing; partial rows are durable, never policy authority."""

from __future__ import annotations

from copy import deepcopy
from typing import Annotated

from pydantic import Field

from .contracts import GlossaryDraftEntry, GlossaryEntry, Identity, Model, PolicyInput
from .errors import fail
from .integrity import json_bytes, strict_text

COLUMNS = (
    'Tibetan',
    'English',
    'Meaning and scope',
    'Allowed grammatical forms',
    'Contextual exceptions',
    'Related entries',
    'Rationale and sources',
    'Status and open questions',
)
FIELDS = (
    'headword',
    'preferred',
    'definition',
    'grammatical_forms',
    'context',
    'related_entries',
    'rationale',
    'status',
)
Cells = Annotated[list[str], Field(min_length=8, max_length=8)]


class TablePatch(Model):
    entry_id: Identity
    before: Cells | None
    after: Cells | None
    after_id: Identity | None = None


class TableSave(Model):
    operation_id: Identity
    client_id: Identity
    language: str = 'en'
    patches: Annotated[list[TablePatch], Field(max_length=100000)]


def cells(entry):
    return [entry.get(key, '') for key in FIELDS]


def table_state(services, db, policy_id):
    r = services.workspace.repo
    policy, _ = r.entity(db, policy_id, kind='policy')
    saved, version = r.setting(db, policy_id, 'glossary_table', {})
    entries = {entry['entry_id']: deepcopy(entry) for entry in saved.get('incomplete_rows', [])}
    entries.update({entry['entry_id']: deepcopy(entry) for entry in policy['entries']})
    order = [key for key in saved.get('order', []) if key in entries]
    known = set(order)
    order.extend(key for key in entries if key not in known)
    return policy, [entries[key] for key in order], version


def _view(policy, rows, version):
    return {
        'policy_id': policy['policy_id'],
        'name': policy['name'],
        'revision': policy['revision'],
        'version': version,
        'columns': list(COLUMNS),
        'fields': list(FIELDS),
        'rows': [{'entry_id': row['entry_id'], 'cells': cells(row)} for row in rows],
        'incomplete': sum(not row['headword'].strip() or not row['preferred'].strip() for row in rows),
    }


def read(services, policy_id):
    with services.workspace.repo.connection() as db:
        db.execute('BEGIN')
        return _view(*table_state(services, db, policy_id))


def save(services, policy_id, request: TableSave):
    r = services.workspace.repo
    payload = {'kind': 'glossary_table_save', 'policy_id': policy_id, **request.model_dump()}
    if len({p.entry_id for p in request.patches}) != len(request.patches):
        fail('SCHEMA_INVALID', 'Each table row may be changed only once in a checkpoint.')
    with r.transaction() as db:
        previous = r.operation(db, request.operation_id, payload)
        if previous is not None:
            return previous
        policy, rows, version = table_state(services, db, policy_id)
        retained, _ = r.setting(db, policy_id, 'glossary_table', {})
        removed = {e['entry_id']: e for e in retained.get('removed_rows', [])}
        entries = {row['entry_id']: row for row in rows}
        order = [row['entry_id'] for row in rows]
        for change in request.patches:
            existing = entries.get(change.entry_id)
            current = cells(existing) if existing else None
            for value in (change.before, change.after):
                if value is not None:
                    for text in value:
                        strict_text(text)
                        if '\x00' in text:
                            fail('SCHEMA_INVALID', 'A glossary cell cannot contain NUL.')
            if change.before is None:
                if existing is not None:
                    fail(
                        'TABLE_CONFLICT', 'This row was created elsewhere. Compare the saved collection.', 409
                    )
                if change.after is None:
                    fail('SCHEMA_INVALID', 'A new row needs its eight cells.')
                existing = (
                    removed.pop(change.entry_id, None)
                    or GlossaryDraftEntry(entry_id=change.entry_id, language=request.language).model_dump()
                )
                entries[change.entry_id] = existing
                at = (
                    order.index(change.after_id) + 1
                    if change.after_id in order
                    else (0 if change.after_id is None else len(order))
                )
                order.insert(at, change.entry_id)
            elif existing is None:
                fail('TABLE_CONFLICT', 'Row removed elsewhere. Local cells retained.', 409)
            if change.after is None:
                if current != change.before:
                    fail('TABLE_CONFLICT', 'This row changed before removal. Compare its saved cells.', 409)
                removed[change.entry_id] = deepcopy(existing)
                del entries[change.entry_id]
                order.remove(change.entry_id)
                continue
            for index, field in enumerate(FIELDS):
                if change.before is not None and change.before[index] == change.after[index]:
                    continue
                if change.before is not None and current[index] not in (
                    change.before[index],
                    change.after[index],
                ):
                    fail(
                        'TABLE_CONFLICT',
                        f'Row {order.index(change.entry_id) + 1}, {COLUMNS[index]} changed elsewhere. '
                        'Compare before replacing it.',
                        409,
                    )
                existing[field] = change.after[index]
                if field in existing.get('prose_marks', {}):
                    existing['prose_marks'].pop(field)
        rows = [entries[key] for key in order]
        valid, incomplete = [], []
        for row in rows:
            if not row.get('language'):
                row['language'] = request.language
            (valid if row['headword'].strip() and row['preferred'].strip() else incomplete).append(row)
        projected = [GlossaryEntry.model_validate(row) for row in valid]
        old = [GlossaryEntry.model_validate(row) for row in policy['entries']]
        if json_bytes([e.model_dump() for e in projected]) != json_bytes([e.model_dump() for e in old]):
            body = PolicyInput.model_validate(
                {
                    **{k: policy[k] for k in PolicyInput.model_fields if k in policy},
                    'entries': projected,
                    'expected_revision': policy['revision'],
                }
            )
            policy = services.policies.save_in(db, policy_id, body)['policy']
        table = {
            'schema_version': 1,
            'policy_revision': policy['revision'],
            'order': order,
            'incomplete_rows': incomplete,
            'removed_rows': list(removed.values()),
        }
        version = r.save_setting(db, policy_id, 'glossary_table', table, version)
        services.workspace.audit(
            db,
            policy_id,
            'glossary_table.saved',
            {
                'client_id': request.client_id,
                'operation_id': request.operation_id,
                'changed_rows': [p.entry_id for p in request.patches],
                'row_count': len(rows),
                'incomplete_count': len(incomplete),
                'policy_revision': policy['revision'],
            },
        )
        result = _view(policy, rows, version)
        r.finish_operation(db, request.operation_id, payload, result)
        return result


def apply_policy_draft(services, db, policy_id, content):
    """Complete terms apply; unfinished rows remain editable in the collection."""
    r = services.workspace.repo
    rows = content['entries']
    complete = [row for row in rows if row['headword'].strip() and row['preferred'].strip()]
    incomplete = [row for row in rows if not row['headword'].strip() or not row['preferred'].strip()]
    result = services.policies.save_in(
        db, policy_id, PolicyInput.model_validate({**content, 'entries': complete})
    )
    table, version = r.setting(db, policy_id, 'glossary_table', {})
    partial = {row['entry_id']: row for row in table.get('incomplete_rows', [])}
    for row in rows:
        partial.pop(row['entry_id'], None)
    partial.update({row['entry_id']: row for row in incomplete})
    if partial or table:
        ids = [row['entry_id'] for row in rows]
        known = set(ids)
        ids.extend(key for key in partial if key not in known)
        r.save_setting(
            db,
            policy_id,
            'glossary_table',
            {
                **table,
                'schema_version': 1,
                'policy_revision': result['policy']['revision'],
                'incomplete_rows': list(partial.values()),
                'order': ids,
            },
            version,
        )
    return result
