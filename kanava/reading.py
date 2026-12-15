"""Bounded reading windows and logical positions over the complete immutable source order."""

from __future__ import annotations

from contextlib import nullcontext

from .contracts import PublicationRequest, PublicationUnit, ReadingPositionSave, ReadingWindow, SourceEdition
from .errors import KanavaError, fail
from .passage_points import answered as answered_points
from .passages import Passages, ai_findings


class Reading:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def index(self, edition_id, query='', scope='all', status='all', *, items=True):
        return Passages(self.s).index(edition_id, query, scope, status, include_items=items)

    def opening(self, edition_id, query, scope, status, view, recovered_segment):
        with self.r.connection() as db:
            index = Passages(self.s).index(edition_id, query, scope, status, db=db)
            state = self.position(edition_id, view, db=db)
            start = (
                recovered_segment
                if recovered_segment is not None
                else (state['position'] or {}).get('segment_id')
            )
            items = index['items']
            offset = next((i for i, item in enumerate(items) if item['segment_id'] == start), 0)
            ids = [item['segment_id'] for item in items[offset : offset + 6]]
            first = None
            if ids:
                try:
                    first = self.window(
                        edition_id, ReadingWindow(segment_ids=ids), editable=view == 'editor', db=db
                    )
                except KanavaError:
                    # The normal window request shows its passage-level error and retry control.
                    pass
            return index, state, first

    def window(self, edition_id, request: ReadingWindow, *, editable=False, db=None):
        if len(set(request.segment_ids)) != len(request.segment_ids):
            fail('SCHEMA_INVALID', 'Choose each reading passage once.')
        with self.r.connection() if db is None else nullcontext(db) as db:
            if not db.in_transaction:
                db.execute('BEGIN')
            edition = self.w.edition(db, edition_id)
            source, _ = self.r.entity(db, edition.source_edition_id, SourceEdition, 'source_edition')
            policy_changed = self.s.publications.policy_checker(
                db, lambda: self.s.policies.effective(db, edition)
            )
            phonetic = self.s.publications.phonetic_reader(db, source)
            inline_joins = self.s.source_editing.inline_joins(db, edition.text_version_id) if editable else {}
            units, rows, answered = [], [], answered_points(db, edition_id) if editable else {}
            for segment_id in request.segment_ids:
                segment = self.w.segment(db, edition.text_version_id, segment_id)
                head, draft = (
                    self.w.head(db, edition_id, segment_id),
                    self.w.draft(db, edition_id, segment_id),
                )
                target = self.s.publications.target(
                    db, edition, segment, policy_changed, revisions=(head, draft)
                )
                formatting, revision = self.r.setting(
                    db,
                    edition.text_version_id,
                    f'formatting:{segment_id}',
                    {'formatting': segment.initial_formatting},
                )
                if editable:
                    rows.append(
                        {
                            'segment': segment,
                            'head': head,
                            'draft': draft,
                            'marks': target['target_marks'],
                            'formatting': formatting['formatting'],
                            'formatting_revision': revision,
                            'findings': ai_findings(db, head, answered),
                            **(
                                {'source_joins': inline_joins[segment_id]}
                                if segment_id in inline_joins
                                else {}
                            ),
                        }
                    )
                phonetic_ref, phonetic_text, diagnostics = phonetic(segment)
                units.append(
                    PublicationUnit(
                        segment_id=segment_id,
                        source_start=segment.source_start,
                        source_end=segment.source_end,
                        source_text=segment.source_text,
                        source_content=segment.source_content,
                        type=segment.type,
                        formatting=formatting['formatting'],
                        formatting_ref=None,
                        list_item_id=segment.list_item_id,
                        phonetic_revision_ref=phonetic_ref,
                        phonetic_text=phonetic_text,
                        **{**target, 'diagnostics': [*target['diagnostics'], *diagnostics]},
                    )
                )
            annotations = self.s.publications.annotations(
                db,
                edition.project_id,
                PublicationRequest(
                    source_edition_id=edition.source_edition_id,
                    translation_edition_id=edition_id,
                    annotation_types=['research', 'editorial', 'pedurma'],
                ),
                edition.text_version_id,
                units,
            )
            return {
                'text_version_id': edition.text_version_id,
                'units': units,
                'annotations': annotations,
                **({'rows': rows} if editable else {}),
            }

    def position(self, edition_id, view='reader', *, db=None):
        with self.r.connection() if db is None else nullcontext(db) as db:
            self.w.edition(db, edition_id)
            data, version = self.r.setting(db, edition_id, self.r.personal_key(view + '_position'), None)
            return {'position': data, 'version': version}

    def save_position(self, edition_id, request: ReadingPositionSave, view='reader'):
        with self.r.transaction() as db:
            edition = self.w.edition(db, edition_id)
            if request.position.text_version_id != edition.text_version_id:
                fail('TARGET_MISMATCH', 'The reading position belongs to a different source version.')
            self.w.segment(db, edition.text_version_id, request.position.segment_id)
            value = request.position.model_dump()
            version = self.r.save_setting(
                db, edition_id, self.r.personal_key(view + '_position'), value, request.expected_version
            )
            return {'position': value, 'version': version}
