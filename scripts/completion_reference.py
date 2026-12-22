"""Exercise a copied reference library; never run against the owner's original.

Requires an explicit original path so accidental in-place verification is rejected.
The copy receives draft publication snapshots and a verified portable backup.
No model worker, human review, Ready action, or source/translation edit is invoked.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from bs4 import BeautifulSoup
from docx import Document
from pypdf import PdfReader

from kanava.api import Services
from kanava.backups import audit_database
from kanava.completion_contracts import PublicationTaskCreate
from kanava.contracts import PublicationDocument, PublicationRender, PublicationRequest
from kanava.errors import KanavaError
from kanava.imports import extract_lotsawa
from kanava.integrity import digest
from kanava.storage import identity

LAYOUTS = ['target', 'target_phonetics', 'target_phonetics_source', 'source', 'target_source']


def fingerprint(directory):
    return {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob('*'))
        if path.is_file()
    }


def retained_state(services):
    with services.workspace.repo.connection() as db:
        return {
            'heads': [
                list(row)
                for row in db.execute(
                    'SELECT edition_id,segment_id,revision,record_id FROM heads ORDER BY edition_id,'
                    'segment_id'
                )
            ],
            'ready': [list(row) for row in db.execute('SELECT * FROM ready ORDER BY edition_id,segment_id')],
            'drafts': [
                list(row)
                for row in db.execute(
                    'SELECT edition_id,segment_id,sequence,record_id FROM drafts ORDER BY edition_id,'
                    'segment_id'
                )
            ],
            'reviews': [
                list(row)
                for row in db.execute("SELECT id,artifact_ref FROM records WHERE kind='review' ORDER BY id")
            ],
        }


def compact(text):
    return ''.join(ch for ch in text if not ch.isspace())


def ordered_components(document, extracted, markdown=False):
    text, cursor, missing = compact(extracted), 0, []
    for unit in document.units:
        values = []
        if document.layout != 'source':
            values.append(('target', unit.target_text or ''))
        if document.layout in {'target_phonetics', 'target_phonetics_source'}:
            values.append(('phonetic', unit.phonetic_text or ''))
        if document.layout in {'source', 'target_source', 'target_phonetics_source'}:
            values.append(('source', unit.source_text))
        for side, value in values:
            if markdown:
                from kanava.publication_render import markdown_text

                value = markdown_text(value)
            needle = compact(value)
            if not needle:
                continue
            at = text.find(needle, cursor)
            if at < 0:
                missing.append({'segment_id': unit.segment_id, 'component': side})
            else:
                cursor = at + len(needle)
    return {
        'all_components_found_in_order': not missing,
        'unmatched_components': missing,
        'extracted_scalars': len(extracted),
        'normalization': 'Only whitespace removed for wrap comparison; no Unicode normalization.',
    }


def pdf_body(path, style):
    """Decode PDF ActualText and retain literal line-ending hyphens.

    Body cropping excludes repeated running headers/footers, including when a
    single logical unit spans pages. Canonical characters are never normalized.
    """
    executable = shutil.which('pdftotext')
    if executable is None:
        raise RuntimeError(
            'Reference PDF verification requires Poppler pdftotext; no extraction gate was skipped.'
        )
    values = style['values']

    def point(mm):
        return str(round(mm * 72 / 25.4))

    command = [
        executable,
        '-layout',
        '-enc',
        'UTF-8',
        '-r',
        '72',
        '-x',
        '0',
        '-y',
        point(values['margin-top']),
        '-W',
        point(values['paper-width']),
        '-H',
        point(values['paper-height'] - values['margin-top'] - values['margin-bottom']),
        str(path),
        '-',
    ]
    return subprocess.check_output(command, timeout=60).decode('utf-8', 'strict')


def finish_backup(backups, task):
    while True:
        result = next(value for value in backups.list() if value['task_id'] == task['task_id'])
        if result['state'] in {'completed', 'failed', 'cancelled'}:
            if result['state'] != 'completed':
                raise RuntimeError(result)
            return result
        if not backups.run_next():
            raise RuntimeError('The explicitly queued verification backup did not run.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--library-copy', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    original, copied = args.original.resolve(), args.library_copy.resolve()
    if copied == original or copied.is_relative_to(original) or original.is_relative_to(copied):
        raise SystemExit('The acceptance copy must be independent from the original library.')
    if not (copied / 'kanava.sqlite3').is_file():
        raise SystemExit('Prepare a complete separate reference-library copy first.')
    before_original = fingerprint(original)
    output = args.artifacts.resolve()
    if output.is_relative_to(original) or args.evidence.resolve().is_relative_to(original):
        raise SystemExit('Evidence must not be written inside the original library.')
    output.mkdir(parents=True, exist_ok=True)
    report = {
        'checked_at': datetime.now(UTC).isoformat(),
        'copy_only': True,
        'model_calls': 0,
        'human_reviews_created': 0,
        'ready_marks_created': 0,
        'original_library': str(original),
        'copy_library': str(copied),
    }
    s = Services(copied)
    r = s.workspace.repo
    with r.connection() as db:
        pref, pref_version = s.backups.preferences(db)
    pref.directory, pref.enabled = str(output / 'backups'), False
    s.backups.save_preferences(pref.model_dump(), pref_version)
    baseline = retained_state(s)
    with r.connection() as db:
        project = r.entities(db, 'project')[0]
        project_id = project['project_id']
        source, _ = r.entity(db, project['selected_source_edition_id'], kind='source_edition')
        version = s.workspace.version(db, source['active_text_version_id'])
        imported = r.load(db, project['original_import_id'], kind='import')
        raw_html = r.content(db, imported['original_response_ref'])
        extraction = extract_lotsawa(raw_html, imported['supplied_url'], imported['final_url'])
        retained_manifest = r.document(db, imported['extraction_manifest_ref'])
        report['source'] = {
            'scalars': len(version.source_text),
            'sha256': version.source_sha256,
            'segments': db.execute(
                'SELECT count(*) FROM segments WHERE text_version_id=?', (version.text_version_id,)
            ).fetchone()[0],
            'retained_html_sha256': digest(raw_html),
            'import_url': imported['final_url'],
            'reextraction_equal': extraction.text == version.source_text,
            'reextraction_manifest_equal': extraction.extraction == retained_manifest,
            'headings': [
                block
                for block in extraction.extraction['blocks']
                if block['tag'] in {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
            ],
            'source_notes': extraction.notes,
            'extraction_diagnostics': extraction.diagnostics,
        }
        editions = r.entities(db, 'translation_edition', project_id)
        # The reference library's editions keep the purpose they were made with; later ones have none.
        edition = next((value for value in editions if value.get('purpose') == 'readable'), editions[0])
        reviews = [
            r.load(db, row['id'], kind='review')
            for row in db.execute("SELECT id FROM records WHERE kind='review'")
        ]
        report['reviews'] = {
            'counts': dict(Counter(value['reviewer_kind'] + ':' + value['outcome'] for value in reviews)),
            'ready_marks': db.execute('SELECT count(*) FROM ready WHERE ready=1').fetchone()[0],
            'findings': [],
        }
        for review in reviews:
            if not review['findings']:
                continue
            pair = r.load(db, review['pair_revision_id'], kind='pair_revision')
            own_edition = s.workspace.edition(db, pair['translation_edition_id'])
            report['reviews']['findings'].append(
                {
                    'reviewer_kind': review['reviewer_kind'],
                    'edition': own_edition.name,
                    'segment_id': pair['segment_id'],
                    'revision': pair['revision'],
                    'source': s.workspace.segment(
                        db, pair['text_version_id'], pair['segment_id']
                    ).source_text,
                    'translation': pair['target_text'],
                    'outcome': review['outcome'],
                    'findings': review['findings'],
                }
            )
        pending = [
            value for value in r.entities(db, 'alignment_request', project_id) if value['state'] == 'pending'
        ]
        report['mapping_proposals'] = []
        for value in pending:
            base = value['base']
            head = s.workspace.head(db, value['translation_edition_id'], value['segment_id'])
            draft = s.workspace.draft(db, value['translation_edition_id'], value['segment_id'])
            current = draft if draft else head
            text = current.get('text', current.get('target_text', ''))
            report['mapping_proposals'].append(
                {
                    'request_id': value['request_id'],
                    'segment_id': value['segment_id'],
                    'edition_id': value['translation_edition_id'],
                    'state': value['state'],
                    'result_ref': value['result_ref'],
                    'base_matches_current': base['revision'] == head['revision']
                    and base['sequence'] == (draft['sequence'] if draft else 0)
                    and base['text_sha256'] == digest(text)
                    and base['source_snapshot_id'] == current['source_token_snapshot_id'],
                    'human_decision_required': True,
                }
            )
    report['initial_retained_data_audit'] = audit_database(r.path)
    report['publications'] = []
    for layout in LAYOUTS:
        request = PublicationRequest(
            source_edition_id=source['source_edition_id'],
            translation_edition_id=None if layout == 'source' else edition['translation_edition_id'],
            layout=layout,
            mode='draft',
        )
        capture_id = 'completion-reference-capture:' + layout
        document = s.publications.capture(project_id, request, capture_id)
        task = s.publication_tasks.enqueue(
            project_id,
            PublicationTaskCreate(
                operation_id='completion-reference-task:' + layout,
                render=PublicationRender(
                    document_id=document.document_id, formats=['html', 'docx', 'pdf', 'text', 'markdown']
                ),
            ),
        )
        task = s.publication_tasks.get(task['task_id'])
        while task['state'] in {'queued', 'running'}:
            if not s.publication_tasks.run_next():
                raise RuntimeError('The retained publication task did not run.')
            task = s.publication_tasks.get(task['task_id'])
        if task['state'] != 'completed':
            raise RuntimeError(task)
        with r.connection() as db:
            snapshot = r.load(db, task['publication_id'], kind='publication')
            document = PublicationDocument.model_validate(r.document(db, snapshot['document_ref']))
            style = r.document(db, document.style_profile_ref)
            item = {
                'layout': layout,
                'mode': 'draft',
                'units': len(document.units),
                'task_id': task['task_id'],
                'publication_id': snapshot['publication_id'],
                'formats': {},
            }
            for artifact in snapshot['outputs']:
                data = r.content(db, artifact['content_ref'])
                suffix = {'markdown': 'md', 'text': 'txt'}.get(artifact['format'], artifact['format'])
                filename = output / (layout + '.' + suffix)
                filename.write_bytes(data)
                details = {'path': str(filename), 'sha256': digest(data), 'bytes': len(data)}
                if artifact['format'] == 'pdf':
                    pdf = PdfReader(io.BytesIO(data))
                    details.update(
                        pages=len(pdf.pages),
                        decoder='Poppler pdftotext -layout, body crop, ActualText-aware',
                        **ordered_components(document, pdf_body(filename, style)),
                    )
                    details['pypdf_diagnostic_nul_count'] = sum(
                        page.extract_text().count(chr(0)) for page in pdf.pages
                    )
                elif artifact['format'] == 'docx':
                    word = Document(io.BytesIO(data))
                    details.update(**ordered_components(document, '\n'.join(p.text for p in word.paragraphs)))
                elif artifact['format'] == 'html':
                    html = BeautifulSoup(data, 'html.parser')
                    details.update(**ordered_components(document, html.get_text(separator='\n')))
                elif artifact['format'] == 'text':
                    details.update(**ordered_components(document, data.decode('utf-8')))
                elif artifact['format'] == 'markdown':
                    details.update(**ordered_components(document, data.decode('utf-8'), markdown=True))
                if not details.get('all_components_found_in_order', False):
                    raise AssertionError(
                        {'layout': layout, 'format': artifact['format'], 'text_coverage': details}
                    )
                item['formats'][artifact['format']] = details
        report['publications'].append(item)
        print('Reference publication:', layout, item['formats']['pdf']['pages'], 'PDF pages', flush=True)
    try:
        s.publications.capture(
            project_id,
            PublicationRequest(
                source_edition_id=source['source_edition_id'],
                translation_edition_id=edition['translation_edition_id'],
                layout='target_source',
                mode='final',
            ),
            'completion-final-guard',
        )
    except KanavaError as exc:
        report['final_publication_guard'] = {
            'rejected': True,
            'diagnostics': [d.model_dump() for d in exc.diagnostics],
        }
    else:
        raise AssertionError('Final publication unexpectedly accepted work without human Ready marks.')
    report['after_retained_data_audit'] = audit_database(r.path)
    report['heads_drafts_reviews_ready_unchanged'] = retained_state(s) == baseline
    archive = finish_backup(s.backups, s.backups.enqueue('completion-reference-backup'))
    destination = output / 'restored-library'
    upload_id = identity('upload_')
    shutil.copyfile(archive['archive_path'], s.backups.incoming / (upload_id + '.kanava'))
    restored_task = finish_backup(
        s.backups,
        s.backups.enqueue('completion-reference-restore', upload_id=upload_id, destination=str(destination)),
    )
    restored = Services(destination)
    report['restore'] = {
        'state': restored_task['state'],
        'archive_sha256': archive['archive_sha256'],
        'archive_bytes': archive['archive_bytes'],
        'retained_work_equal': retained_state(restored) == baseline,
        'audit': audit_database(restored.workspace.repo.path),
        'publication_count': len(restored.publications.list(project_id)),
    }
    report['original_library_files_unchanged'] = fingerprint(original) == before_original
    report['limits'] = [
        'No human Ready or semantic-review approval is implied by structural validation.',
        'Native operating-system IME and native Word rendering are separate acceptance gates.',
        (
            'PDF extraction uses ActualText-aware, layout-preserving body extraction; only whitespace is '
            'removed for wrapping comparisons. Visual inspection is recorded separately.'
        ),
        'The external English reference was not added to any retained model input.',
    ]
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    if not report['original_library_files_unchanged'] or not report['heads_drafts_reviews_ready_unchanged']:
        raise AssertionError('A protected reference-state comparison failed.')
    print('Reference report:', args.evidence, flush=True)


if __name__ == '__main__':
    main()
