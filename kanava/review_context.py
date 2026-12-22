"""Deterministic, enumerable evidence for review of current native working text.

Every delivered item is content-addressed. Building a context claims availability,
never consultation or interpretation. The external review service owns pagination,
reading records and decision guards; this module only assembles native evidence.
"""

from __future__ import annotations

import json

from .artifact_nodes import artifact_size
from .contracts import TranslationEdition
from .errors import fail
from .integrity import digest, json_bytes
from .source_content import image_media

MAX_NEIGHBOR_RADIUS = 10


def _identity(kind, *parts):
    return kind + '_' + digest(json_bytes(list(parts)))[:24]


class ReviewContext:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def is_current_in(self, db, edition, segment_id, context_ref):
        retained = self.r.document(db, context_ref)
        legacy_formatting = not any(
            item['kind'] == 'source_segment' and 'formatting_revision' in item['content']
            for item in retained['items']
        )
        current = self.build_in(
            db,
            edition,
            segment_id,
            neighbor_radius=retained['scope']['neighbor_radius'],
            legacy_formatting=legacy_formatting,
            # A context captured while each word was linked holds every passage's links.
            word_links=any(item['kind'] == 'alignment' for item in retained['items']),
        )
        return digest(json_bytes(current)) == context_ref

    def build_in(
        self, db, edition, segment_id, *, neighbor_radius=1, legacy_formatting=False, word_links=False
    ):
        """Return the complete item inventory for an explicitly bounded source window.

        Notes and resources are not silently capped: callers paginate the immutable
        items. Neighbor bounds, all available item counts and unavailable references
        are disclosed. Rebuilding unchanged input produces exactly the same value.
        """
        if isinstance(edition, str):
            edition = self.w.edition(db, edition)
        elif isinstance(edition, dict):
            edition = TranslationEdition.model_validate(edition)
        if (
            isinstance(neighbor_radius, bool)
            or not isinstance(neighbor_radius, int)
            or not 0 <= neighbor_radius <= MAX_NEIGHBOR_RADIUS
        ):
            fail('SCHEMA_INVALID', f'Neighbor radius must be between 0 and {MAX_NEIGHBOR_RADIUS}.')
        manifest, manifest_ref = self.w.manifest(db, edition.text_version_id)
        source = self.w.version(db, edition.text_version_id)
        selected = next(
            (i for i, segment in enumerate(manifest.segments) if segment.segment_id == segment_id), None
        )
        if selected is None:
            fail('PASSAGE_NOT_FOUND', 'The requested passage does not exist.', 404)
        window = manifest.segments[max(0, selected - neighbor_radius) : selected + neighbor_radius + 1]
        items, unavailable = [], []
        ids = set()

        def add(reference_id, kind, content, *, source_first=False, **metadata):
            if reference_id in ids:
                return
            ids.add(reference_id)
            ref = self.r.artifact(db, content)
            items.append(
                {
                    'reference_id': reference_id,
                    'kind': kind,
                    'record_ref': ref,
                    'content': content,
                    'content_byte_count': len(json_bytes(content)),
                    'artifact_url': '/api/artifacts/' + ref,
                    'source_first': source_first,
                    **metadata,
                }
            )

        source_edition, _ = self.r.entity(db, edition.source_edition_id, kind='source_edition')
        add(
            'source_facts',
            'source_facts',
            {
                'project_id': edition.project_id,
                'source_edition_id': edition.source_edition_id,
                'source_name': source_edition['name'],
                'text_version_id': edition.text_version_id,
                'text_version_ref': self.r.reference(db, edition.text_version_id),
                'source_sha256': source.source_sha256,
                'manifest_ref': manifest_ref,
                'offset_unit': 'unicode-scalar',
                'source_is_fixed': True,
            },
            source_first=True,
        )
        policy = self.s.policies.effective(db, edition)
        policy_ref = self.r.artifact(db, policy)
        # Full rows include conditions, rationale and references. No lexical prefilter
        # or abbreviated preferred/allowed list can silently replace governing rows.
        for entry in policy['entries']:
            add(
                _identity('glossary', entry['collection_id'], entry['entry_id']),
                'governing_glossary',
                entry,
                source_first=True,
                policy_ref=policy_ref,
            )
        add(
            'governing_policy',
            'governing_policy',
            {
                **{key: value for key, value in policy.items() if key not in {'entries', 'collections'}},
                'collections': [
                    {key: value for key, value in collection.items() if key not in {'entries', 'guidelines'}}
                    for collection in policy['collections']
                ],
                'policy_ref': policy_ref,
            },
        )

        imported = self._imported_package(db, manifest.provenance_ref, unavailable)
        mappings = (
            {m['segment_id']: m for m in imported.get('result', {}).get('mappings', [])} if imported else {}
        )
        if imported:
            project_evidence = {}
            for role in ('evidence', 'historical_notes'):
                for path in imported['manifest'].get(role, []):
                    project_evidence.setdefault(path, []).append(role)
            for path, roles in sorted(project_evidence.items()):
                ref = imported['file_refs'].get(path)
                row = (
                    db.execute('SELECT media_type FROM artifacts WHERE hash=?', (ref,)).fetchone()
                    if ref
                    else None
                )
                if row is None:
                    unavailable.append(
                        {
                            'kind': 'imported_project_evidence',
                            'path': path,
                            'record_ref': ref,
                            'reason': 'retained_project_evidence_unavailable',
                        }
                    )
                    continue
                raw = self.r.content(db, ref)
                try:
                    text = raw.decode('utf-8', 'strict')
                except UnicodeError:
                    text = None
                add(
                    _identity('imported_project_evidence', path),
                    'imported_project_evidence',
                    {
                        'path': path,
                        'roles': roles,
                        'text': text,
                        'original_bytes_ref': ref,
                        'media_type': row['media_type'],
                        'byte_count': len(raw),
                        'artifact_url': '/api/artifacts/' + ref,
                        'text_supplied': text is not None,
                        'binary_bytes_supplied': False,
                        'historical_input': True,
                        'current_review_or_approval': False,
                        'source_revision': imported['manifest']['source_revision'],
                        'package_id': imported['result']['package_id'],
                    },
                )
        notes, cache = {}, {}
        for segment in window:
            sid = segment.segment_id
            relation = 'selected' if sid == segment_id else 'neighbor'
            formatting, formatting_revision = self.r.setting(
                db, edition.text_version_id, f'formatting:{sid}', {'formatting': segment.initial_formatting}
            )
            segment_data = segment.model_dump()
            # Older evidence implicitly carries the manifest's formatting at revision zero.
            if formatting_revision or not legacy_formatting:
                segment_data.update(
                    formatting=formatting['formatting'], formatting_revision=formatting_revision
                )
            add(
                'source_' + str(sid),
                'source_segment',
                segment_data,
                source_first=True,
                relation=relation,
                segment_id=sid,
                source_version_ref=self.r.reference(db, edition.text_version_id),
                manifest_ref=manifest_ref,
            )
            draft, head = (
                self.w.draft(db, edition.translation_edition_id, sid),
                self.w.head(db, edition.translation_edition_id, sid),
            )
            current = draft or head
            row = db.execute(
                'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?',
                (edition.translation_edition_id, sid),
            ).fetchone()
            current_ref = (
                self.r.reference(db, row[0])
                if row
                else self.r.reference(db, head['pair_revision_id'])
                if head
                else None
            )
            text = draft['text'] if draft else head['target_text'] if head else ''
            revision, sequence = head['revision'] if head else 0, draft['sequence'] if draft else 0
            add(
                'target_' + str(sid),
                'current_target',
                {
                    'translation_edition_id': edition.translation_edition_id,
                    'text_version_id': edition.text_version_id,
                    'segment_id': sid,
                    'text': text,
                    'text_sha256': digest(text),
                    'state': 'draft' if draft else 'accepted_revision' if head else 'missing',
                    'draft_sequence': sequence,
                    'accepted_revision': revision,
                    'base_revision': draft['base_revision'] if draft else revision,
                    'current_record_ref': current_ref,
                    'marks': current.get('marks', []) if current else [],
                },
                relation=relation,
                segment_id=sid,
            )
            if not current:
                unavailable.append(
                    {'kind': 'current_target', 'segment_id': sid, 'reason': 'no_draft_or_accepted_revision'}
                )
            snapshot_id = current.get('source_token_snapshot_id') if current else None
            snapshot = (
                self.w.load_snapshot(db, snapshot_id, edition.text_version_id, sid, 'source')
                if snapshot_id
                else None
            )
            if not snapshot:
                snapshot = self.w.latest_source_snapshot(db, edition.text_version_id, sid)
            if snapshot:
                add(
                    'source_tokens_' + str(sid),
                    'source_tokens',
                    snapshot.model_dump(),
                    source_first=True,
                    segment_id=sid,
                    relation=relation,
                    snapshot_ref=self.r.reference(db, snapshot.token_snapshot_id),
                )
            if word_links:
                # Rebuilt only to tell whether a context captured with word links still matches its passage
                # (is_current_in): a new context holds none.
                alignment = current.get('alignment') if current else None
                alignment_valid = bool(alignment is not None and (not draft or draft.get('alignment_valid')))
                add(
                    'alignment_' + str(sid),
                    'alignment',
                    {
                        'segment_id': sid,
                        'state': 'available'
                        if alignment_valid
                        else 'invalid'
                        if alignment is not None
                        else 'missing',
                        'alignment': alignment,
                        'alignment_valid': alignment_valid,
                        'source_token_snapshot_id': snapshot_id,
                        'current_record_ref': current_ref,
                        'diagnostics': current.get('diagnostics', []) if current else [],
                        'fine_alignment_verified': False,
                    },
                    relation=relation,
                    segment_id=sid,
                )
            for note in self.s.annotations.evidence_notes(
                db,
                {
                    'project_id': edition.project_id,
                    'text_version_id': edition.text_version_id,
                    'translation_edition_id': edition.translation_edition_id,
                    'segment_id': sid,
                    'source_sha256': segment.source_sha256,
                    'target_text': text,
                    'revision': revision,
                    'draft_sequence': sequence,
                },
                cache=cache,
            ):
                value = notes.setdefault(note['annotation_id'], {'note': note, 'attachments': []})
                value['attachments'].append(
                    {
                        'segment_id': sid,
                        'relation': note['attachment'],
                        'via_annotation_id': note['attachment_annotation_id'],
                    }
                )
                if sid == segment_id:
                    value['note'] = note
            mapping = mappings.get(sid)
            if mapping:
                baseline = self._document(db, mapping['baseline_ref'], unavailable, 'imported_pair_mapping')
                add(
                    'imported_pair_' + str(sid),
                    'imported_pair_mapping',
                    {
                        'mapping': mapping,
                        'baseline': baseline,
                        'package_id': imported['result']['package_id'],
                        'source_revision': imported['manifest']['source_revision'],
                        'historical_input': True,
                        'current_target_record_ref': current_ref,
                    },
                    relation=relation,
                    segment_id=sid,
                    baseline_ref=mapping['baseline_ref'],
                )
                if baseline and baseline.get('source_container') is not None:
                    add(
                        'source_locator_' + str(sid),
                        'source_locator',
                        {
                            'external_pair_id': mapping['pair_id'],
                            'source_container': baseline['source_container'],
                            'source_revision': imported['manifest']['source_revision'],
                            'package_id': imported['result']['package_id'],
                            'baseline_ref': mapping['baseline_ref'],
                        },
                        source_first=True,
                        segment_id=sid,
                        relation=relation,
                    )
            if source.golden_edition_ref:
                from .golden_evidence import source_evidence

                add(
                    'golden_source_' + str(sid),
                    'golden_source',
                    source_evidence(self.w, db, source, segment),
                    source_first=True,
                    segment_id=sid,
                    relation=relation,
                )
            if segment.source_content:
                for asset in segment.source_content.assets:
                    self._asset(
                        db,
                        add,
                        unavailable,
                        asset.model_dump(),
                        source_first=True,
                        attachment={'segment_id': sid, 'relation': relation},
                    )

        resources = {}
        for row in db.execute(
            (
                "SELECT id,kind,record_id FROM entities WHERE project_id=? AND kind IN ('bibliography',"
                "'witness') ORDER BY kind,id"
            ),
            (edition.project_id,),
        ):
            value, _ = self.r.entity(db, row['id'], kind=row['kind'])
            ref = self.r.reference(db, row['record_id'])
            resources[row['id']] = {'kind': row['kind'], 'value': value, 'ref': ref}
        selected_resources = {
            (record['kind'], rid, record['ref'])
            for rid, record in resources.items()
            if record['value'].get('active', True)
        }
        for annotation_id, selected_note in sorted(notes.items()):
            note = selected_note['note']
            content = {
                **self._mask_author(note, annotation_id),
                'relevant_attachments': selected_note['attachments'],
            }
            add(
                _identity('note', annotation_id),
                'project_note',
                content,
                annotation_ref=note['annotation_ref'],
            )
            for ref in note.get('reference_refs', []):
                value = self._document(db, ref, unavailable, 'bibliography')
                if value:
                    selected_resources.add(('bibliography', value.get('reference_id', ref), ref))
            for rid in note.get('reference_ids', []):
                if rid in resources:
                    selected_resources.add(('bibliography', rid, resources[rid]['ref']))
                else:
                    unavailable.append(
                        {'kind': 'bibliography', 'reference_id': rid, 'reason': 'current_record_unavailable'}
                    )
            for ref in note.get('witness_refs', []):
                value = self._document(db, ref, unavailable, 'witness')
                if value:
                    selected_resources.add(('witness', value.get('witness_id', ref), ref))
            if note.get('reference'):
                add(
                    _identity('note_reference', annotation_id),
                    'bibliography',
                    self._mask_author({'reference': note['reference']}, annotation_id),
                    annotation_ref=note['annotation_ref'],
                    attribution_audit_ref=note['annotation_ref'],
                )
            if note.get('raw_apparatus'):
                add(
                    _identity('apparatus', annotation_id),
                    'source_apparatus',
                    {
                        'raw_apparatus': note['raw_apparatus'],
                        'lemma': note.get('lemma', ''),
                        'original_marker': note.get('original_marker', ''),
                        'annotation_ref': note['annotation_ref'],
                        'text_version_id': note.get('text_version_id'),
                        'segment_id': note.get('segment_id'),
                        'additional_segments': note.get('additional_segments', []),
                        'anchor_ref': note.get('anchor_ref'),
                        'anchor_status': note['anchor_status'],
                        'anchor_stale_reasons': note['anchor_stale_reasons'],
                    },
                    source_first=True,
                )
            for index, variant in enumerate(note.get('variants', [])):
                add(
                    _identity('variant', annotation_id, index),
                    'source_variant',
                    {
                        'variant': variant,
                        'lemma': note.get('lemma', ''),
                        'original_marker': note.get('original_marker', ''),
                        'raw_apparatus': note.get('raw_apparatus', ''),
                        'annotation_ref': note['annotation_ref'],
                        'anchor_ref': note.get('anchor_ref'),
                        'anchor_status': note['anchor_status'],
                        'anchor_stale_reasons': note['anchor_stale_reasons'],
                        'text_version_id': note.get('text_version_id'),
                        'segment_id': note.get('segment_id'),
                        'additional_segments': note.get('additional_segments', []),
                        'start': note.get('start'),
                        'end': note.get('end'),
                        'anchor_text': note.get('anchor_text', ''),
                        'is_alternative_source_reading': True,
                        'is_fixed_source_replacement': False,
                    },
                    source_first=True,
                )
                rid = variant.get('witness_id')
                if rid:
                    if rid in resources:
                        selected_resources.add(('witness', rid, resources[rid]['ref']))
                    else:
                        unavailable.append(
                            {'kind': 'witness', 'reference_id': rid, 'reason': 'current_record_unavailable'}
                        )
            if note.get('imported_note_ref'):
                historical = self._document(db, note['imported_note_ref'], unavailable, 'imported_note')
                if historical is not None:
                    add(
                        _identity('imported_note', annotation_id),
                        'imported_note_history',
                        {
                            'original': historical,
                            'current_annotation_ref': note['annotation_ref'],
                            'current_disposition': note['disposition'],
                            'historical_input': True,
                        },
                        imported_note_ref=note['imported_note_ref'],
                    )
            for asset in note.get('assets', []):
                self._asset(
                    db,
                    add,
                    unavailable,
                    asset,
                    source_first=note.get('anchor_side', 'source') == 'source',
                    attachment={'annotation_id': annotation_id, 'annotation_ref': note['annotation_ref']},
                )

        # Witness bibliography can itself be revisioned. Retain both the witness's
        # exact historical reference and the current project resource, if different.
        for kind, _rid, ref in sorted(selected_resources):
            if kind == 'witness':
                value = self._document(db, ref, unavailable, kind)
                if value and value.get('reference_ref'):
                    bib = self._document(db, value['reference_ref'], unavailable, 'bibliography')
                    if bib:
                        selected_resources.add(
                            (
                                'bibliography',
                                bib.get('reference_id', value['reference_ref']),
                                value['reference_ref'],
                            )
                        )
        for kind, rid, ref in sorted(selected_resources):
            value = self._document(db, ref, unavailable, kind)
            if value is None:
                continue
            latest = resources.get(rid)
            current_ref = latest['ref'] if latest else None
            provenance = {
                'original_record_ref': ref,
                'current_record_ref': current_ref,
                'is_current_revision': ref == current_ref,
                'active': value.get('active', True),
            }
            if kind == 'bibliography':
                reference = value.get('reference', {})
                provenance['quotation_supplied'] = bool(reference.get('passage', '').strip())
                provenance['external_source_fetched'] = False
                if not provenance['quotation_supplied']:
                    unavailable.append(
                        {
                            'kind': 'bibliography_text',
                            'record_ref': ref,
                            'reference_id': rid,
                            'reason': 'citation_metadata_only_no_reference_text_supplied',
                        }
                    )
            add(
                _identity(kind, rid, ref),
                kind,
                {**self._mask_author(value, rid), **provenance},
                attribution_audit_ref=ref,
            )
            if kind == 'witness':
                add(
                    _identity('witness_identity', rid, ref),
                    'witness_identity',
                    {
                        **{
                            key: value.get(key)
                            for key in ('witness_id', 'siglum', 'reference_id', 'reference_ref')
                        },
                        **provenance,
                    },
                    source_first=True,
                )

        counts = {}
        for item in items:
            counts[item['kind']] = counts.get(item['kind'], 0) + 1
        window_ids = {segment.segment_id for segment in window}
        outside_attachments = {}
        for annotation_id, selected_note in notes.items():
            note = selected_note['note']
            if note['anchor_current'] is None:
                continue
            for sid in [note.get('segment_id'), *note.get('additional_segments', [])]:
                if sid is not None and sid not in window_ids:
                    outside_attachments.setdefault(sid, set()).add(annotation_id)
        attachment_passages = []
        for sid, annotation_ids in sorted(outside_attachments.items()):
            row = db.execute(
                'SELECT 1 FROM segments WHERE text_version_id=? AND segment_id=?',
                (edition.text_version_id, sid),
            ).fetchone()
            segment = self.w.segment(db, edition.text_version_id, sid) if row else None
            ref = self.r.artifact(db, segment) if segment else None
            attachment_passages.append(
                {
                    'text_version_id': edition.text_version_id,
                    'segment_id': sid,
                    'annotation_ids': sorted(annotation_ids),
                    'source_version_ref': self.r.reference(db, edition.text_version_id),
                    'source_sha256': segment.source_sha256 if segment else None,
                    'record_ref': ref,
                    'artifact_url': '/api/artifacts/' + ref if ref else None,
                    'available': segment is not None,
                    'supplied': False,
                    'target_supplied': False,
                    'reason': 'outside_requested_neighbor_window',
                }
            )
            if segment is None:
                unavailable.append(
                    {
                        'kind': 'attached_source_segment',
                        'segment_id': sid,
                        'reason': 'source_attachment_unavailable',
                    }
                )
        # Duplicate missing links are common in shared notes; keep one stable report.
        unavailable = [
            json.loads(value) for value in sorted({json_bytes(item).decode() for item in unavailable})
        ]
        return {
            'schema_version': 1,
            'items': items,
            'policy_ref': policy_ref,
            'scope': {
                'project_id': edition.project_id,
                'source_edition_id': edition.source_edition_id,
                'translation_edition_id': edition.translation_edition_id,
                'text_version_id': edition.text_version_id,
                'segment_id': segment_id,
                'neighbor_radius': neighbor_radius,
                'segment_ids': [segment.segment_id for segment in window],
                'source_inventory_count': len(manifest.segments),
            },
            'retrieval': {
                'reference_status': 'available_not_consulted',
                'item_count': len(items),
                'counts_by_kind': counts,
                'content_byte_count': sum(item['content_byte_count'] for item in items),
                'largest_item_byte_count': max((item['content_byte_count'] for item in items), default=0),
                'source_first_item_count': sum(item['source_first'] for item in items),
                'notes_count': len(notes),
                'glossary_rows': len(policy['entries']),
                'neighbor_radius_limit': MAX_NEIGHBOR_RADIUS,
                'window_is_complete': True,
                'attachment_passages_outside_window': attachment_passages,
                'all_attachment_passages_supplied': not attachment_passages,
                'items_truncated': False,
                'pagination_unit': 'item',
                'pagination_owned_by': 'review_run_context',
                'unavailable': unavailable,
                'image_bytes_supplied': False,
                'reference_urls_fetched': False,
                'project_resources_scope': (
                    'all active project bibliography/witnesses plus exact note-linked versions'
                ),
                'comparison_attribution': (
                    'Structured bibliography authors use stable aliases; exact audit refs and locators '
                    'remain available. Titles and prose may identify a source; blindness is not asserted.'
                ),
            },
        }

    def _document(self, db, ref, unavailable, kind):
        if not db.execute('SELECT 1 FROM artifacts WHERE hash=?', (ref,)).fetchone():
            unavailable.append({'kind': kind, 'record_ref': ref, 'reason': 'retained_artifact_unavailable'})
            return None
        try:
            return self.r.document(db, ref)
        except (ValueError, UnicodeError):
            unavailable.append({'kind': kind, 'record_ref': ref, 'reason': 'retained_document_unreadable'})
            return None

    def _imported_package(self, db, provenance_ref, unavailable):
        provenance = self._document(db, provenance_ref, unavailable, 'source_provenance')
        package_id = provenance.get('package_id') if isinstance(provenance, dict) else None
        if not package_id:
            return None
        row = db.execute(
            "SELECT artifact_ref FROM records WHERE id=? AND kind='completed_package'", (package_id,)
        ).fetchone()
        if row is None:
            unavailable.append(
                {
                    'kind': 'completed_package',
                    'record_id': package_id,
                    'reason': 'retained_record_unavailable',
                }
            )
            return None
        return self._document(db, row[0], unavailable, 'completed_package')

    @staticmethod
    def _mask_author(value, identity):
        """Conceal structured comparison attribution without inventing a citation."""
        value = dict(value)
        reference = value.get('reference')
        if isinstance(reference, dict) and reference.get('author'):
            value['reference'] = {**reference, 'author': 'Reference ' + digest(identity)[:8]}
            value['comparison_author_concealed'] = True
        return value

    def _asset(self, db, add, unavailable, asset, *, source_first, attachment):
        ref = asset.get('bytes_ref', asset.get('sha256'))
        raw = self.r.content(db, ref) if ref and artifact_size(db, ref) is not None else None
        media = image_media(raw) if raw is not None else None
        available = bool(media)
        content = {
            'path': asset.get('path', ''),
            'alt': asset.get('alt', ''),
            'bytes_ref': ref,
            'media_type': media or asset.get('media_type'),
            'byte_count': len(raw) if raw is not None else None,
            'image_available': available,
            'bytes_supplied': False,
            'artifact_url': '/api/artifacts/' + ref if ref and raw is not None else None,
            'availability': 'retained_image'
            if available
            else 'retained_nonimage'
            if raw is not None
            else 'unavailable',
            'attachment': attachment,
        }
        is_source_asset = 'segment_id' in attachment
        add(
            _identity('asset', ref, asset.get('path'), attachment),
            'source_image' if is_source_asset else 'note_asset',
            content,
            source_first=bool(source_first and (available or is_source_asset)),
        )
        if not available:
            unavailable.append(
                {
                    'kind': 'image',
                    'bytes_ref': ref,
                    'path': asset.get('path', ''),
                    'reason': 'not_an_inert_image' if raw is not None else 'retained_asset_unavailable',
                }
            )
