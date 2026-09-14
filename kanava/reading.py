"""Bounded reading windows and logical positions over the complete immutable source order."""

from __future__ import annotations

from .contracts import PublicationRequest, PublicationUnit, ReadingPositionSave, ReadingWindow, SourceEdition
from .errors import fail


class Reading:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def index(self, edition_id, query='', scope='all'):
        if scope not in {'all', 'source', 'target'}:
            fail('SCHEMA_INVALID', 'Choose source, translation, or both for reading search.')
        with self.r.connection() as db:
            edition = self.w.edition(db, edition_id)
            clauses, parameters = ['s.text_version_id=?'], [edition.text_version_id]
            if query:
                tests = []
                if scope in {'all', 'source'}:
                    tests.append('instr(s.source_text,?)>0')
                    parameters.append(query)
                if scope in {'all', 'target'}:
                    tests.append("instr(COALESCE(json_extract(d.data,'$.text'),v.target_text,''),?)>0")
                    parameters.append(query)
                clauses.append('(' + ' OR '.join(tests) + ')')
            rows = db.execute("""
                SELECT s.segment_id, length(s.source_text) AS source_length,
                       length(COALESCE(json_extract(d.data,'$.text'),v.target_text,'')) AS target_length,
                       json_extract(s.data,'$.type') AS type,
                       COALESCE(json_extract(f.data,'$.formatting'),json_extract(s.data,'$.initial_formatting')) AS formatting,
                       CASE WHEN COALESCE(json_extract(f.data,'$.formatting'),json_extract(s.data,'$.initial_formatting')) LIKE 'h_'
                         THEN substr(COALESCE(NULLIF(json_extract(d.data,'$.text'),''),NULLIF(v.target_text,''),s.source_text),1,180) ELSE '' END AS heading
                FROM segments s
                LEFT JOIN heads h ON h.edition_id=? AND h.segment_id=s.segment_id
                LEFT JOIN revisions v ON v.id=h.record_id
                LEFT JOIN drafts d ON d.edition_id=? AND d.segment_id=s.segment_id
                LEFT JOIN settings f ON f.scope=s.text_version_id AND f.key='formatting:'||s.segment_id
                WHERE """ + ' AND '.join(clauses) + ' ORDER BY s.segment_id', [edition_id, edition_id, *parameters]).fetchall()
            total = db.execute('SELECT count(*) FROM segments WHERE text_version_id=?', (edition.text_version_id,)).fetchone()[0]
            return {'text_version_id': edition.text_version_id, 'total': total, 'items': [dict(row) for row in rows]}

    def window(self, edition_id, request: ReadingWindow, *, editable=False):
        if len(set(request.segment_ids)) != len(request.segment_ids):
            fail('SCHEMA_INVALID', 'Choose each reading passage once.')
        with self.r.connection() as db:
            edition = self.w.edition(db, edition_id)
            source, _ = self.r.entity(db, edition.source_edition_id, SourceEdition, 'source_edition')
            policy = self.s.policies.effective(db, edition)
            units, rows = [], []
            for segment_id in request.segment_ids:
                segment = self.w.segment(db, edition.text_version_id, segment_id)
                target = self.s.publications.target(db, edition, segment, policy)
                if editable:
                    head, draft = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
                    formatting, revision = self.r.setting(db, edition.text_version_id, f'formatting:{segment_id}', {'formatting': segment.initial_formatting})
                    rows.append({'segment': segment, 'head': head, 'draft': draft, 'marks': target['target_marks'],
                                 'formatting': formatting['formatting'], 'formatting_revision': revision})
                phonetic_ref, phonetic_text, diagnostics = self.s.publications.phonetic(db, source, segment)
                formatting, _ = self.r.setting(db, edition.text_version_id, f'formatting:{segment_id}', {'formatting': segment.initial_formatting})
                units.append(PublicationUnit(segment_id=segment_id, source_start=segment.source_start, source_end=segment.source_end,
                    source_text=segment.source_text, type=segment.type, formatting=formatting['formatting'], formatting_ref=None,
                    list_item_id=segment.list_item_id, phonetic_revision_ref=phonetic_ref, phonetic_text=phonetic_text,
                    **{**target, 'diagnostics': [*target['diagnostics'], *diagnostics]}))
            annotations = self.s.publications.annotations(db, edition.project_id,
                PublicationRequest(source_edition_id=edition.source_edition_id, translation_edition_id=edition_id,
                                   annotation_types=['research', 'editorial', 'pedurma']), edition.text_version_id, units)
            return {'text_version_id': edition.text_version_id, 'units': units, 'annotations': annotations, **({'rows': rows} if editable else {})}

    def position(self, edition_id, view='reader'):
        with self.r.connection() as db:
            self.w.edition(db, edition_id)
            data, version = self.r.setting(db, edition_id, view + '_position', None)
            return {'position': data, 'version': version}

    def save_position(self, edition_id, request: ReadingPositionSave, view='reader'):
        with self.r.transaction() as db:
            edition = self.w.edition(db, edition_id)
            if request.position.text_version_id != edition.text_version_id:
                fail('TARGET_MISMATCH', 'The reading position belongs to a different source version.')
            self.w.segment(db, edition.text_version_id, request.position.segment_id)
            value = request.position.model_dump()
            version = self.r.save_setting(db, edition_id, view + '_position', value, request.expected_version)
            return {'position': value, 'version': version}
