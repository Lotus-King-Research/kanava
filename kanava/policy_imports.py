"""Retained glossary inputs, explicit field mapping and atomic preview acceptance."""

from __future__ import annotations

import csv
import io
import json
import sys

from pydantic import ValidationError

from .contracts import GlossaryEntry, Guidelines, PolicyInput, Project
from .errors import fail
from .integrity import digest, json_bytes
from .storage import editor_actor, identity, now

FIELDS = tuple(GlossaryEntry.model_fields) + (
    'reference_title',
    'reference_author',
    'reference_url',
    'reference_locator',
    'reference_passage',
)
LISTS = {'aliases', 'allowed', 'discouraged'}
BOOLEANS = {'active', 'mandatory'}
csv.field_size_limit(sys.maxsize)


class PolicyImports:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def inspect(self, request, operation_id):
        payload = request.model_dump()
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            name, guidelines = request.filename, None
            try:
                if request.format == 'json':
                    document = json.loads(request.text.lstrip('\ufeff'))
                    if isinstance(document, dict):
                        name = document.get('name', name)
                        guidelines = (
                            Guidelines.model_validate(document['guidelines']).model_dump()
                            if 'guidelines' in document
                            else None
                        )
                        rows = document.get('entries')
                    else:
                        rows = document
                    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                        raise ValueError(
                            'JSON must contain an array of entry objects, directly or under entries.'
                        )
                    columns = list(dict.fromkeys(key for row in rows for key in row))
                else:
                    reader = csv.reader(
                        io.StringIO(request.text, newline=''),
                        delimiter=',' if request.format == 'csv' else '\t',
                        strict=True,
                    )
                    columns = next(reader, [])
                    if columns:
                        columns[0] = columns[0].removeprefix('\ufeff')
                    if any(not column for column in columns) or len(set(columns)) != len(columns):
                        raise ValueError('Every column needs a distinct, nonempty header.')
                    rows = []
                    for number, values in enumerate(reader, 2):
                        if not values:
                            continue
                        if len(values) != len(columns):
                            raise ValueError(
                                f'Record {number} has {len(values)} cells; the header has {len(columns)}.'
                            )
                        rows.append(dict(zip(columns, values, strict=True)))
                if not columns and not guidelines:
                    raise ValueError('The input has no glossary columns or guideline sections.')
                if not isinstance(name, str):
                    raise ValueError('The collection name must be text.')
            except (ValueError, TypeError, csv.Error) as exc:
                fail('SCHEMA_INVALID', f'Import could not be read: {exc}')
            result = self._retain_source(db, request, name, guidelines, rows, columns)
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def _retain_source(self, db, request, name, guidelines, rows, columns):
        source_id = identity('policy_source_')
        source = {
            'schema_version': 1,
            'source_id': source_id,
            'filename': request.filename,
            'format': request.format,
            'original_text_ref': self.r.artifact(
                db, request.text.encode('utf-8'), 'text/plain; charset=utf-8'
            ),
            'rows_ref': self.r.artifact(db, rows),
            'columns': columns,
            'name': name,
            'guidelines': guidelines,
            'row_count': len(rows),
            'created_at': now(),
        }
        self.r.record(db, source_id, 'policy_import_source', source)
        return {**source, 'sample': rows[:10], 'fields': FIELDS}

    @staticmethod
    def project_candidate(text):
        try:
            data = json.loads(text)
        except ValueError:
            fail(
                'POLICY_INVALID',
                'The glossary and guidelines file must contain a Kanava PolicyInput JSON object.',
            )
        if not isinstance(data, dict):
            fail(
                'POLICY_INVALID',
                'The glossary and guidelines file must contain a Kanava PolicyInput JSON object.',
            )
        candidate = PolicyInput.model_validate(
            {**data, 'scope': 'project', 'scope_id': None, 'expected_revision': 0}
        )
        if not candidate.active:
            fail('GLOSSARY_SCOPE', 'Choose an active glossary for the project.')
        return candidate, data.get('entries', [])

    def retain_project_source(self, db, request, candidate, rows, operation_id):
        payload = request.model_dump()
        prior = self.r.operation(db, operation_id, payload)
        if prior is not None:
            return prior
        columns = list(dict.fromkeys(key for row in rows for key in row))
        source = self._retain_source(
            db, request, candidate.name, candidate.guidelines.model_dump(), rows, columns
        )
        self.r.finish_operation(db, operation_id, payload, source)
        return source

    def _context(self, db):
        return digest(
            json_bytes(
                {
                    'policies': self.r.entities(db, 'policy'),
                    'editions': self.r.entities(db, 'translation_edition'),
                    'selections': [
                        dict(row)
                        for row in db.execute(
                            "SELECT scope,version,data FROM settings WHERE key='shared_policies' ORDER "
                            "BY scope"
                        )
                    ],
                }
            )
        )

    def _scope(self, db, scope, scope_id):
        if scope == 'global':
            if scope_id is not None:
                fail('SCHEMA_INVALID', 'Library collections have no project or edition scope ID.')
        elif scope == 'project':
            self.r.entity(db, scope_id, Project, 'project')
        else:
            self.w.working_edition(db, scope_id)

    @staticmethod
    def _entry(row, mapping, language, source_id, number):
        entry = {'entry_id': 'term_' + digest(f'{source_id}:{number}')[:32], 'language': language}
        reference = {}
        for field, column in mapping.items():
            value = row.get(column, '')
            if value == '' or value is None:
                continue
            if field in LISTS:
                if isinstance(value, str):
                    value = (
                        json.loads(value)
                        if value.lstrip().startswith('[')
                        else [v.strip() for v in value.split(';') if v.strip()]
                    )
            elif field in BOOLEANS and isinstance(value, str):
                word = value.strip().casefold()
                if word not in {'true', 'false', 'yes', 'no', '1', '0'}:
                    raise ValueError(f'{field} must be true/false, yes/no or 1/0.')
                value = word in {'true', 'yes', '1'}
            elif field in {'references', 'prose_marks'} and isinstance(value, str):
                value = json.loads(value)
            if field.startswith('reference_'):
                reference[field.removeprefix('reference_')] = value
            else:
                entry[field] = value
        if reference:
            entry['references'] = [*entry.get('references', []), {'title': '', **reference}]
        validated = GlossaryEntry.model_validate(entry)
        if not validated.headword.strip() or not validated.preferred.strip():
            raise ValueError('Tibetan term and preferred rendering cannot be blank.')
        return validated.model_dump()

    def preview(self, request, operation_id):
        payload = request.model_dump()
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            source = self.r.load(db, request.source_id, kind='policy_import_source')
            if set(request.mapping) - set(FIELDS) or set(request.mapping.values()) - set(source['columns']):
                fail('SCHEMA_INVALID', 'Map available columns to supported glossary fields.')
            self._scope(db, request.scope, request.scope_id)
            old = None
            if request.policy_id:
                old, _ = self.r.entity(db, request.policy_id, kind='policy')
                if (old['scope'], old['scope_id']) != (request.scope, request.scope_id):
                    fail('POLICY_CONFLICT', 'The destination collection belongs to a different scope.')
            policy_id = request.policy_id or identity('policy_')
            entries = list(old['entries']) if old else []
            signatures = {
                json_bytes({k: v for k, v in entry.items() if k != 'entry_id'}): entry['entry_id']
                for entry in entries
            }
            keys = {}
            for entry in entries:
                keys.setdefault((entry['headword'], entry['language'].lower(), entry['context']), []).append(
                    entry
                )
            ids = {entry['entry_id'] for entry in entries}
            rows, errors, duplicates = [], [], []
            skipped = 0
            for number, row in enumerate(self.r.document(db, source['rows_ref']), 1):
                try:
                    entry = self._entry(row, request.mapping, request.language, request.source_id, number)
                    signature = json_bytes({k: v for k, v in entry.items() if k != 'entry_id'})
                    key = (entry['headword'], entry['language'].lower(), entry['context'])
                    matches = keys.get(key, [])
                    identical = signature in signatures
                    if matches:
                        duplicates.append(
                            {
                                'row': number,
                                'headword': entry['headword'],
                                'identical': identical,
                                'existing_entry_ids': [item['entry_id'] for item in matches],
                            }
                        )
                        if request.duplicates == 'reject':
                            raise ValueError('A term with the same language and context already exists.')
                    if identical and request.duplicates == 'skip_identical':
                        rows.append({'row': number, 'state': 'skipped', 'entry': entry})
                        skipped += 1
                        continue
                    if entry['entry_id'] in ids:
                        raise ValueError(
                            'Entry ID is repeated. Skip identical entries, or leave Entry ID unmapped to '
                            'generate distinct IDs.'
                        )
                    ids.add(entry['entry_id'])
                    entries.append(entry)
                    keys.setdefault(key, []).append(entry)
                    signatures[signature] = entry['entry_id']
                    rows.append({'row': number, 'state': 'import', 'entry': entry})
                except (ValueError, TypeError) as exc:
                    message = (
                        '; '.join(
                            f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors()
                        )
                        if isinstance(exc, ValidationError)
                        else str(exc)
                    )
                    error = {'row': number, 'message': message}
                    errors.append(error)
                    rows.append({**error, 'state': 'invalid'})
            guidelines = (
                source['guidelines']
                if request.include_guidelines and source['guidelines'] is not None
                else old['guidelines']
                if old
                else Guidelines().model_dump()
            )
            candidate = PolicyInput(
                name=old['name'] if old else request.name,
                scope=request.scope,
                scope_id=request.scope_id,
                expected_revision=old['revision'] if old else 0,
                entries=entries,
                guidelines=guidelines,
                active=old['active'] if old else True,
            )
            projected = {
                'schema_version': 1,
                'policy_id': policy_id,
                **candidate.model_dump(exclude={'expected_revision'}),
                'revision': candidate.expected_revision + 1,
                'updated_at': now(),
            }
            conflicts = []
            for edition in self.r.entities(db, 'translation_edition'):
                if edition.get('continued_by'):
                    continue
                if request.scope == 'project' and request.scope_id != edition['project_id']:
                    continue
                if request.scope == 'edition' and request.scope_id != edition['translation_edition_id']:
                    continue
                effective = self.s.policies.effective(
                    db, self.w.edition(db, edition['translation_edition_id']), override=projected
                )
                for conflict in effective['conflicts']:
                    if any(
                        entry['collection_id'] == policy_id
                        and entry['headword'] == conflict['headword']
                        and entry['context'] == conflict['context']
                        and entry['entry_id'] in conflict['entry_ids']
                        for entry in effective['entries']
                    ):
                        conflicts.append(
                            {
                                'edition_id': edition['translation_edition_id'],
                                'edition_name': edition['name'],
                                **conflict,
                            }
                        )
            # Internal contradictions also matter when a new library collection has no consumers yet.
            for (headword, language, context), terms in keys.items():
                mandatory = {entry['preferred'] for entry in terms if entry['active'] and entry['mandatory']}
                if len(mandatory) > 1:
                    conflicts.append(
                        {
                            'edition_id': None,
                            'headword': headword,
                            'language': language,
                            'context': context,
                            'message': 'Mandatory renderings in this collection disagree.',
                        }
                    )
            preview_id = identity('policy_preview_')
            document = {
                'schema_version': 1,
                'preview_id': preview_id,
                'source_id': request.source_id,
                'source_ref': self.r.reference(db, request.source_id),
                'configuration': request.model_dump(),
                'policy_id': policy_id,
                'candidate': candidate.model_dump(),
                'context_sha256': self._context(db),
                'rows_ref': self.r.artifact(db, rows),
                'errors': errors,
                'duplicates': duplicates,
                'conflicts': conflicts,
                'row_count': len(rows),
                'import_count': len(entries) - len(old['entries'] if old else []),
                'skipped_count': skipped,
                'unmapped_columns': [
                    column for column in source['columns'] if column not in request.mapping.values()
                ],
                'created_at': now(),
            }
            self.r.record(db, preview_id, 'policy_import_preview', document)
            result = self._summary(document)
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    @staticmethod
    def _summary(document):
        return {
            key: document[key]
            for key in [
                'preview_id',
                'policy_id',
                'row_count',
                'import_count',
                'skipped_count',
                'unmapped_columns',
            ]
        } | {
            'name': document['candidate']['name'],
            'guidelines': document['candidate']['guidelines'],
            **{key + '_count': len(document[key]) for key in ['errors', 'duplicates', 'conflicts']},
            **{key: document[key][:100] for key in ['errors', 'duplicates', 'conflicts']},
        }

    def rows(self, preview_id, after=0, limit=50):
        if after < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid import preview page.')
        with self.r.connection() as db:
            preview = self.r.load(db, preview_id, kind='policy_import_preview')
            rows = self.r.document(db, preview['rows_ref'])
            return {
                'items': rows[after : after + limit],
                'total': len(rows),
                'next_after': after + limit if after + limit < len(rows) else None,
            }

    def report(self, preview_id):
        with self.r.connection() as db:
            return self.r.load(db, preview_id, kind='policy_import_preview')

    def accept(self, preview_id, acknowledgement, operation_id):
        payload = {'preview_id': preview_id, 'acknowledge_findings': acknowledgement}
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            preview = self.r.load(db, preview_id, kind='policy_import_preview')
            accepted_id = preview_id + '_accepted'
            if db.execute('SELECT 1 FROM records WHERE id=?', (accepted_id,)).fetchone():
                result = self.r.load(db, accepted_id, kind='policy_import_acceptance')['result']
                self.r.finish_operation(db, operation_id, payload, result)
                return result
            if preview['errors']:
                fail('SCHEMA_INVALID', 'Resolve the invalid rows and preview the import again.')
            if (preview['duplicates'] or preview['conflicts']) and not acknowledgement:
                fail(
                    'POLICY_IMPORT_ACKNOWLEDGEMENT',
                    'Review and acknowledge the duplicate/conflict report before importing.',
                )
            if self._context(db) != preview['context_sha256']:
                fail(
                    'REVISION_CONFLICT',
                    'Collections or their use changed after this preview. Preview the import again.',
                    409,
                )
            candidate = PolicyInput.model_validate(preview['candidate'])
            result = self.s.policies.save_in(db, preview['policy_id'], candidate)
            self.r.record(
                db,
                accepted_id,
                'policy_import_acceptance',
                {
                    'schema_version': 1,
                    'preview_ref': self.r.reference(db, preview_id),
                    'source_ref': preview['source_ref'],
                    'result': result,
                    'policy_record_id': db.execute(
                        'SELECT record_id FROM entities WHERE id=?', (preview['policy_id'],)
                    ).fetchone()[0],
                    'actor': editor_actor(),
                    'acknowledge_findings': acknowledgement,
                    'created_at': now(),
                },
            )
            self.r.finish_operation(db, operation_id, payload, result)
            return result
