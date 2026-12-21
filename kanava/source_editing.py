"""Durable sparse source-edition drafts and atomic, explicit source lineage."""

from __future__ import annotations

from collections import OrderedDict
from itertools import pairwise
from threading import RLock

from .contracts import (
    EditionCreate,
    Manifest,
    PassageMerge,
    Project,
    ReadingPositionSave,
    ReadingWindow,
    Segment,
    SourceDraft,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    SourceEdition,
    SourceEditionRename,
    SourceLineage,
    SourcePart,
)
from .errors import fail
from .imports import pasted
from .integrity import WHITESPACE, digest, is_separator, strict_text, validate_manifest
from .storage import editor_actor, identity, now

SOURCE_WHITESPACE = ''.join(WHITESPACE)


def _nontext(content):
    """An original image, empty, metadata or graphic object: it keeps its exact place and content."""
    return content is not None and content.kind != 'text'


def _keep_object(segment, text, split_offsets):
    """Original source objects keep their boundaries; a non-text object also keeps its content, and a text
    object keeps some text, because removing it would drop its identity, wrappers and assets."""
    if segment.source_content is None:
        return
    if split_offsets:
        fail(
            'PARTITION_INVALID',
            'Original source objects keep their boundaries; correct the text within them.',
        )
    if _nontext(segment.source_content) and text != segment.source_text:
        fail('PARTITION_INVALID', 'Images and other non-text source objects cannot be edited.')
    if not _nontext(segment.source_content) and is_separator(text):
        fail('PARTITION_INVALID', 'Original source objects cannot be removed; correct their text instead.')


def _partition(version, pieces):
    """
    Segments at their exact composed ranges; an unchanged or corrected object keeps its original identity.
    """
    segments, parts, cursor = [], [], 0
    for segment_id, piece in enumerate(pieces, 1):
        if piece['start'] > cursor:
            parts.append(
                SourcePart(kind='separator', source_start=cursor, source_end=piece['start'], segment_id=None)
            )
        segments.append(
            Segment(
                text_version_id=version.text_version_id,
                segment_id=segment_id,
                source_start=piece['start'],
                source_end=piece['end'],
                source_text=piece['text'],
                source_sha256=digest(piece['text']),
                source_content=piece['source_content'],
                type=piece['type'],
                initial_formatting=piece['formatting'],
                list_item_id=piece['list_item_id'],
                boundary_uncertain=piece['boundary_uncertain'],
                boundary_reason=piece['boundary_reason'],
                group_id=piece.get('group_id'),
            )
        )
        parts.append(
            SourcePart(
                kind='segment', source_start=piece['start'], source_end=piece['end'], segment_id=segment_id
            )
        )
        cursor = piece['end']
    if cursor < len(version.source_text):
        parts.append(
            SourcePart(
                kind='separator', source_start=cursor, source_end=len(version.source_text), segment_id=None
            )
        )
    return segments, parts


