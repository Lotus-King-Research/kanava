"""Revisioned editorial content with exact, independently retained anchor identity."""

from __future__ import annotations

import json

from .contracts import AnnotationSave, Project
from .domain import Workspace
from .errors import KanavaError, fail
from .integrity import digest
from .storage import SYSTEM_ACTOR, editor_actor, now

ANCHOR_FIELDS = (
    'anchor_side',
    'draft_sequence',
    'text_version_id',
    'segment_id',
    'translation_edition_id',
    'revision',
    'start',
    'end',
    'anchor_text',
)


# Where a note is, which changes with the number of its passage when others are split or merged.
WHEREABOUTS = frozenset(
    {
        'text_version_id',
        'translation_edition_id',
        'segment_id',
        'additional_segments',
        'anchor_ref',
        'previous_anchor_ref',
        'anchor_current',
        'annotation_ref',
        'annotation_revision',
        'entity_version',
        'thread_ref',
    }
)


def said_in(note):
    """A note as evidence, without where it is: the same before and after its passage was numbered again."""
    value = {key: item for key, item in note.items() if key not in WHEREABOUTS}
    # The tag of the point a note is about names the point by the passage's place too.
    value['tags'] = ['point' if tag.startswith('point:') else tag for tag in note.get('tags', [])]
    return value


# Lists an omitted value keeps (other passages; marks while the body is unchanged) and an explicitly empty one
# clears.
CLEARABLE = ('additional_segments', 'body_marks')


def attachment_fingerprint(payload, annotation):
    """
    An explicitly emptied list differs from an omitted one, which keeps the old values; the serialized request
    leaves both out, so the operation fingerprint names each explicit clear.
    """
    for field in CLEARABLE:
        if (
            field in type(annotation).model_fields
            and field in annotation.model_fields_set
            and not getattr(annotation, field)
        ):
            payload[f'clear_{field}'] = True
    return payload


# When each explicit clear entered the fingerprint: #224 named other passages, #252 named body marks (both
# merged 4 December 2026; these times follow their deploys). An operation recorded since cannot have left its
# clear unnamed.
NAMED_SINCE = {'additional_segments': '2026-12-04T13:00:00.000Z', 'body_marks': '2026-12-04T22:00:00.000Z'}


def previous_operation(repo, db, operation_id, payload):
    (
        """The receipt of an operation already applied. One recorded before its explicit clears were named """
        "has a fingerprint\n"
        "that cannot tell a clear from a keep, so its receipt decides: a retried clear gets it when the list "
        "it clears is\n"
        "empty there, instead of IDEMPOTENCY_CONFLICT, and never the receipt of a keep. An operation "
        "recorded since is held\n"
        "to its exact fingerprint, so a keep saved today never answers a clear that reuses its ID."
    )
    try:
        return repo.operation(db, operation_id, payload)
    except KanavaError as error:
        if error.code != 'IDEMPOTENCY_CONFLICT':
            raise
        recorded = db.execute(
            'SELECT created_at FROM operations WHERE idempotency_key=?', (operation_id,)
        ).fetchone()[0]
        unnamed = [
            field for field in CLEARABLE if payload.get(f'clear_{field}') and recorded < NAMED_SINCE[field]
        ]
        if not unnamed:
            raise
        earlier = {k: v for k, v in payload.items() if k not in {f'clear_{field}' for field in unnamed}}
        try:
            receipt = repo.operation(db, operation_id, earlier)
        except KanavaError as again:
            if again.code != 'IDEMPOTENCY_CONFLICT':
                raise
            raise error from None
        if isinstance(receipt, dict) and not any(receipt.get(field) for field in unnamed):
            return receipt
        raise error


