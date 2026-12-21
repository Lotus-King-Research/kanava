"""Shared source phonetics using a pinned, retained BoPhono engine and explicit exceptions."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .contracts import PhoneticEdit, PhoneticRevision, PhoneticUnit, SourceEdition
from .domain import Workspace
from .errors import KanavaError, fail
from .integrity import digest, json_bytes, strict_text
from .policies import governs, selection, supplies_entries
from .storage import identity, now
from .vendor.bophono import UnicodeToApi

ROOT = Path(__file__).with_name('vendor') / 'bophono'


SCHEME = 'LKT'
SILENT_LAYOUT_MARKER = 'ྈ'
PUNCTUATION = {
    '་': ' ',
    '༌': ' ',
    '།': '.',
    '༎': '.',
    '༏': '.',
    '༐': '.',
    '༑': '.',
    '༔': ':',
    '༄': '',
    '༅': '',
    SILENT_LAYOUT_MARKER: '',
}


def retain_profiles(repository, db) -> tuple[str, str, str]:
    provenance = json.loads((ROOT / 'PROVENANCE.json').read_text())
    files = []
    for record in provenance['files']:
        content = (ROOT / record['path']).read_bytes()
        if digest(content) != record['sha256']:
            fail(
                'INTEGRITY_CHECK_FAILED',
                'The installed BoPhono engine or rules differ from their pinned manifest.',
                500,
            )
        files.append({'path': record['path'], 'artifact_ref': repository.artifact(db, content)})
    common = {
        'schema_version': 1,
        'engine': 'Esukhia/bophono',
        'commit': provenance['commit'],
        'unknownSyllableMarker': True,
        'resources': files,
        'word_matching': (
            'Exact retained lexical groups; exception matching permits trailing tsheg/space removal only.'
        ),
        'punctuation': (
            'tsheg→space; shad→period; decorative head marks→empty; explicit source spans retained'
        ),
        'unknowns': 'Source-linked unresolved marker; never silently omitted.',
    }
    legacy = provenance['legacy']
    legacy_resources = [
        {**file, 'artifact_ref': legacy['changed_files'].get(file['path'], file['artifact_ref'])}
        for file in files
        if file['path'] not in legacy['added_files']
    ]
    legacy_common = {**common, 'commit': legacy['commit'], 'resources': legacy_resources}
    kvp_ref = digest(
        json_bytes(
            {
                **legacy_common,
                'profile_id': 'kvp-bophono-0c7872d',
                'schema': 'KVP',
                'guide_differences': (
                    'Maintained engine retains selected ü/é; user exceptions are separate revisions.'
                ),
            }
        )
    )
    lkt_ref = digest(json_bytes({**legacy_common, 'profile_id': 'lkt-bophono-0c7872d', 'schema': SCHEME}))
    current = repository.artifact(
        db,
        {
            **common,
            'profile_id': 'lkt-bophono-e04afca',
            'schema': SCHEME,
            'sanskrit': 'Standard Sanskrit spellings where established, with diacritics removed.',
            'tibetan_vowels': 'Remove acute accents in generated LKT and retain umlauts.',
            'silent_standalone_layout_markers': [SILENT_LAYOUT_MARKER],
        },
    )
    return kvp_ref, lkt_ref, current


def input_fingerprint(snapshot_ref, profile_ref, exceptions_ref):
    return digest(
        json_bytes(
            {'snapshot_ref': snapshot_ref, 'profile_ref': profile_ref, 'exceptions_ref': exceptions_ref}
        )
    )


def said(exceptions):
    """What phonetic exceptions say, apart from the revision of the collection each one comes from. Saving a
    collection again raises that number and changes nothing phonetics are made from."""

    def plain(item):
        return {key: value for key, value in item.items() if key != 'policy_revision'}

    return {
        **exceptions,
        'entries': [plain(item) for item in exceptions['entries']],
        'conflicts': [
            {**conflict, 'entries': [plain(item) for item in conflict['entries']]}
            for conflict in exceptions['conflicts']
        ],
    }


@lru_cache(maxsize=1)
def _lkt_converter() -> UnicodeToApi:
    return UnicodeToApi(schema=SCHEME, options={'unknownSyllableMarker': True})


@lru_cache(maxsize=10000)
def word(text: str) -> str:
    return _lkt_converter().get_api(text)


def validate_correction(text: str, reason: str) -> None:
    if not text.strip() or not reason.strip():
        fail('SCHEMA_INVALID', 'An accepted phonetic correction needs nonblank text and an explanation.')


class Phonetics:
    def __init__(self, workspace: Workspace):
        self.w, self.r = workspace, workspace.repo

    def exceptions(self, db, project_id: str, source_id: str):
        # The same collections and entries govern phonetics as the project's translation policy. Source
        # phonetics are shared by every translation edition, so an edition's own collection never supplies
        # them.
        shared, chosen, choosing = selection(self.r, db, project_id)
        candidates = {}
        for p in self.r.entities(db, 'policy'):
            if (
                p['scope'] == 'edition'
                or not governs(p, project_id, None, shared, chosen)
                or not supplies_entries(p, chosen, choosing)
            ):
                continue
            rank = 1 if p['scope'] == 'project' else 0
            for e in p['entries']:
                if not e['active'] or not e['phonetic'].strip():
                    continue
                key = e['headword'].rstrip('་༌ ')
                value = {
                    'source': key,
                    'phonetic': e['phonetic'],
                    'precedence': rank,
                    'entry_id': e['entry_id'],
                    'policy_id': p['policy_id'],
                    'policy_revision': p['revision'],
                }
                current = candidates.get(key, [])
                if not current or current[0]['precedence'] < rank:
                    candidates[key] = [value]
                elif current[0]['precedence'] == rank:
                    candidates[key].append(value)
        explicit, _ = self.r.setting(db, source_id, 'phonetic_exceptions', [])
        for e in explicit:
            key = e['source'].rstrip('་༌ ')
            candidates[key] = [
                {'source': key, 'phonetic': e['phonetic'], 'precedence': 2, 'entry_id': e['entry_id']}
            ]
        entries, conflicts = [], []
        for key in sorted(candidates):
            items = candidates[key]
            if len({item['phonetic'] for item in items}) > 1:
                conflicts.append({'source': key, 'entries': items})
            else:
                entries.append(items[0])
        return {
            'schema_version': 1,
            'source_edition_id': source_id,
            'entries': entries,
            'conflicts': conflicts,
        }

    def current(self, db, version_id: str, segment_id: int):
        data, _ = self.r.setting(db, version_id, f'phonetic:{segment_id}', None)
        return self.r.load(db, data['record_id'], PhoneticRevision, 'phonetic_revision') if data else None

    def made_from(self, db, revision, snapshot_ref, exceptions, exceptions_ref, same=None):
        """Whether a phonetic revision was made from these word boundaries and exceptions, under its own
        conventions. Exceptions that differ only in the revision of the collection that supplies them are the
        same exceptions (`said`): saving a glossary or its guidelines again leaves phonetics as current as
        they were. `same` remembers that comparison across the passages of one read."""

        def fingerprint(ref):
            return input_fingerprint(snapshot_ref, revision.profile_ref, ref)

        if revision.input_fingerprint == fingerprint(exceptions_ref):
            return True
        if revision.input_fingerprint != fingerprint(revision.exceptions_ref):
            return False
        same = {} if same is None else same
        if revision.exceptions_ref not in same:
            try:
                earlier = self.r.document(db, revision.exceptions_ref)
            except KanavaError:
                earlier = None
            same[revision.exceptions_ref] = earlier is not None and said(earlier) == said(exceptions)
        return same[revision.exceptions_ref]

    def generate(
        self, source_id: str, segment_id: int, *, text_version_id: str | None = None, guard=None
    ) -> PhoneticRevision:
        with self.r.transaction() as db:
            if guard:
                guard(db)
            source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
            version_id = source.active_text_version_id if text_version_id is None else text_version_id
            segment = self.w.segment(db, version_id, segment_id)
            snapshot = self.w.latest_source_snapshot(db, segment.text_version_id, segment_id)
            if snapshot is None:
                fail('TOKEN_SNAPSHOT_INVALID', 'Phonetics need the Tibetan word boundaries first.')
            exceptions = self.exceptions(db, source.project_id, source_id)
            if any(conflict['source'] in segment.source_text for conflict in exceptions['conflicts']):
                fail('POLICY_CONFLICT', 'Resolve conflicting phonetic exceptions for this source passage.')
            exceptions_ref = self.r.artifact(db, exceptions)
            snapshot_ref = self.r.reference(db, snapshot.token_snapshot_id)
            fingerprint = input_fingerprint(snapshot_ref, self.w.phonetic_ref, exceptions_ref)
            current = self.current(db, segment.text_version_id, segment_id)
            if (
                current
                and current.profile_ref == self.w.phonetic_ref
                and self.made_from(db, current, snapshot_ref, exceptions, exceptions_ref)
            ):
                return current
            candidate_id = (
                "phonetic_candidate_" + digest(f"{segment.text_version_id}:{segment_id}:{fingerprint}")[:32]
            )
            if db.execute("SELECT 1 FROM entities WHERE id=?", (candidate_id,)).fetchone():
                candidate, _ = self.r.entity(db, candidate_id, kind="phonetic_candidate")
                return self.r.load(db, candidate["record_id"], PhoneticRevision, "phonetic_revision")
            tokens, units, output, unresolved = snapshot.tokens, [], '', []
            i = 0
            while i < len(tokens):
                token = tokens[i]
                grouped, replacement, kind = [token], None, 'engine'
                if token.kind == 'lexical':
                    # Multiword exceptions win by longest exact source span; no fuzzy relocation.
                    matches = []
                    for entry in exceptions['entries']:
                        for j in range(i, min(len(tokens), i + len(entry['source']) + 1)):
                            value = segment.source_text[token.start : tokens[j].end].rstrip('་༌ ')
                            if value == entry['source']:
                                matches.append((j, entry['phonetic']))
                            if len(value) > len(entry['source']):
                                break
                    if matches:
                        end, replacement = max(matches, key=lambda item: item[0])
                        grouped, kind = tokens[i : end + 1], 'exception'
                if replacement is None:
                    if token.kind == 'whitespace':
                        replacement, kind = token.text, 'whitespace'
                    elif token.kind == 'punctuation' or (
                        SILENT_LAYOUT_MARKER in token.text and all(c in PUNCTUATION for c in token.text)
                    ):
                        replacement = ''.join(PUNCTUATION.get(c, c) for c in token.text)
                        kind = 'punctuation'
                    elif token.text == 'ༀ' or any('\u0f40' <= c <= '\u0fbc' for c in token.text):
                        replacement = word(token.text)
                    else:
                        replacement, kind = (
                            ''.join(
                                str(ord(c) - 0x0F20) if '\u0f20' <= c <= '\u0f29' else c for c in token.text
                            ),
                            'verbatim',
                        )
                unknown = kind == 'engine' and (not replacement or '(?)' in replacement)
                if unknown:
                    replacement = '[unresolved: ' + token.text + ']'
                    unresolved.extend(t.token_id for t in grouped if t.kind == 'lexical')
                if (
                    kind in {'engine', 'exception', 'verbatim'}
                    and output
                    and not output[-1].isspace()
                    and replacement
                    and not replacement[0].isspace()
                ):
                    replacement = ' ' + replacement
                start = len(output)
                output += replacement
                units.append(
                    PhoneticUnit(
                        source_token_ids=[t.token_id for t in grouped],
                        source_start=grouped[0].start,
                        source_end=grouped[-1].end,
                        output_start=start,
                        output_end=len(output),
                        output_text=replacement,
                        origin=kind,
                        unresolved=unknown,
                    )
                )
                i += len(grouped)
            revision = PhoneticRevision(
                phonetic_revision_id=identity('phonetic_'),
                text_version_id=segment.text_version_id,
                segment_id=segment_id,
                revision=current.revision + 1 if current else 1,
                parent_revision=current.revision if current else 0,
                source_token_snapshot_id=snapshot.token_snapshot_id,
                source_sha256=segment.source_sha256,
                profile_ref=self.w.phonetic_ref,
                exceptions_ref=exceptions_ref,
                input_fingerprint=fingerprint,
                output_text=output,
                units=units,
                unresolved_token_ids=unresolved,
                origin='engine',
                actor='lkt-engine',
                change_reason='Generate from pinned word grouping, engine and exceptions',
                created_at=now(),
            )
            # A person's or an agent's explicit correction stays current; the new reading waits as a
            # candidate.
            self.store_in(db, revision, promote=not current or current.origin == 'engine')
            self.r.put_entity(
                db,
                candidate_id,
                "phonetic_candidate",
                {"schema_version": 1, "record_id": revision.phonetic_revision_id},
                0,
                source.project_id,
            )
            return revision

    def store_in(self, db, revision: PhoneticRevision, promote: bool = True):
        source = self.w.segment(db, revision.text_version_id, revision.segment_id)
        snapshot = self.w.load_snapshot(
            db, revision.source_token_snapshot_id, revision.text_version_id, revision.segment_id, 'source'
        )
        ids = [token_id for unit in revision.units for token_id in unit.source_token_ids]
        if (
            ids != [t.token_id for t in snapshot.tokens]
            or ''.join(u.output_text for u in revision.units) != revision.output_text
        ):
            fail(
                'PHONETICS_UNRESOLVED',
                'Phonetics must explicitly account for every source token and output character.',
            )
        source_cursor, output_cursor = 0, 0
        token_map = {t.token_id: t for t in snapshot.tokens}
        for unit in revision.units:
            if not unit.source_token_ids or (unit.source_start, unit.source_end) != (
                token_map[unit.source_token_ids[0]].start,
                token_map[unit.source_token_ids[-1]].end,
            ):
                fail('PHONETICS_UNRESOLVED', 'Phonetic units must reference their exact source token ranges.')
            if (
                (unit.source_start, unit.output_start) != (source_cursor, output_cursor)
                or unit.source_end <= source_cursor
                or unit.output_end < output_cursor
            ):
                fail('PHONETICS_UNRESOLVED', 'Source and phonetic spans must be ordered and contiguous.')
            if revision.output_text[unit.output_start : unit.output_end] != unit.output_text:
                fail('PHONETICS_UNRESOLVED', 'Phonetic spans disagree with their retained output text.')
            source_cursor, output_cursor = unit.source_end, unit.output_end
        if source_cursor != len(source.source_text) or output_cursor != len(revision.output_text):
            fail('PHONETICS_UNRESOLVED', 'Phonetic coverage is incomplete.')
        previous_counter, counter_version = self.r.setting(
            db, revision.text_version_id, f'phonetic_sequence:{revision.segment_id}', {'value': 0}
        )
        revision.revision = previous_counter['value'] + 1
        self.r.save_setting(
            db,
            revision.text_version_id,
            f'phonetic_sequence:{revision.segment_id}',
            {'value': revision.revision},
            counter_version,
        )
        self.r.record(db, revision.phonetic_revision_id, 'phonetic_revision', revision)
        if promote:
            _, setting_version = self.r.setting(
                db, revision.text_version_id, f'phonetic:{revision.segment_id}', None
            )
            self.r.save_setting(
                db,
                revision.text_version_id,
                f'phonetic:{revision.segment_id}',
                {'record_id': revision.phonetic_revision_id},
                setting_version,
            )
        self.w.audit(
            db,
            revision.text_version_id,
            'phonetics.generated' if promote else 'phonetics.proposed',
            {'segment_id': revision.segment_id, 'phonetic_revision_id': revision.phonetic_revision_id},
        )

    def edit(self, source_id: str, segment_id: int, request: PhoneticEdit, *, text_version_id: str):
        payload = {
            'source_id': source_id,
            'text_version_id': text_version_id,
            'segment_id': segment_id,
            'request': request.model_dump(),
        }
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
            if source.active_text_version_id != text_version_id:
                fail('TARGET_STALE', 'The phonetic edit belongs to a different source version.', 409)
            segment = self.w.segment(db, text_version_id, segment_id)
            current = self.current(db, segment.text_version_id, segment_id)
            if not current or current.revision != request.expected_revision:
                fail(
                    'REVISION_CONFLICT',
                    'The phonetic revision changed before this correction was saved.',
                    409,
                )
            text = strict_text(request.text)
            validate_correction(text, request.reason)
            snapshot = self.w.load_snapshot(
                db, current.source_token_snapshot_id, segment.text_version_id, segment_id, 'source'
            )
            from .storage import editor_actor

            actor = editor_actor()
            origin = 'agent' if actor == 'agent' else 'human'
            revision = current.model_copy(
                update={
                    'phonetic_revision_id': identity('phonetic_'),
                    'revision': current.revision + 1,
                    'parent_revision': current.revision,
                    'output_text': text,
                    'unresolved_token_ids': [],
                    'origin': origin,
                    'actor': actor,
                    'change_reason': request.reason,
                    'created_at': now(),
                    'units': [
                        PhoneticUnit(
                            source_token_ids=[t.token_id for t in snapshot.tokens],
                            source_start=0,
                            source_end=len(segment.source_text),
                            output_start=0,
                            output_end=len(text),
                            output_text=text,
                            origin=origin,
                            unresolved=False,
                        )
                    ],
                }
            )
            self.store_in(db, revision)
            result = revision.model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result