class SourceEditing:
    def __init__(self, projects):
        self.projects, self.w, self.r = projects, projects.w, projects.r
        self.carry_forward = None  # Translation memory, wired by Services once policies and memory exist.
        self._inline_join_cache, self._inline_join_lock = OrderedDict(), RLock()

    def get_in(self, db, draft_id):
        return self.r.entity(db, draft_id, SourceDraft, 'source_draft')

    def _base(self, db, draft):
        version = self.w.version(db, draft.base_text_version_id)
        if draft.base_manifest_ref:
            manifest = Manifest.model_validate(self.r.document(db, draft.base_manifest_ref))
            if (
                manifest.text_version_id != version.text_version_id
                or manifest.source_sha256 != version.source_sha256
            ):
                fail(
                    'INTEGRITY_CHECK_FAILED',
                    'The source draft layout does not match its retained source.',
                    500,
                )
            return version, manifest.segments
        # An unsegmented import can still be corrected before CLI setup succeeds.
        return version, [
            Segment(
                text_version_id=version.text_version_id,
                segment_id=1,
                source_start=0,
                source_end=len(version.source_text),
                source_text=version.source_text,
                source_sha256=version.source_sha256,
                type='prose',
                initial_formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ]

    def get(self, draft_id):
        with self.r.connection() as db:
            draft, revision = self.get_in(db, draft_id)
            return {**draft.model_dump(), 'entity_version': revision}

    def list(self, project_id):
        with self.r.connection() as db:
            self.r.entity(db, project_id, Project, 'project')
            return self.r.entities(db, 'source_draft', project_id)

    @staticmethod
    def _new_draft(source, manifest_ref):
        return SourceDraft(
            source_draft_id=identity('source_draft_'),
            project_id=source.project_id,
            parent_source_edition_id=source.source_edition_id,
            working_source_edition_id=None if source.is_original else source.source_edition_id,
            base_text_version_id=source.active_text_version_id,
            base_manifest_ref=manifest_ref,
            name='Edited source' if source.is_original else source.name,
            created_at=now(),
            updated_at=now(),
        )

    def _fork_in(self, db, draft):
        child = SourceEdition(
            source_edition_id=identity('source_edition_'),
            project_id=draft.project_id,
            name=draft.name,
            parent_source_edition_id=draft.parent_source_edition_id,
            base_text_version_id=draft.base_text_version_id,
            active_text_version_id=draft.base_text_version_id,
            is_original=False,
            created_at=now(),
        )
        self.r.put_entity(db, child.source_edition_id, 'source_edition', child, 0, draft.project_id)
        draft.working_source_edition_id = child.source_edition_id
        self.w.audit(
            db,
            child.source_edition_id,
            'source.draft.branch',
            {
                'source_draft_id': draft.source_draft_id,
                'parent_source_edition_id': draft.parent_source_edition_id,
            },
        )

    def open(self, source_id, request: SourceDraftOpen):
        payload = {'source_id': source_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
            if source.archived or source.active_text_version_id != request.base_text_version_id:
                fail(
                    'REVISION_CONFLICT', 'Open the current source edition before beginning a correction.', 409
                )
            for item in self.r.entities(db, 'source_draft', source.project_id):
                if item['state'] == 'editing' and source_id in {
                    item['parent_source_edition_id'],
                    item['working_source_edition_id'],
                }:
                    self.r.finish_operation(db, request.operation_id, payload, item)
                    return item
            manifest = db.execute(
                'SELECT artifact_ref FROM manifests WHERE text_version_id=?', (source.active_text_version_id,)
            ).fetchone()
            draft = self._new_draft(source, manifest[0] if manifest else None)
            revision = self.r.put_entity(
                db, draft.source_draft_id, 'source_draft', draft, 0, draft.project_id
            )
            result = {**draft.model_dump(), 'entity_version': revision}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def save(self, draft_id, request: SourceDraftSave):
        payload = {'draft_id': draft_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            draft, revision = self.get_in(db, draft_id)
            self.require_editable(db, draft, revision, request.expected_revision)
            _, segments = self._base(db, draft)
            by_id = {s.segment_id: s for s in segments}
            passages = {} if request.replace_passages else {p.segment_id: p for p in draft.passages}
            if len({p.segment_id for p in request.passages}) != len(request.passages):
                fail('SCHEMA_INVALID', 'Save each source passage once.')
            for passage in request.passages:
                if passage.segment_id not in by_id:
                    fail('SEGMENT_MISMATCH', 'The source passage is outside this draft.')
                strict_text(passage.text)
                offsets = passage.split_offsets
                if offsets != sorted(set(offsets)) or any(
                    not 0 < offset < len(passage.text) for offset in offsets
                ):
                    fail(
                        'PARTITION_INVALID',
                        'Split positions must be distinct interior scalar offsets in source order.',
                    )
                _keep_object(by_id[passage.segment_id], passage.text, offsets)
                if passage.text == by_id[passage.segment_id].source_text and not offsets:
                    passages.pop(passage.segment_id, None)
                else:
                    passages[passage.segment_id] = passage
            if request.join_after is not None:
                if request.join_after != sorted(set(request.join_after)) or any(
                    i not in by_id or i == segments[-1].segment_id for i in request.join_after
                ):
                    fail('PARTITION_INVALID', 'Join only adjacent source passages, once per boundary.')
                if any(by_id[i].source_content or by_id[i + 1].source_content for i in request.join_after):
                    fail(
                        'PARTITION_INVALID',
                        'Original source objects keep their boundaries; they cannot be joined.',
                    )
                draft.join_after = request.join_after
            draft.passages = [passages[i] for i in sorted(passages)]
            if request.name is not None:
                if not request.name.strip():
                    fail('SCHEMA_INVALID', 'The source edition needs a name.')
                draft.name = request.name.strip()
            if request.reason is not None:
                draft.reason = request.reason
            if draft.working_source_edition_id is None and (draft.passages or draft.join_after):
                self._fork_in(db, draft)
            draft.client_id, draft.updated_at = request.client_id, now()
            revision = self.r.put_entity(db, draft_id, 'source_draft', draft, revision, draft.project_id)
            result = {**draft.model_dump(), 'entity_version': revision}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def require_editable(self, db, draft, revision, expected):
        if draft.state != 'editing' or revision != expected:
            fail('DRAFT_CONFLICT', 'This Tibetan draft changed in another window.', 409)
        source_id = draft.working_source_edition_id or draft.parent_source_edition_id
        source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
        if source.active_text_version_id != draft.base_text_version_id:
            fail('REVISION_CONFLICT', 'The source edition advanced after this draft began.', 409)

    def _compose(self, db, draft, *, preserve_boundaries=False):
        version, base = self._base(db, draft)
        patches = {p.segment_id: p for p in draft.passages}
        text, cursor, length, pieces = [], 0, 0, []
        for segment in base:
            gap = version.source_text[cursor : segment.source_start]
            patch = patches.get(segment.segment_id)
            value = patch.text if patch else segment.source_text
            splits = patch.split_offsets if patch else []
            _keep_object(segment, value, splits)
            joined = segment.segment_id - 1 in draft.join_after and bool(pieces)
            if segment.source_content is not None and (joined or segment.segment_id in draft.join_after):
                fail(
                    'PARTITION_INVALID',
                    'Original source objects keep their boundaries; they cannot be joined.',
                )
            start = length + len(gap)
            text.extend([gap, value])
            length, cursor = start + len(value), segment.source_end
            cuts = [0, *splits, len(value)]
            formatting, _ = self.r.setting(
                db,
                version.text_version_id,
                f'formatting:{segment.segment_id}',
                {'formatting': segment.initial_formatting},
            )
            for index, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False)):
                piece = {
                    'text': value[a:b],
                    'start': start + a,
                    'end': start + b,
                    'parent_segment_ids': [segment.segment_id],
                    'type': segment.type,
                    'formatting': formatting['formatting'] if index == 0 else 'body',
                    'list_item_id': segment.list_item_id,
                    # A split or edited passage stays in its group; a joined one keeps the first's.
                    'group_id': segment.group_id,
                    'source_content': segment.source_content,
                    'boundary_uncertain': preserve_boundaries and segment.boundary_uncertain,
                    'boundary_reason': segment.boundary_reason if preserve_boundaries else None,
                }
                if index == 0 and joined:
                    pieces[-1]['text'] += gap + piece['text']
                    pieces[-1]['end'] = piece['end']
                    pieces[-1]['parent_segment_ids'].append(segment.segment_id)
                    pieces[-1]['boundary_uncertain'], pieces[-1]['boundary_reason'] = False, None
                else:
                    pieces.append(piece)
        text.append(version.source_text[cursor:])
        result = ''.join(text)
        # Deleting a passage is explicit draft content; any remaining separators stay in the source partition.
        # An original non-text object (an image, or an empty or graphic object) keeps its place as it is.
        pieces = [
            p
            for p in pieces
            if _nontext(p['source_content']) or (p['text'] and not is_separator(p['text'], p['start']))
        ]
        if not pieces:
            fail('SOURCE_EMPTY', 'The Tibetan text is empty; add text before finishing.')
        candidate = version.model_copy(update={'source_text': result, 'source_sha256': digest(result)})
        segments, parts = _partition(candidate, pieces)
        validate_manifest(
            candidate,
            Manifest(
                text_version_id=candidate.text_version_id,
                source_sha256=candidate.source_sha256,
                segmentation_profile_ref=self.w.segmentation_ref,
                provenance_ref=self.w.segmentation_ref,
                segments=segments,
                source_parts=parts,
                created_at=now(),
            ),
        )
        return result, pieces, segments, parts, base

    def preview(self, draft_id, after=0, limit=60):
        with self.r.connection() as db:
            draft, revision = self.get_in(db, draft_id)
            text, pieces, segments, _, _ = self._compose(db, draft)
            selected = segments[max(0, after) : max(0, after) + max(1, min(120, limit))]
            return {
                'entity_version': revision,
                'segmentation_pending': draft.base_manifest_ref is None
                and not any(p.split_offsets for p in draft.passages),
                'source_sha256': digest(text),
                'source_scalars': len(text),
                'total': len(segments),
                'rows': [
                    {'segment': s, 'parent_segment_ids': pieces[s.segment_id - 1]['parent_segment_ids']}
                    for s in selected
                ],
                'next_after': selected[-1].segment_id
                if selected and selected[-1].segment_id < len(segments)
                else None,
            }

    @staticmethod
    def _lineage(base, child, pieces):
        edges = {s.segment_id: set() for s in base}
        reverse = {s.segment_id: set() for s in child}
        for segment, piece in zip(child, pieces, strict=True):
            for parent_id in piece['parent_segment_ids']:
                edges[parent_id].add(segment.segment_id)
                reverse[segment.segment_id].add(parent_id)
        seen, entries = set(), []
        for parent in base:
            if parent.segment_id in seen:
                continue
            parents, children, pending = set(), set(), [parent.segment_id]
            while pending:
                parent_id = pending.pop()
                if parent_id in seen:
                    continue
                seen.add(parent_id)
                parents.add(parent_id)
                for child_id in edges[parent_id] - children:
                    children.add(child_id)
                    pending.extend(reverse[child_id] - seen)
            a, b = sorted(parents), sorted(children)
            relation = (
                'removed'
                if not b
                else 'split'
                if len(a) == 1 and len(b) > 1
                else 'merged'
                if len(a) > 1 and len(b) == 1
                else 'split_merged'
                if len(a) + len(b) > 2
                else 'unchanged'
                if base[a[0] - 1].source_text == child[b[0] - 1].source_text
                else 'edited'
            )
            entries.append({'parent_segment_ids': a, 'child_segment_ids': b, 'relation': relation})
        return entries

    def merge(self, edition_id, request: PassageMerge):
        first, second = sorted(request.segment_ids)
        payload = {'edition_id': edition_id, 'merge_segments': [first, second]}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            edition = self.w.edition(db, edition_id)
            project, _ = self.r.entity(db, edition.project_id, Project, 'project')
            source, _ = self.r.entity(db, edition.source_edition_id, SourceEdition, 'source_edition')
            if project.archived or edition.archived or source.archived:
                fail('PROJECT_ARCHIVED', 'Restore the project and editions before merging passages.', 409)
            if (source.source_edition_id, source.active_text_version_id) != (
                project.selected_source_edition_id,
                edition.text_version_id,
            ):
                fail('REVISION_CONFLICT', 'Open the current source edition before merging passages.', 409)
            manifest, manifest_ref = self.w.manifest(db, edition.text_version_id)
            if second != first + 1 or second > len(manifest.segments):
                fail('PARTITION_INVALID', 'Select two adjacent passages from this edition.')
            draft = self._new_draft(source, manifest_ref)
            if source.is_original:
                self._fork_in(db, draft)
            elif any(
                item['state'] == 'editing'
                and item['working_source_edition_id'] == source.source_edition_id
                and item['base_text_version_id'] == edition.text_version_id
                for item in self.r.entities(db, 'source_draft', edition.project_id)
            ):
                fail(
                    'DRAFT_CONFLICT', 'Finish or abandon the open source draft before merging passages.', 409
                )
            draft.join_after = [first]
            draft.reason = f'Merged passages {first} and {second} in Translate.'
            revision = self.r.put_entity(
                db, draft.source_draft_id, 'source_draft', draft, 0, edition.project_id
            )
            result = self._finish_in(db, draft, revision, request.operation_id, preserve_wording=True)
            merged = next(item for item in result['editions'] if item['parent_edition_id'] == edition_id)
            result.update(translation_edition_id=merged['translation_edition_id'], segment_id=first)
            self.r.finish_operation(db, request.operation_id, payload, result, project_id=edition.project_id)
            return result

    def finish(self, draft_id, request: SourceDraftAction):
        payload = {'draft_id': draft_id, 'action': 'finish', 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            draft, revision = self.get_in(db, draft_id)
            self.require_editable(db, draft, revision, request.expected_revision)
            if (
                not draft.working_source_edition_id
                or not (draft.passages or draft.join_after)
                or not draft.reason.strip()
            ):
                fail('SCHEMA_INVALID', 'Correct the Tibetan and say why before finishing.')
            result = self._finish_in(db, draft, revision, request.operation_id)
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def _finish_in(self, db, draft, revision, operation_id, *, preserve_wording=False):
        draft_id = draft.source_draft_id
        text, pieces, _, _, base = self._compose(db, draft, preserve_boundaries=preserve_wording)
        previous = self.w.version(db, draft.base_text_version_id)
        version, imported = self.projects.create_source_in(
            db,
            pasted(text, 'source_edit'),
            draft.base_text_version_id,
            draft.reason,
            preserve_source_lines=previous.preserve_source_lines,
            golden_edition_ref=previous.golden_edition_ref if text == previous.source_text else None,
        )
        source, source_revision = self.r.entity(
            db, draft.working_source_edition_id, SourceEdition, 'source_edition'
        )
        if source.is_original:
            fail('BOUNDARY_FROZEN', 'The original source edition cannot advance.')
        source.active_text_version_id, source.name = version.text_version_id, draft.name
        self.r.put_entity(
            db, source.source_edition_id, 'source_edition', source, source_revision, draft.project_id
        )
        draft_ref = self.r.reference(
            db, db.execute('SELECT record_id FROM entities WHERE id=?', (draft_id,)).fetchone()[0]
        )
        provenance = self.r.artifact(
            db,
            {
                'schema_version': 1,
                'actor': editor_actor(),
                'source_draft_ref': draft_ref,
                'reason': draft.reason,
            },
        )
        segments, parts = _partition(version, pieces)
        if draft.base_manifest_ref is not None or any(p.split_offsets for p in draft.passages):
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
        lineage = {
            'schema_version': 1,
            'parent_text_version_id': draft.base_text_version_id,
            'child_text_version_id': version.text_version_id,
            'source_draft_ref': draft_ref,
            'entries': self._lineage(base, segments, pieces) if draft.base_manifest_ref else [],
            'actor': editor_actor(),
            'created_at': now(),
        }
        lineage_ref = self.r.artifact(db, SourceLineage.model_validate(lineage))
        self.r.save_setting(db, version.text_version_id, 'source_lineage', {'lineage_ref': lineage_ref}, 0)
        editions, carried = [], []
        for parent in self.r.entities(db, 'translation_edition', draft.project_id):
            if (
                parent['source_edition_id'] == draft.parent_source_edition_id
                and parent['text_version_id'] == draft.base_text_version_id
                and not parent['archived']
            ):
                edition = self.projects.add_edition_in(
                    db,
                    draft.project_id,
                    EditionCreate(
                        name=parent['name'],
                        language=parent['target_language'],
                        purpose=parent['purpose'],
                        source_edition_id=source.source_edition_id,
                        text_version_id=version.text_version_id,
                        parent_edition_id=parent['translation_edition_id'],
                    ),
                )
                self.projects.copy_edition_policies(
                    db, parent['translation_edition_id'], edition.translation_edition_id, draft.project_id
                )
                editions.append(edition)
                # Unchanged passages keep their English; only changed or unproven ones are translated
                # again.
                if self.carry_forward is not None and lineage['entries']:
                    carried.append(
                        self.carry_forward.apply(
                            db,
                            parent['translation_edition_id'],
                            edition.translation_edition_id,
                            lineage_ref,
                            operation_id,
                            preserve_wording=preserve_wording,
                        )
                    )
        project, pv = self.r.entity(db, draft.project_id, Project, 'project')
        project.selected_source_edition_id, project.updated_at = source.source_edition_id, now()
        self.r.put_entity(db, project.project_id, 'project', project, pv, project.project_id)
        draft.state, draft.result_text_version_id, draft.updated_at = (
            'completed',
            version.text_version_id,
            now(),
        )
        self.r.put_entity(db, draft_id, 'source_draft', draft, revision, draft.project_id)
        self.w.audit(
            db,
            source.source_edition_id,
            'source.checkpoint',
            {
                'source_draft_id': draft_id,
                'parent_text_version_id': draft.base_text_version_id,
                'text_version_id': version.text_version_id,
                'lineage_ref': lineage_ref,
                'import_id': imported.import_id,
                'reason': draft.reason,
            },
        )
        return {
            'source_edition': source.model_dump(),
            'editions': [e.model_dump() for e in editions],
            'lineage_ref': lineage_ref,
            'carry_forward': carried,
            'job_id': self.projects.enqueue_processing_in(
                db,
                draft.project_id,
                source.source_edition_id,
                [e.translation_edition_id for e in editions],
            ),
        }

    def abandon(self, draft_id, request: SourceDraftAction):
        payload = {'draft_id': draft_id, 'action': 'abandon', 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            draft, revision = self.get_in(db, draft_id)
            self.require_editable(db, draft, revision, request.expected_revision)
            if (
                draft.working_source_edition_id
                and draft.working_source_edition_id != draft.parent_source_edition_id
            ):
                source, sv = self.r.entity(
                    db, draft.working_source_edition_id, SourceEdition, 'source_edition'
                )
                source.archived = True
                self.r.put_entity(
                    db, source.source_edition_id, 'source_edition', source, sv, draft.project_id
                )
            draft.state, draft.updated_at = 'abandoned', now()
            revision = self.r.put_entity(db, draft_id, 'source_draft', draft, revision, draft.project_id)
            result = {**draft.model_dump(), 'entity_version': revision}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def index(self, draft_id):
        with self.r.connection() as db:
            draft, _ = self.get_in(db, draft_id)
            _, segments = self._base(db, draft)
            patches = {p.segment_id: p for p in draft.passages}
            return {
                'text_version_id': draft.base_text_version_id,
                'total': len(segments),
                'items': [
                    {
                        'segment_id': s.segment_id,
                        'source_length': len(patches[s.segment_id].text)
                        if s.segment_id in patches
                        else len(s.source_text),
                        'target_length': len(s.source_text),
                        'type': s.type,
                        'formatting': s.initial_formatting,
                        'heading': '',
                        # An original source object keeps its boundaries (_keep_object, save): the editor
                        # offers no split or join.
                        **({'fixed_boundaries': True} if s.source_content else {}),
                    }
                    for s in segments
                ],
            }

    def _visible_segments(self, db, draft, segment_ids):
        if not draft.base_manifest_ref:
            _, segments = self._base(db, draft)
            if any(i != 1 for i in segment_ids):
                fail('SEGMENT_MISMATCH', 'The source passage is outside this draft.')
            return {1: segments[0]}
        manifest = db.execute(
            'SELECT artifact_ref FROM manifests WHERE text_version_id=?', (draft.base_text_version_id,)
        ).fetchone()
        if not manifest or manifest[0] != draft.base_manifest_ref:
            fail(
                'INTEGRITY_CHECK_FAILED',
                'The indexed source layout differs from the pinned draft layout.',
                500,
            )
        # The append-only segment projection is verified against this immutable manifest at freeze/restore.
        # Reading a viewport or retaining its position must not deserialize the entire long source.
        return {i: self.w.segment(db, draft.base_text_version_id, i) for i in segment_ids}

    def window(self, draft_id, request: ReadingWindow):
        with self.r.connection() as db:
            draft, _ = self.get_in(db, draft_id)
            by_id = self._visible_segments(db, draft, request.segment_ids)
            patches = {p.segment_id: p for p in draft.passages}
            units, rows = [], []
            for segment_id in request.segment_ids:
                if segment_id not in by_id:
                    fail('SEGMENT_MISMATCH', 'The source passage is outside this draft.')
                s = by_id[segment_id]
                formatting, revision = self.r.setting(
                    db, s.text_version_id, f'formatting:{segment_id}', {'formatting': s.initial_formatting}
                )
                rows.append(
                    {
                        'segment': s,
                        'head': None,
                        'draft': None,
                        'marks': [],
                        'formatting': formatting['formatting'],
                        'formatting_revision': revision,
                    }
                )
                units.append(
                    {
                        'segment_id': segment_id,
                        'source_text': patches[segment_id].text if segment_id in patches else s.source_text,
                        'target_text': s.source_text,
                        'target_marks': [],
                        'phonetic_text': None,
                        'type': s.type,
                        'formatting': formatting['formatting'],
                        'ready': False,
                        'draft_ref': None,
                        'diagnostics': [],
                    }
                )
            return {
                'text_version_id': draft.base_text_version_id,
                'units': units,
                'rows': rows,
                'annotations': [],
            }

    def position(self, draft_id, request: ReadingPositionSave | None = None):
        with self.r.transaction() as db:
            draft, _ = self.get_in(db, draft_id)
            if request:
                if request.position.text_version_id != draft.base_text_version_id:
                    fail('TARGET_MISMATCH', 'The position belongs to another source draft.')
                self._visible_segments(db, draft, [request.position.segment_id])
                value = request.position.model_dump()
                version = self.r.save_setting(
                    db, draft_id, self.r.personal_key('source_position'), value, request.expected_version
                )
            else:
                value, version = self.r.setting(db, draft_id, self.r.personal_key('source_position'), None)
            return {'position': value, 'version': version}

    def rename(self, source_id, request: SourceEditionRename):
        # A rename sent again with its operation, after its answer was lost, is applied once (#120).
        payload = {'source_id': source_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload) if request.operation_id else None
            if prior is not None:
                return prior
            source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
            if not request.name.strip():
                fail('SCHEMA_INVALID', 'The source edition needs a name.')
            source.name = request.name.strip()
            version = self.r.put_entity(
                db, source_id, 'source_edition', source, request.expected_revision, source.project_id
            )
            result = {**source.model_dump(), 'entity_version': version}
            if request.operation_id:
                self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def inline_joins(self, db, version_id):
        """Find the scalar ranges of former passage breaks in the current text."""
        chain, joins = [], {}
        while setting := self.r.setting(db, version_id, 'source_lineage')[0]:
            ref = setting['lineage_ref']
            with self._inline_join_lock:
                cached = self._inline_join_cache.get(ref)
                if cached is not None:
                    self._inline_join_cache.move_to_end(ref)
                    joins = cached
                    break
            lineage = self.r.document(db, ref)
            chain.append((ref, lineage))
            version_id = lineage['parent_text_version_id']
        for ref, lineage in reversed(chain):
            joins = self._inline_joins_for_version(db, lineage, joins)
            with self._inline_join_lock:
                self._inline_join_cache[ref] = joins
                if len(self._inline_join_cache) > 8:
                    self._inline_join_cache.popitem(last=False)
        return joins

    def _inline_joins_for_version(self, db, lineage, earlier):
        result = {}
        for entry in lineage['entries']:
            parents = entry['parent_segment_ids']
            if entry['relation'] == 'unchanged' and parents[0] in earlier:
                result[entry['child_segment_ids'][0]] = earlier[parents[0]]
            if entry['relation'] != 'merged':
                continue
            child_id = entry['child_segment_ids'][0]
            child = self.w.segment(db, lineage['child_text_version_id'], child_id)
            parts = [self.w.segment(db, lineage['parent_text_version_id'], sid) for sid in parents]
            origin, text = parts[0].source_start, child.source_text
            # Only exact parent slices provide reliable placement for earlier joins.
            if len(text) != parts[-1].source_end - origin or any(
                text[part.source_start - origin : part.source_end - origin] != part.source_text
                for part in parts
            ):
                continue
            spans = [
                (start + part.source_start - origin, end + part.source_start - origin)
                for part in parts
                for start, end in earlier.get(part.segment_id, ())
            ]
            for left, right in pairwise(parts):
                start = left.source_start - origin + len(left.source_text.rstrip(SOURCE_WHITESPACE))
                end = right.source_end - origin - len(right.source_text.lstrip(SOURCE_WHITESPACE))
                if any(character in '\r\n\v\f\x85\u2028\u2029' for character in text[start:end]):
                    spans.append((start, end))
            if spans:
                result[child_id] = sorted(spans)
        return result

    def lineage(self, version_id, after=None, limit=60):
        with self.r.connection() as db:
            self.w.version(db, version_id)
            data, _ = self.r.setting(db, version_id, 'source_lineage', None)
            if not data:
                return None
            lineage = self.r.document(db, data['lineage_ref'])
            if after is None:
                return lineage
            entries = lineage['entries']
            start, stop = max(0, after), max(0, after) + max(1, min(120, limit))
            return {
                **lineage,
                'entries': entries[start:stop],
                'total': len(entries),
                'next_after': stop if stop < len(entries) else None,
            }