class Annotations:
    def __init__(self, workspace: Workspace):
        self.w, self.r = workspace, workspace.repo
        self.on_saved = None

    def save(self, project_id: str, annotation_id: str, request: AnnotationSave):
        with self.r.transaction() as db:
            return self.save_in(db, project_id, annotation_id, request)

    def save_in(
        self,
        db,
        project_id,
        annotation_id,
        request,
        *,
        actor=None,
        notify=True,
        extra=None,
        source_cache=None,
    ):
        actor = editor_actor() if actor is None else actor
        payload = attachment_fingerprint(
            {'project_id': project_id, 'annotation_id': annotation_id, 'request': request.model_dump()},
            request.annotation,
        )
        previous = previous_operation(self.r, db, request.operation_id, payload)
        if previous is not None:
            return previous
        self.r.entity(db, project_id, Project, 'project')
        # Inherited values are filled in on a copy; the caller's request still says what it supplied.
        a = request.annotation.model_copy(deep=True)
        from .contracts import validate_prose_marks

        try:
            validate_prose_marks(a.body, a.body_marks)
        except ValueError as exc:
            fail('SCHEMA_INVALID', str(exc))
        if a.state == 'closed' and not a.parent_annotation_id and not a.closure_reason.strip():
            fail(
                'SCHEMA_INVALID',
                'Give a reason to close this note. Choose Resolve note if its request was addressed.',
            )
        if a.parent_annotation_id and a.assigned_to == 'translator':
            fail('SCHEMA_INVALID', 'Assign the original note to Translator.')
        old = None
        if request.expected_revision:
            old, old_version = self.r.entity(db, annotation_id, kind='annotation')
            if old['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'The note belongs to another project.')
            if old_version != request.expected_revision:
                fail('REVISION_CONFLICT', 'This note changed in another window.', 409)
            if 'additional_segments' not in a.model_fields_set:
                inherited = old.get('additional_segments', [])
                # Passage numbers belong to one source version: in another they would name other passages.
                if inherited and old.get('text_version_id') != a.text_version_id:
                    fail(
                        'ANNOTATION_ANCHOR_UNRESOLVED',
                        "Choose this note's other passages again in its new source version.",
                        409,
                    )
                a.additional_segments = inherited
            if 'body_marks' not in a.model_fields_set and a.body == old['body']:
                from .contracts import Mark

                a.body_marks = [Mark.model_validate(m) for m in old.get('body_marks', [])]
        # Validate the attachments the note will keep, inherited or requested.
        if a.additional_segments:
            if (
                a.anchor_side != 'source'
                or not a.text_version_id
                or a.segment_id is None
                or a.start is not None
            ):
                fail('SCHEMA_INVALID', 'Multiple passage attachments require whole source-passage anchors.')
            if len({a.segment_id, *a.additional_segments}) != len(a.additional_segments) + 1:
                fail('SCHEMA_INVALID', 'Each note attachment must identify a distinct passage.')
            for sid in a.additional_segments:
                self.w.segment(db, a.text_version_id, sid)
        if (
            old
            and old['type'] != a.type
            and db.execute(
                (
                    "SELECT 1 FROM entities WHERE kind='annotation' AND json_extract(data,"
                    "'$.parent_annotation_id')=? LIMIT 1"
                ),
                (annotation_id,),
            ).fetchone()
        ):
            fail('ANNOTATION_TYPE_CONFLICT', 'Notes with replies cannot change type.', 409)
        # A voice note's recording is its content (voice_notes.py); the words beside it may be empty.
        voice = (extra or {}).get('voice') or (old or {}).get('voice')
        if not (
            a.body.strip() or a.raw_apparatus.strip() or a.variants or a.reference or a.reference_ids or voice
        ):
            fail('SCHEMA_INVALID', 'A note needs content, a reference, or a variant reading.')
        if a.type != 'pedurma' and (a.variants or a.lemma or a.original_marker or a.raw_apparatus):
            fail('SCHEMA_INVALID', 'Variant readings and apparatus fields belong to Pedurma notes.')
        if any(not v.witness.strip() or not v.reading.strip() for v in a.variants):
            fail('SCHEMA_INVALID', 'Each variant needs a witness and its reading.')
        parent_id, seen = a.parent_annotation_id, {annotation_id}
        while parent_id:
            if parent_id in seen:
                fail('ANNOTATION_CYCLE', 'Replies cannot form a cycle.')
            seen.add(parent_id)
            parent, _ = self.r.entity(db, parent_id, kind='annotation')
            if parent['project_id'] != project_id or parent['type'] != a.type:
                fail('TARGET_MISMATCH', 'A reply must use the parent note’s project and kind.')
            parent_id = parent.get('parent_annotation_id')
        if len(a.reference_ids) != len(set(a.reference_ids)):
            fail('SCHEMA_INVALID', 'Choose each bibliography reference once.')
        reference_refs, witness_refs = [], []
        for ref_id in a.reference_ids:
            reference, _ = self.r.entity(db, ref_id, kind='bibliography')
            if reference['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'The bibliography reference belongs to another project.')
            record = db.execute('SELECT record_id FROM entities WHERE id=?', (ref_id,)).fetchone()[0]
            reference_refs.append(self.r.reference(db, record))
        unchanged_variants = old is not None and old.get('variants') == [v.model_dump() for v in a.variants]
        for variant in a.variants:
            if variant.witness_id and not unchanged_variants:
                witness, _ = self.r.entity(db, variant.witness_id, kind='witness')
                if witness['project_id'] != project_id or witness['siglum'] != variant.witness:
                    fail('TARGET_MISMATCH', 'The witness identity and displayed siglum must agree.')
                record = db.execute(
                    'SELECT record_id FROM entities WHERE id=?', (variant.witness_id,)
                ).fetchone()[0]
                witness_refs.append(self.r.reference(db, record))
        # A body/lifecycle edit can retain an unresolved, immutable historical anchor.
        same_anchor = (
            old is not None
            and all(old.get(k) == getattr(a, k) for k in ANCHOR_FIELDS)
            and old.get('additional_segments', []) == a.additional_segments
        )
        old_anchor_ref = None
        inherited = None
        if not old and a.parent_annotation_id:
            inherited, _ = self.r.entity(db, a.parent_annotation_id, kind='annotation')
            if any(inherited.get(k) != getattr(a, k) for k in ANCHOR_FIELDS):
                fail(
                    'TARGET_MISMATCH',
                    'A reply must remain attached to the same passage and edition as its parent.',
                )
        if inherited:
            anchor_ref, text_hash = inherited['anchor_ref'], inherited['anchor_text_sha256']
        elif same_anchor:
            anchor_ref, text_hash = old['anchor_ref'], old['anchor_text_sha256']
        else:
            if old and not a.reattachment_reason.strip():
                fail('ANNOTATION_ANCHOR_UNRESOLVED', 'Explain why the note’s anchor is changing.', 409)
            anchor_ref, text = self._anchor(db, project_id, a, source_cache=source_cache)
            text_hash = digest(text) if text is not None else None
            if old:
                record = db.execute('SELECT record_id FROM entities WHERE id=?', (annotation_id,)).fetchone()[
                    0
                ]
                old_anchor_ref = self.r.reference(db, record)
        if old and old.get('reference_ids', []) == a.reference_ids:
            reference_refs = old.get('reference_refs', reference_refs)
        if old and old.get('variants') == [v.model_dump() for v in a.variants]:
            witness_refs = old.get('witness_refs', witness_refs)
        attribution = {
            k: old[k]
            for k in (
                'research_result_id',
                'research_result_ref',
                'execution_ref',
                'translator_result',
                'translator_job_id',
                'imported_note_id',
                'imported_note_ref',
                'imported_disposition',
                'package_id',
                'assets',
                'issue_resolution',
                'voice',
            )
            if old and k in old
        }
        record = {
            **attribution,
            'schema_version': 1,
            'annotation_id': annotation_id,
            'project_id': project_id,
            **a.model_dump(),
            'annotation_revision': request.expected_revision + 1,
            'anchor_ref': anchor_ref,
            'anchor_text_sha256': text_hash,
            'previous_anchor_ref': old_anchor_ref,
            'reference_refs': reference_refs,
            'witness_refs': witness_refs,
            'actor': old.get('actor', SYSTEM_ACTOR) if old else actor,
            'created_at': old.get('created_at', old['updated_at']) if old else now(),
            'last_actor': actor,
            'updated_at': now(),
            **(extra or {}),
        }
        revision = self.r.put_entity(
            db, annotation_id, 'annotation', record, request.expected_revision, project_id
        )
        result = {**record, 'entity_version': revision}
        self.r.finish_operation(db, request.operation_id, payload, result)
        if notify and self.on_saved:
            self.on_saved(db, old, result)
        return result

    def _anchor(self, db, project_id, a, *, source_cache=None):
        anchor_ref, text = None, None
        if a.text_version_id:
            cache = {} if source_cache is None else source_cache
            if project_id not in cache:
                pending = [
                    v
                    for s in self.r.entities(db, 'source_edition', project_id)
                    for v in (s['base_text_version_id'], s['active_text_version_id'])
                ]
                versions = set()
                while pending:
                    version_id = pending.pop()
                    if version_id in versions:
                        continue
                    versions.add(version_id)
                    parent = self.w.version(db, version_id).parent_text_version_id
                    if parent:
                        pending.append(parent)
                cache[project_id] = versions
            versions = cache[project_id]
            if a.text_version_id not in versions:
                fail('TARGET_MISMATCH', 'The note’s source version belongs to another project.')
            if a.segment_id is not None:
                text = self.w.segment(db, a.text_version_id, a.segment_id).source_text
                anchor_ref = self.r.reference(db, a.text_version_id)
        elif a.segment_id is not None:
            fail('SCHEMA_INVALID', 'A passage anchor needs its exact source version.')
        if a.translation_edition_id:
            edition = self.w.edition(db, a.translation_edition_id)
            if edition.project_id != project_id or edition.text_version_id != a.text_version_id:
                fail('TARGET_MISMATCH', 'The note’s edition and source version do not match.')
        if a.anchor_side == 'target':
            if not a.translation_edition_id or a.segment_id is None:
                fail('SCHEMA_INVALID', 'A translation anchor needs an edition and passage.')
            if a.draft_sequence is not None:
                draft = self.w.draft(db, a.translation_edition_id, a.segment_id)
                if draft is None or draft['sequence'] != a.draft_sequence:
                    fail('DRAFT_CONFLICT', 'The translation changed before this note was saved.', 409)
                if a.revision is not None and a.revision != draft['base_revision']:
                    fail(
                        'TARGET_MISMATCH', 'The note’s revision does not match the draft it was attached to.'
                    )
                text, anchor_ref = draft['text'], self.r.artifact(db, draft)
            else:
                row = db.execute(
                    'SELECT id FROM revisions WHERE edition_id=? AND segment_id=? AND revision=?',
                    (a.translation_edition_id, a.segment_id, a.revision),
                ).fetchone()
                if row is None:
                    fail('ARTIFACT_DEPENDENCY_MISSING', 'The note’s translation revision is unavailable.')
                pair = self.r.load(db, row[0], kind='pair_revision')
                text, anchor_ref = pair['target_text'], self.r.reference(db, row[0])
        if (a.start is None) != (a.end is None):
            fail('SCHEMA_INVALID', 'A note’s range needs both start and end offsets.')
        if a.start is not None:
            if (
                text is None
                or not 0 <= a.start <= a.end <= len(text)
                or text[a.start : a.end] != a.anchor_text
            ):
                fail(
                    'ANNOTATION_ANCHOR_UNRESOLVED',
                    'The selected passage no longer matches the note’s exact range.',
                    409,
                )
        elif a.anchor_text:
            fail('SCHEMA_INVALID', 'Quoted anchor text needs its exact range.')
        return anchor_ref, text

    def review_notes(self, db, pair, *, cache=None):
        """Retain the same current note evidence used by research and external review.

        The historical name is kept for native review callers. A stale anchor is
        disclosed evidence, not a reason to silently omit the note's current state.
        """
        return self.evidence_notes(db, pair, cache=cache)

    def evidence_notes(self, db, pair, *, cache=None):
        """Select current notes in the exact source/edition scope, in stable ID order.

        Whole-project notes and secondary attachments apply. Replies inherit their
        thread's attachments even after reattachment. Their own body and anchor
        remain available with the current thread disposition.
        """
        pair = pair if isinstance(pair, dict) else pair.model_dump()
        cache = {} if cache is None else cache
        scope = (
            'evidence-notes-v1',
            pair['project_id'],
            pair['text_version_id'],
            pair['translation_edition_id'],
        )
        if scope not in cache:
            # Walk from each selected parent to its indexed replies, then fetch the selected IDs.
            # Unary + removes SQLite's TEXT affinity on p.id so the JSON expression index applies.
            rows = db.execute(
                (
                    "WITH RECURSIVE selected(id) AS (\n"
                    "                SELECT id FROM entities WHERE project_id=:project_id AND "
                    "kind='annotation'\n"
                    "                AND json_extract(data,'$.type') IN ('editorial','research','pedurma')\n"
                    "                AND (json_extract(data,'$.text_version_id') IS NULL OR "
                    "json_extract(data,'$.text_version_id')=:text_version_id)\n"
                    "                AND (json_extract(data,'$.translation_edition_id') IS NULL OR "
                    "json_extract(data,'$.translation_edition_id')=:translation_edition_id)\n"
                    "                UNION\n"
                    "                SELECT e.id FROM selected p CROSS JOIN entities e\n"
                    "                ON json_extract(e.data,'$.parent_annotation_id') = +p.id\n"
                    "                WHERE e.project_id=:project_id AND e.kind='annotation'\n"
                    "            ) SELECT e.record_id,e.version FROM selected CROSS JOIN entities e\n"
                    "              USING(id) ORDER BY e.id"
                ),
                pair,
            )
            cache[scope] = []
            for row in rows:
                ref = self.r.reference(db, row['record_id'])
                cache[scope].append(
                    {**self.r.document(db, ref), 'annotation_ref': ref, 'entity_version': row['version']}
                )
        by_id = {note['annotation_id']: note for note in cache[scope]}
        source_scope = (None, pair['text_version_id'])
        edition_scope = (None, pair['translation_edition_id'])
        values = []
        for note in cache[scope]:
            chain, seen = [note], {note['annotation_id']}
            parent = note.get('parent_annotation_id')
            while parent in by_id and parent not in seen:
                chain.append(by_id[parent])
                seen.add(parent)
                parent = by_id[parent].get('parent_annotation_id')
            attachments = [
                item
                for item in chain
                if item.get('text_version_id') in source_scope
                and item.get('translation_edition_id') in edition_scope
                and (
                    item.get('segment_id') in {None, pair['segment_id']}
                    or pair['segment_id'] in item.get('additional_segments', [])
                )
            ]
            # Nothing transcribes a recording yet: a voice note with no words says nothing to a model.
            if not attachments or note.get('voice') and not note.get('body', '').strip():
                continue
            attachment = attachments[0]
            primary = note.get('segment_id')
            reasons = []
            current_anchor = None
            anchor_ref = note.get('anchor_ref')
            if note.get('text_version_id') not in source_scope:
                reasons.append('source_version_changed')
            if note.get('translation_edition_id') not in edition_scope:
                reasons.append('translation_edition_changed')
            if primary is not None and not reasons:
                if not anchor_ref:
                    reasons.append('anchor_reference_unavailable')
                elif not db.execute('SELECT 1 FROM artifacts WHERE hash=?', (anchor_ref,)).fetchone():
                    reasons.append('anchor_artifact_unavailable')
                if note.get('anchor_side', 'source') == 'source':
                    if primary == pair['segment_id']:
                        expected = pair.get('source_sha256')
                        if expected is None:
                            expected = self.w.segment(db, pair['text_version_id'], primary).source_sha256
                    else:
                        row = db.execute(
                            'SELECT source_text FROM segments WHERE text_version_id=? AND segment_id=?',
                            (pair['text_version_id'], primary),
                        ).fetchone()
                        expected = digest(row[0]) if row else None
                    if expected is None:
                        reasons.append('primary_source_attachment_unavailable')
                    elif expected != note.get('anchor_text_sha256'):
                        reasons.append('source_text_changed')
                    current_anchor = {
                        'side': 'source',
                        'segment_id': primary,
                        'text_version_id': pair['text_version_id'],
                        'text_sha256': expected,
                    }
                else:
                    if primary == pair['segment_id']:
                        target = pair.get('target_text', pair.get('text', ''))
                        target_sequence = pair.get('draft_sequence', pair.get('sequence', 0))
                        target_revision = pair.get('revision', 0)
                    else:
                        # Legacy/imported records may retain a target attachment
                        # secondarily. Its anchor still belongs to the primary
                        # passage, never to the passage used to discover this note.
                        edition_id = note.get('translation_edition_id') or pair['translation_edition_id']
                        draft = self.w.draft(db, edition_id, primary)
                        head = self.w.head(db, edition_id, primary)
                        target = draft['text'] if draft else head['target_text'] if head else ''
                        target_sequence = draft['sequence'] if draft else 0
                        target_revision = head['revision'] if head else 0
                        if draft is None and head is None:
                            reasons.append('primary_target_attachment_unavailable')
                    if digest(target) != note.get('anchor_text_sha256'):
                        reasons.append('target_text_changed')
                    captured_sequence = note.get('draft_sequence')
                    if captured_sequence is not None and captured_sequence != target_sequence:
                        reasons.append('draft_sequence_changed')
                    if (
                        captured_sequence is None
                        and note.get('revision') is not None
                        and note['revision'] != target_revision
                    ):
                        reasons.append('target_revision_changed')
                    current_anchor = {
                        'side': 'target',
                        'segment_id': primary,
                        'translation_edition_id': note.get('translation_edition_id')
                        or pair['translation_edition_id'],
                        'text_sha256': digest(target),
                        'draft_sequence': target_sequence,
                        'revision': target_revision,
                    }
            root = chain[-1]
            values.append(
                {
                    **note,
                    'anchor_status': 'unresolved'
                    if reasons
                    else 'attached'
                    if primary is not None
                    else 'project',
                    'anchor_stale_reasons': reasons,
                    'anchor_current': current_anchor,
                    'attachment': 'project'
                    if attachment.get('segment_id') is None
                    else 'primary'
                    if attachment['segment_id'] == pair['segment_id']
                    else 'secondary',
                    'attachment_annotation_id': attachment['annotation_id'],
                    'is_current_revision': True,
                    'thread_annotation_id': root['annotation_id'],
                    'thread_ref': root['annotation_ref'],
                    'disposition': {
                        'state': note.get('state', 'open'),
                        'thread_state': root.get('state', 'open'),
                        'imported_disposition': note.get('imported_disposition'),
                        'imported_disposition_is_historical': bool(note.get('imported_disposition')),
                        'authorizes_translation_change': False,
                    },
                }
            )
        return values

    def list(self, project_id: str, edition_id: str | None = None, segment_id: int | None = None):
        with self.r.connection() as db:
            # Legacy API remains compatible; the editorial workbench uses paged endpoints.
            sql, args = (
                "SELECT data,version FROM entities WHERE project_id=? AND kind='annotation'",
                [project_id],
            )
            if edition_id:
                sql += (
                    " AND (json_extract(data,'$.translation_edition_id') IS NULL OR json_extract(data,"
                    "'$.translation_edition_id')=?)"
                )
                args.append(edition_id)
            if segment_id is not None:
                sql += (
                    " AND (json_extract(data,'$.segment_id')=? OR EXISTS(SELECT 1 FROM json_each(data,"
                    "'$.additional_segments') WHERE value=?))"
                )
                args.extend([segment_id, segment_id])
            results = []
            for row in db.execute(sql + ' ORDER BY updated_at DESC,id', args):
                annotation, version = json.loads(row['data']), row['version']
                stale = False
                if annotation['anchor_side'] == 'target':
                    draft = self.w.draft(db, annotation['translation_edition_id'], annotation['segment_id'])
                    head = self.w.head(db, annotation['translation_edition_id'], annotation['segment_id'])
                    current = draft['text'] if draft else head['target_text'] if head else ''
                    stale = digest(current) != annotation['anchor_text_sha256']
                results.append(
                    {
                        **annotation,
                        'entity_version': version,
                        'anchor_status': 'unresolved'
                        if stale
                        else 'attached'
                        if annotation['anchor_ref']
                        else 'project',
                    }
                )
            return results
