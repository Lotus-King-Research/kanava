"""Publication inputs are captured transactionally; renderers read only those immutable inputs."""

from __future__ import annotations

import json
from functools import cache, lru_cache
from pathlib import Path
from types import SimpleNamespace

from .backups import FONTS
from .contracts import (
    Diagnostic,
    Mark,
    PairRevision,
    Project,
    PublicationAnnotation,
    PublicationDocument,
    PublicationFont,
    PublicationOutput,
    PublicationRender,
    PublicationRequest,
    PublicationSnapshot,
    PublicationUnit,
    Reference,
    SourceEdition,
    ValidationRecord,
)
from .errors import KanavaError, fail
from .integrity import digest, json_bytes, validate_manifest, validate_tokens
from .phonetics import input_fingerprint
from .publication_content import note_order_fields, note_segment, order_note_ids
from .storage import identity, now
from .word_matching import validate_accepted_alignment


def passages(first, last):
    """The passages a preview page holds, as its draft line names them."""
    return f'in passage {first}' if first == last else f'in passages {first}–{last}'


class _UnsavedPreview(Exception):
    def __init__(self, document, style, fonts, total, start, assets, note_numbers, before=None):
        self.document, self.style, self.fonts = document, style, fonts
        self.total, self.start = total, start
        self.assets = assets
        self.note_numbers = note_numbers
        # The passage before the page, so its first passage is spaced as in the whole text.
        self.before = before


class Publications:
    def __init__(self, services):
        self.s = services
        self.w, self.r = services.workspace, services.workspace.repo

    def entity_ref(self, db, entity_id):
        row = db.execute('SELECT record_id FROM entities WHERE id=?', (entity_id,)).fetchone()
        if row is None:
            fail('ARTIFACT_DEPENDENCY_MISSING', 'A publication entity is unavailable.')
        return self.r.reference(db, row[0])

    def fonts(self, db):
        try:
            return self._fonts(db)
        except (OSError, ValueError, KeyError):
            fail(
                'FONT_UNAVAILABLE',
                (
                    'A bundled font or its manifest is unavailable. Restore the library resources before '
                    'publication.'
                ),
            )

    def _fonts(self, db):
        root = self.r.directory / 'fonts'
        if not root.is_dir():
            root = FONTS
        raw = (root / 'manifest.json').read_bytes()
        manifest = json.loads(raw)
        fonts = []
        for resource in manifest['resources']:
            name = resource['file']
            if Path(name).name != name or name in {'', '.', '..'}:
                fail('FONT_UNAVAILABLE', 'The bundled font manifest contains an invalid filename.')
            content = (root / name).read_bytes()
            if digest(content) != resource['sha256']:
                fail('FONT_UNAVAILABLE', f'The bundled font resource {name} failed its integrity check.')
            media = 'font/ttf' if name.endswith('.ttf') else 'text/plain; charset=utf-8'
            fonts.append(
                PublicationFont(
                    filename=name, content_ref=self.r.artifact(db, content, media), media_type=media
                )
            )
        return self.r.artifact(db, raw, 'application/json'), fonts

    def policy_checker(self, db, load_policy):
        @cache
        def current():
            policy = load_policy()
            return policy, digest(json_bytes(policy))

        @lru_cache(maxsize=4)
        def retained(ref):
            return self.r.document(db, ref)

        def changed(ref, source):
            previous = retained(ref)
            policy, current_ref = current()
            return ref != current_ref and self.s.policies.fingerprint(
                previous, source
            ) != self.s.policies.fingerprint(policy, source)

        return changed

    def target(self, db, edition, segment, policy_changed, *, revisions=None):
        if revisions is None:
            eid, sid = edition.translation_edition_id, segment.segment_id
            revisions = self.w.head(db, eid, sid), self.w.draft(db, eid, sid)
        head, draft = revisions
        pair_ref, draft_ref, policy_ref, ready_ref = None, None, None, None
        text, marks, ready, diagnostics = None, [], False, []
        if head:
            pair_ref = self.r.reference(db, head['pair_revision_id'])
            text, policy_ref = head['target_text'], head['policy_snapshot_ref']
            # Revalidate persisted structural authority, not merely the mutable Ready projection.
            source = self.w.load_snapshot(
                db, head['source_token_snapshot_id'], edition.text_version_id, segment.segment_id, 'source'
            )
            target = self.w.load_snapshot(
                db, head['target_token_snapshot_id'], edition.text_version_id, segment.segment_id, 'target'
            )
            validate_tokens(
                segment.source_text, source.tokens, self.w.character(db, source.character_profile_ref)
            )
            validate_tokens(text, target.tokens, self.w.character(db, target.character_profile_ref))
            validate_accepted_alignment(
                db, PairRevision.model_validate(head), source.tokens, target.tokens, self.w.phonetic_profiles
            )
            validation = self.r.load(db, head['validation_record_id'], ValidationRecord, 'validation')
            if validation.result != 'pass':
                fail('PUBLICATION_INVALID', 'A selected accepted translation lacks structural validation.')
            if db.execute(
                'SELECT 1 FROM records WHERE id=?', (head['pair_revision_id'] + '_marks',)
            ).fetchone():
                marks = self.r.load(db, head['pair_revision_id'] + '_marks', kind='target_marks')['marks']
            state = db.execute(
                'SELECT * FROM ready WHERE edition_id=? AND segment_id=?',
                (edition.translation_edition_id, segment.segment_id),
            ).fetchone()
            if state:
                event = db.execute(
                    'SELECT artifact_ref,kind,entity_id FROM events WHERE event_id=?', (state['event_id'],)
                ).fetchone()
                if event is None:
                    fail('ARTIFACT_DEPENDENCY_MISSING', 'The human Ready event is missing.')
                ready_ref = event['artifact_ref']
                value = self.r.document(db, ready_ref)
                ready = bool(
                    state['ready']
                    and state['revision'] == head['revision']
                    and event['kind'] == 'ready.changed'
                    and event['entity_id'] == edition.translation_edition_id
                    and value.get('actor') == 'local-user'
                    and value.get('ready') is True
                    and value.get('pair_revision_ref') == pair_ref
                    and value.get('segment_id') == segment.segment_id
                    and value.get('policy_snapshot_ref') == state['policy_ref']
                )
                if policy_changed(state['policy_ref'], segment.source_text):
                    ready = False
                    diagnostics.append(
                        Diagnostic(
                            code='POLICY_OUTDATED',
                            path=f'segments.{segment.segment_id}',
                            message='Marked Ready under earlier instructions.',
                        )
                    )
        if draft:
            dirty = not head or any(
                [
                    draft['text'] != head['target_text'],
                    draft['alignment'] != head['alignment'],
                    draft['source_token_snapshot_id'] != head['source_token_snapshot_id'],
                    not draft['alignment_valid'],
                    draft['marks'] != marks,
                ]
            )
            if dirty:
                row = db.execute(
                    'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?',
                    (edition.translation_edition_id, segment.segment_id),
                ).fetchone()
                draft_ref = self.r.reference(db, row[0])
                text, marks, policy_ref, ready = (
                    draft['text'],
                    draft['marks'],
                    draft['policy_snapshot_ref'],
                    False,
                )
                diagnostics.append(
                    Diagnostic(
                        code='UNACCEPTED_DRAFT',
                        path=f'segments.{segment.segment_id}',
                        message='Has a translation draft that is not accepted.',
                    )
                )
        if text is None or not text.strip():
            diagnostics.append(
                Diagnostic(
                    code='TRANSLATION_MISSING',
                    path=f'segments.{segment.segment_id}',
                    message='Not translated.',
                )
            )
        if not ready:
            diagnostics.append(
                Diagnostic(
                    code='NOT_READY',
                    path=f'segments.{segment.segment_id}',
                    message='Not Ready under the current instructions.',
                )
            )
        self.s.editor.validate_marks(text or '', [Mark.model_validate(mark) for mark in marks])
        return dict(
            target_text=text,
            target_marks=marks,
            pair_revision_ref=pair_ref,
            draft_ref=draft_ref,
            policy_snapshot_ref=policy_ref,
            ready_event_ref=ready_ref,
            ready=ready,
            diagnostics=diagnostics,
        )

    def phonetic_reader(self, db, source_edition):
        """One source and read transaction share the same exceptions across all their passages."""

        @cache
        def exceptions_ref():
            exceptions = self.s.phonetics.exceptions(
                db, source_edition.project_id, source_edition.source_edition_id
            )
            return digest(json_bytes(exceptions))

        return lambda segment: self._phonetic(db, segment, exceptions_ref)

    def _phonetic(self, db, segment, exceptions_ref):
        phonetic = self.s.phonetics.current(db, segment.text_version_id, segment.segment_id)
        if phonetic is None:
            return (
                None,
                None,
                [
                    Diagnostic(
                        code='PHONETICS_MISSING',
                        path=f'segments.{segment.segment_id}',
                        message='Has no phonetics.',
                    )
                ],
            )
        if phonetic.source_sha256 != segment.source_sha256:
            fail('PUBLICATION_INVALID', 'The phonetic revision belongs to different source text.')
        # Complete source and output spans must cover every scalar, including explicit unresolved units.
        source_end, output_end = 0, 0
        for unit in phonetic.units:
            if (
                unit.source_start != source_end
                or unit.output_start != output_end
                or unit.source_end <= unit.source_start
                or unit.source_end > len(segment.source_text)
                or unit.output_end < unit.output_start
                or unit.output_end > len(phonetic.output_text)
                or phonetic.output_text[unit.output_start : unit.output_end] != unit.output_text
            ):
                fail('PUBLICATION_INVALID', 'The phonetic coverage is incomplete or inconsistent.')
            source_end, output_end = unit.source_end, unit.output_end
        if source_end != len(segment.source_text) or output_end != len(phonetic.output_text):
            fail('PUBLICATION_INVALID', 'The phonetic revision does not cover this complete unit.')
        diagnostics = []
        snapshot = self.w.latest_source_snapshot(db, segment.text_version_id, segment.segment_id)
        current_fingerprint = (
            input_fingerprint(
                self.r.reference(db, snapshot.token_snapshot_id),
                phonetic.profile_ref,
                exceptions_ref(),
            )
            if snapshot
            else None
        )
        if (
            phonetic.profile_ref not in self.w.phonetic_profiles
            or phonetic.input_fingerprint != current_fingerprint
        ):
            diagnostics.append(
                Diagnostic(
                    code='PHONETICS_OUTDATED',
                    path=f'segments.{segment.segment_id}',
                    message='Has phonetics made with earlier word grouping, conventions or exceptions.',
                )
            )
        if phonetic.unresolved_token_ids or any(u.unresolved for u in phonetic.units):
            diagnostics.append(
                Diagnostic(
                    code='PHONETICS_UNRESOLVED',
                    path=f'segments.{segment.segment_id}',
                    message='Has unresolved phonetics.',
                )
            )
        return self.r.reference(db, phonetic.phonetic_revision_id), phonetic.output_text, diagnostics

    def annotations(self, db, project_id, request, version_id, units):
        annotations, _ = self._annotations(db, project_id, request, version_id, units)
        return annotations

    def _annotations(self, db, project_id, request, version_id, units, *, source_segments=None):
        if not request.annotation_types:
            return [], {}
        by_segment = {unit.segment_id: unit for unit in units}
        source_ids = None if source_segments is None else {segment.segment_id for segment in source_segments}
        ordering, visible = {}, {}
        sql = (
            "SELECT data FROM entities WHERE kind='annotation' AND project_id=?\n"
            "            AND json_extract(data,'$.type') IN (SELECT value FROM json_each(?))\n"
            "            AND (json_extract(data,'$.text_version_id') IS NULL OR json_extract(data,"
            "'$.text_version_id')=?)\n"
            "            AND (json_extract(data,'$.translation_edition_id') IS NULL OR json_extract(data,"
            "'$.translation_edition_id')=?)"
        )
        args = (project_id, json.dumps(request.annotation_types), version_id, request.translation_edition_id)
        if source_ids is None:
            sql += (
                " AND (json_extract(data,'$.segment_id') IS NULL\n"
                "                OR json_extract(data,'$.segment_id') IN (SELECT value FROM json_each(?))\n"
                "                OR EXISTS(SELECT 1 FROM json_each(data,'$.additional_segments') WHERE value "
                "IN (SELECT value FROM json_each(?))))"
            )
            selected = json.dumps(list(by_segment))
            args += (selected, selected)
        else:
            sql += ' ORDER BY rowid'
        for row in db.execute(sql, args):
            annotation = json.loads(row['data'])
            annotation_id = annotation['annotation_id']
            if source_ids is not None:
                # Number the whole edition while resolving only the notes displayed on this page.
                segment_id = note_segment(annotation, source_ids)
                if annotation['segment_id'] is not None and segment_id is None:
                    continue
                ordering[annotation_id] = note_order_fields(annotation, segment_id)
            unit = by_segment.get(note_segment(annotation, by_segment))
            if annotation['segment_id'] is not None and unit is None:
                continue
            status = 'project' if unit is None else 'attached'
            if unit:
                anchor_text = unit.source_text if annotation['anchor_side'] == 'source' else unit.target_text
                if anchor_text is None or (
                    unit.segment_id == annotation['segment_id']
                    and digest(anchor_text) != annotation['anchor_text_sha256']
                ):
                    status = 'unresolved'
            bibliography = []
            ids, refs = annotation.get('reference_ids', []), annotation.get('reference_refs', [])
            if len(ids) != len(refs):
                fail(
                    'ARTIFACT_DEPENDENCY_MISSING',
                    'An included note lacks its pinned bibliography dependencies.',
                )
            for reference_id, reference_ref in zip(ids, refs, strict=True):
                retained = self.r.document(db, reference_ref)
                if retained.get('project_id') != project_id or retained.get('reference_id') != reference_id:
                    fail('TARGET_MISMATCH', 'The included bibliography does not match its retained identity.')
                bibliography.append(Reference.model_validate(retained['reference']))
            visible[annotation_id] = PublicationAnnotation(
                bibliography=bibliography,
                annotation_id=annotation_id,
                annotation_ref=self.entity_ref(db, annotation_id),
                segment_id=unit.segment_id if unit else None,
                anchor_status=status,
                data={k: v for k, v in annotation.items() if k != 'entity_version'},
            )
        if source_ids is None:
            return sorted(visible.values(), key=lambda note: (note.segment_id or 0, note.annotation_id)), {}
        numbers = {note_id: number for number, note_id in enumerate(order_note_ids(ordering), 1)}
        return [visible[note_id] for note_id in numbers if note_id in visible], numbers

    def assets(self, db, document):
        from .source_content import image_media

        refs = {a.sha256 for u in document.units if u.source_content for a in u.source_content.assets}
        refs.update(a['bytes_ref'] for n in document.annotations for a in n.data.get('assets', []))
        assets = {}
        for ref in refs:
            raw = self.r.content(db, ref)
            if digest(raw) != ref:
                fail('INTEGRITY_CHECK_FAILED', 'A publication image differs from its retained hash.', 500)
            if image_media(raw):
                assets[ref] = raw
        return assets

    def _contents(self, db, project_id: str, request: PublicationRequest, page=None):
        (
            """The passages and notes a publication with this setup holds, and the problems that keep it """
            "from being final.\n"
            "It only reads `db`. `page` (start, limit) holds one preview page of passages; notes are "
            "numbered over the whole\n"
            "text either way."
        )
        project, _ = self.r.entity(db, project_id, Project, 'project')
        source, _ = self.r.entity(db, request.source_edition_id, SourceEdition, 'source_edition')
        if source.project_id != project_id:
            fail('TARGET_MISMATCH', 'Choose a source edition from this project.')
        edition = (
            self.w.edition(db, request.translation_edition_id) if request.translation_edition_id else None
        )
        if edition and (
            edition.project_id != project_id or edition.source_edition_id != source.source_edition_id
        ):
            fail('TARGET_MISMATCH', 'The selected translation uses a different source edition.')
        needs_target, needs_phonetics = request.layout != 'source', 'phonetics' in request.layout
        if needs_target and edition is None:
            fail('TARGET_MISMATCH', 'Choose a translation edition for this layout.')
        if not needs_target and edition:
            fail('SCHEMA_INVALID', 'Tibetan-only publication does not select a translation edition.')
        # A translation can retain an older version of its source edition. Pin its actual version.
        version_id = edition.text_version_id if edition else source.active_text_version_id
        version = self.w.version(db, version_id)
        manifest, manifest_ref = self.w.manifest(db, version_id)
        validate_manifest(version, manifest)
        policy = self.s.policies.effective(db, edition) if edition else None
        policy_changed = self.policy_checker(db, lambda: policy)
        units = []
        selected_segments = (
            manifest.segments if page is None else manifest.segments[page[0] : page[0] + page[1]]
        )
        if page is not None and not selected_segments:
            fail("SCHEMA_INVALID", "The preview page is outside this source.")
        before = None
        if page is not None and page[0] > 0:
            # A page's first passage meets the one before it as in the whole text (publication_content.joins).
            previous = manifest.segments[page[0] - 1]
            formatting, _ = self.r.setting(db, version_id, f'formatting:{previous.segment_id}', None)
            before = SimpleNamespace(
                segment_id=previous.segment_id,
                type=previous.type,
                formatting=formatting['formatting'] if formatting else previous.initial_formatting,
                list_item_id=previous.list_item_id,
                source_content=previous.source_content,
            )
        phonetic = self.phonetic_reader(db, source)
        for segment in selected_segments:
            target = (
                self.target(db, edition, segment, policy_changed)
                if edition
                else dict(
                    target_text=None,
                    target_marks=[],
                    pair_revision_ref=None,
                    draft_ref=None,
                    policy_snapshot_ref=None,
                    ready_event_ref=None,
                    ready=False,
                    diagnostics=[],
                )
            )
            phonetic_ref, phonetic_text, phonetic_diagnostics = (
                phonetic(segment) if needs_phonetics else (None, None, [])
            )
            formatting, _ = self.r.setting(db, version_id, f'formatting:{segment.segment_id}', None)
            formatting_row = db.execute(
                'SELECT record_id FROM settings WHERE scope=? AND key=?',
                (version_id, f'formatting:{segment.segment_id}'),
            ).fetchone()
            units.append(
                PublicationUnit(
                    segment_id=segment.segment_id,
                    source_start=segment.source_start,
                    source_end=segment.source_end,
                    source_text=segment.source_text,
                    source_content=segment.source_content,
                    type=segment.type,
                    formatting=formatting['formatting'] if formatting else segment.initial_formatting,
                    formatting_ref=self.r.reference(db, formatting_row[0]) if formatting_row else None,
                    list_item_id=segment.list_item_id,
                    phonetic_revision_ref=phonetic_ref,
                    phonetic_text=phonetic_text,
                    **{**target, 'diagnostics': target['diagnostics'] + phonetic_diagnostics},
                )
            )
        annotations, note_numbers = self._annotations(
            db, project_id, request, version_id, units, source_segments=manifest.segments
        )
        diagnostics = [d for unit in units for d in unit.diagnostics]
        diagnostics += [
            Diagnostic(
                code='ANNOTATION_ANCHOR_UNRESOLVED',
                path=f'annotations.{a.annotation_id}',
                message='An included note no longer matches the text it was attached to.',
            )
            for a in annotations
            if a.anchor_status == 'unresolved'
        ]
        return SimpleNamespace(
            project=project,
            source=source,
            edition=edition,
            version_id=version_id,
            manifest_ref=manifest_ref,
            total=len(manifest.segments),
            policy=policy,
            units=units,
            annotations=annotations,
            note_numbers=note_numbers,
            diagnostics=diagnostics,
            before=before,
        )

    def capture(self, project_id: str, request: PublicationRequest, operation_id: str, *, _preview=None):
        payload = {'project_id': project_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return PublicationDocument.model_validate(previous)
            held = self._contents(db, project_id, request, _preview)
            project, source, edition, version_id = held.project, held.source, held.edition, held.version_id
            units, annotations, diagnostics = held.units, held.annotations, held.diagnostics
            policy_ref = self.r.artifact(db, held.policy) if held.policy else None
            # Unsaved previews show the requested layout and return checks separately;
            # only a persisted final publication confers publication eligibility.
            if _preview is None and request.mode == 'final' and diagnostics:
                raise KanavaError(
                    'PUBLICATION_NOT_READY',
                    'Final publication blocked. Resolve the listed problems for this layout.',
                    409,
                    diagnostics,
                )
            appearance = self.s.appearance.resolve(db, project_id, 'publication')
            font_manifest_ref, fonts = self.fonts(db)
            document = PublicationDocument(
                document_id=identity('document_'),
                project_id=project_id,
                project_ref=self.entity_ref(db, project_id),
                title=project.title,
                author=project.author,
                source_edition_id=source.source_edition_id,
                source_edition_ref=self.entity_ref(db, source.source_edition_id),
                source_name=source.name,
                text_version_id=version_id,
                text_version_ref=self.r.reference(db, version_id),
                manifest_ref=held.manifest_ref,
                translation_edition_id=edition.translation_edition_id if edition else None,
                translation_edition_ref=self.entity_ref(db, edition.translation_edition_id)
                if edition
                else None,
                edition_name=edition.name if edition else None,
                target_language=edition.target_language if edition else None,
                layout=request.layout,
                mode=request.mode,
                policy_snapshot_ref=policy_ref,
                style_profile_ref=self.r.artifact(db, appearance),
                font_manifest_ref=font_manifest_ref,
                fonts=fonts,
                units=units,
                annotations=annotations,
                diagnostics=diagnostics,
                created_at=now(),
                include_metadata=request.include_metadata,
                print_friendly_pdf=request.print_friendly_pdf,
            )
            if _preview is not None:
                raise _UnsavedPreview(
                    document,
                    appearance,
                    {font.filename: self.r.content(db, font.content_ref) for font in fonts},
                    held.total,
                    _preview[0],
                    self.assets(db, document),
                    held.note_numbers,
                    held.before,
                )
            self.r.record(db, document.document_id, 'publication_document', document)
            self.r.finish_operation(db, operation_id, payload, document.model_dump())
            return document

    def preview(self, project_id, request, start=0, limit=30, *, workbench_fonts=False):
        if start < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid bounded preview page.')
        from .publication_render import render_html

        try:
            # The capture transaction is deliberately rolled back before rendering.
            # Even font/style artifacts and operation records are not committed.
            self.capture(project_id, request, identity('preview_'), _preview=(start, limit))
        except _UnsavedPreview as result:
            if workbench_fonts and (self.r.directory / 'fonts').is_dir():
                # The development server can serve bundled fonts while a restored library retains older ones.
                bundled = json.loads((FONTS / 'manifest.json').read_bytes())['resources']
                captured = {font.filename: font.content_ref for font in result.document.fonts}
                workbench_fonts = all(captured.get(font['file']) == font['sha256'] for font in bundled)
            shown = len(result.document.units)
            # The draft line counts this page's problems and says so; Publish counts the whole text beside it
            # (E2).
            # The preview is drawn live: Publish moves its typography with each control, from the values
            # resolved here.
            return {
                'html': render_html(
                    result.document,
                    result.style,
                    result.fonts,
                    result.assets,
                    workbench_fonts=workbench_fonts,
                    numbers=result.note_numbers,
                    scope=passages(result.start + 1, result.start + shown),
                    live=True,
                    before=result.before,
                ).decode('utf-8'),
                'values': result.style['values'],
                'total_units': result.total,
                'start': result.start,
                'shown_units': shown,
                'next_start': result.start + shown if result.start + shown < result.total else None,
                'diagnostics': [d.model_dump() for d in result.document.diagnostics],
                'mode': f'unsaved_{request.mode}_preview',
                'requested_mode': request.mode,
                'text_version_id': result.document.text_version_id,
                'preview_content_sha256': digest(json_bytes([u.model_dump() for u in result.document.units])),
            }
        raise RuntimeError('The preview transaction did not roll back.')

    def problems(self, project_id: str, request: PublicationRequest):
        (
            """Every problem that keeps the whole text from a final publication with this setup (weak """
            "spots E2): the checks\n"
            "Create publication runs, read in one consistent snapshot that takes no write lock, so the "
            "automated work and\n"
            "other windows go on meanwhile. Nothing is saved."
        )
        with self.r.connection() as db:
            db.execute('BEGIN')
            try:
                held = self._contents(db, project_id, request)
            finally:
                db.rollback()
        return {'total_units': held.total, 'diagnostics': [d.model_dump() for d in held.diagnostics]}

    def render(self, project_id, request: PublicationRender, operation_id, *, guard=None, completed=None):
        from . import publication_render as renderer

        formats = request.formats
        if len(set(formats)) != len(formats):
            fail('SCHEMA_INVALID', 'Choose each publication format once.')
        payload = {'project_id': project_id, 'request': request.model_dump()}
        with self.r.connection() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return PublicationSnapshot.model_validate(previous)
            document = self.r.load(db, request.document_id, PublicationDocument, 'publication_document')
            if document.project_id != project_id:
                fail('TARGET_MISMATCH', 'The publication document belongs to another project.')
            document_ref = self.r.reference(db, document.document_id)
            style = self.r.document(db, document.style_profile_ref)
            fonts = {font.filename: self.r.content(db, font.content_ref) for font in document.fonts}
            assets = self.assets(db, document)
        # Older captures retained notes in opaque-ID order.
        notes = {note.annotation_id: note for note in document.annotations}
        ordering = {note_id: note_order_fields(note.data, note.segment_id) for note_id, note in notes.items()}
        document = document.model_copy(
            update={'annotations': [notes[note_id] for note_id in order_note_ids(ordering)]}
        )
        # No write transaction is held during rendering. Only a complete set is published below.
        rendered = {}
        import fontTools

        runtime = {'fonttools_version': fontTools.__version__}
        from . import publication_content

        extra_sources = {'shared_content': publication_content.SOURCE_AT_IMPORT}
        for format_ in formats:
            if guard:
                with self.r.connection() as db:
                    guard(db)
            if format_ == 'docx':
                from . import publication_docx

                try:
                    content = publication_docx.render(
                        document, style, renderer.docx_fonts(style, fonts), assets
                    )
                except publication_docx.UnrepresentableText as exc:
                    fail('PUBLICATION_TEXT_UNREPRESENTABLE', str(exc))
                rendered[format_] = (publication_docx.MEDIA_TYPE, content)
                runtime['python_docx_version'] = publication_docx.docx.__version__
                extra_sources['docx_adapter'] = publication_docx.SOURCE_AT_IMPORT
                extra_sources['docx_template'] = publication_docx.TEMPLATE_AT_IMPORT
            elif format_ == 'pdf':
                from . import publication_pdf

                pdf, pdf_runtime = publication_pdf.render(
                    renderer.render_html(document, style, fonts, assets, for_pdf=True)
                )
                runtime.update(pdf_runtime)
                rendered[format_] = ('application/pdf', pdf)
                extra_sources.update(
                    {
                        'pdf_adapter': publication_pdf.SOURCE_AT_IMPORT,
                        'pdf_script': publication_pdf.SCRIPT_AT_IMPORT,
                    }
                )
            elif format_ == 'html':
                rendered[format_] = (
                    'text/html; charset=utf-8',
                    renderer.render_html(document, style, fonts, assets),
                )
            else:
                rendered[format_] = (
                    'text/markdown; charset=utf-8' if format_ == 'markdown' else 'text/plain; charset=utf-8',
                    renderer.render_text(document, markdown=format_ == 'markdown'),
                )
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return PublicationSnapshot.model_validate(previous)
            if guard:
                guard(db)
            profile_ref = self.r.artifact(
                db,
                {
                    'schema_version': 1,
                    'version': renderer.VERSION,
                    'renderer_source_ref': self.r.artifact(db, renderer.SOURCE_AT_IMPORT, 'text/x-python'),
                    'runtime': runtime,
                    'implementation_refs': {
                        name: self.r.artifact(db, content) for name, content in extra_sources.items()
                    },
                    'formats': formats,
                    'character_policy': (
                        'Preserve Unicode text without normalization. DOCX maps CR/LF/CRLF to native line '
                        'breaks and retains exact selected text in a custom XML part.'
                    ),
                },
            )
            outputs = [
                PublicationOutput(
                    format=format_,
                    media_type=media,
                    content_ref=self.r.artifact(db, content, media),
                    byte_count=len(content),
                )
                for format_, (media, content) in rendered.items()
            ]
            snapshot = PublicationSnapshot(
                publication_id=identity('publication_'),
                project_id=project_id,
                document_ref=document_ref,
                renderer_ref=profile_ref,
                outputs=outputs,
                created_at=now(),
            )
            self.r.record(db, snapshot.publication_id, 'publication', snapshot)
            self.w.audit(
                db,
                project_id,
                'publication.created',
                {'publication_ref': self.r.reference(db, snapshot.publication_id)},
            )
            self.r.finish_operation(db, operation_id, payload, snapshot.model_dump())
            if completed:
                completed(db, snapshot)
            return snapshot

    def list(self, project_id):
        with self.r.connection() as db:
            self.r.entity(db, project_id, Project, 'project')
            rows = db.execute(
                """SELECT r.id FROM records r JOIN artifacts a ON a.hash=r.artifact_ref
                WHERE r.kind='publication' AND json_extract(a.content,'$.project_id')=?
                AND NOT EXISTS (SELECT 1 FROM settings s WHERE s.scope=r.id AND s.key='publication_removed')
                ORDER BY r.created_at DESC,r.id""",
                (project_id,),
            )
            return [self.r.load(db, row[0], PublicationSnapshot, 'publication') for row in rows]

    def history(self, project_id):
        snapshots = self.list(project_id)
        with self.r.connection() as db:
            result = []
            for snapshot in snapshots:
                document = PublicationDocument.model_validate(self.r.document(db, snapshot.document_ref))
                result.append(
                    {
                        'snapshot': snapshot,
                        'document': {
                            key: getattr(document, key)
                            for key in [
                                'document_id',
                                'title',
                                'source_name',
                                'translation_edition_id',
                                'edition_name',
                                'target_language',
                                'layout',
                                'mode',
                                'created_at',
                                'style_profile_ref',
                            ]
                        },
                        'unit_count': len(document.units),
                        'ready_count': sum(u.ready for u in document.units),
                        'annotation_count': len(document.annotations),
                        'diagnostics': document.diagnostics,
                        'reader_publication': self.r.setting(
                            db, snapshot.publication_id, 'reader_publication'
                        )[0],
                    }
                )
            return result

    def removed(self, db, publication_id):
        return bool(self.r.setting(db, publication_id, 'publication_removed')[1])

    def saved(self, db, publication_id):
        snapshot = self.r.load(db, publication_id, PublicationSnapshot, 'publication')
        if self.removed(db, publication_id):
            fail('NOT_FOUND', 'This saved publication was deleted.', 404)
        return snapshot

    def delete(self, publication_id, operation_id):
        payload = {'publication_id': publication_id, 'action': 'delete'}
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            snapshot = self.r.load(db, publication_id, PublicationSnapshot, 'publication')
            if not self.removed(db, publication_id):
                self.r.save_setting(db, publication_id, 'publication_removed', {'deleted_at': now()}, 0)
                self.w.audit(
                    db,
                    snapshot.project_id,
                    'publication.deleted',
                    {'publication_ref': self.r.reference(db, publication_id)},
                )
            result = {'publication_id': publication_id, 'deleted': True}
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def saved_preview(self, publication_id):
        from .publication_render import render_html

        with self.r.connection() as db:
            snapshot = self.saved(db, publication_id)
            output = next((value for value in snapshot.outputs if value.format == 'html'), None)
            if output:
                return output.content_ref, self.r.content(db, output.content_ref)
            document = PublicationDocument.model_validate(self.r.document(db, snapshot.document_ref))
            style = self.r.document(db, document.style_profile_ref)
            fonts = {font.filename: self.r.content(db, font.content_ref) for font in document.fonts}
            assets = self.assets(db, document)
        content = render_html(document, style, fonts, assets)
        return digest(content), content

    def publish_to_reader(self, publication_id, request, operation_id):
        from .reader_publication import publish

        payload = {'publication_id': publication_id, 'restricted': request.restricted}
        with self.r.connection() as db:
            snapshot = self.saved(db, publication_id)
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            existing, _ = self.r.setting(db, publication_id, 'reader_publication')
            if existing:
                return existing
            document = PublicationDocument.model_validate(self.r.document(db, snapshot.document_ref))
            project = self.r.document(db, document.project_ref)
            if (
                document.mode != 'final'
                or document.diagnostics
                or not document.units
                or not all(unit.ready for unit in document.units)
            ):
                fail(
                    'PUBLICATION_NOT_READY',
                    'Save a Final publication before publishing to Padma Reader.',
                    409,
                )
            if project['source_language'] != 'bo' or document.target_language != 'en':
                fail(
                    'READER_LANGUAGE_UNSUPPORTED',
                    'Choose a Tibetan–English publication for Padma Reader.',
                    409,
                )
            assets = self.assets(db, document)

        result = publish(
            document, publication_id, assets, request.restricted, request.github_token.get_secret_value()
        )
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            existing, version = self.r.setting(db, publication_id, 'reader_publication')
            if existing:
                result = existing
            else:
                self.r.save_setting(db, publication_id, 'reader_publication', result, version)
                self.w.audit(
                    db,
                    snapshot.project_id,
                    'publication.reader_requested',
                    {'publication_ref': self.r.reference(db, publication_id), **result},
                )
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def output(self, publication_id, format_):
        with self.r.connection() as db:
            snapshot = self.saved(db, publication_id)
            value = next((output for output in snapshot.outputs if output.format == format_), None)
            if value is None:
                fail('ARTIFACT_MISSING', 'This publication does not include the requested format.', 404)
            return value, self.r.content(db, value.content_ref)
