"""Evidence selection and immutable draft context; synthetic software fixtures only."""

import pytest
from conftest import two_translations

from kanava.api import Services
from kanava.completion_contracts import AnnotationReattach, BibliographySave, WitnessSave
from kanava.contracts import (
    AnnotationInput,
    AnnotationSave,
    DraftSave,
    GlossaryEntry,
    ModelRequest,
    PolicyInput,
    ProjectCreate,
    Reference,
    ResearchInput,
    SegmentProposal,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    Variant,
)
from kanava.integrity import digest, json_bytes
from kanava.research import supplied_references
from kanava.review_context import ReviewContext


@pytest.fixture
def context_work(tmp_path):
    services = Services(tmp_path)
    sources = ['བོད་ ཡིག།', 'ཆོས།', 'དགེ་བ།', 'བཀྲ་ཤིས།']
    with two_translations():
        project = services.projects.create(
            ProjectCreate(title='External context fixture', text='\n\n'.join(sources), word_matching=True),
            'source',
        )
    with services.workspace.repo.transaction() as db:
        provenance = services.workspace.repo.artifact(db, {'actor': 'deterministic software fixture'})
        db.execute("UPDATE jobs SET state='cancelled'")
    services.projects.segment(
        project['source_edition']['active_text_version_id'],
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for text in sources
        ],
        provenance,
    )
    edition_id = project['editions'][0]['translation_edition_id']
    for sid, text in enumerate(['First English.', 'Current English.', 'Neighbor English.'], 1):
        services.editor.save(
            edition_id,
            sid,
            DraftSave(
                operation_id='draft-' + str(sid),
                client_id='fixture',
                expected_sequence=0,
                expected_parent_revision=0,
                text=text,
            ),
        )
    return services, project, edition_id


def note(work, annotation_id, **values):
    services, project, edition_id = work
    revision = values.pop('expected_revision', 0)
    return services.annotations.save(
        project['project']['project_id'],
        annotation_id,
        AnnotationSave(
            operation_id=annotation_id + '-' + str(revision),
            expected_revision=revision,
            annotation=AnnotationInput(
                type=values.pop('type', 'editorial'),
                body=values.pop('body', 'A retained question.'),
                **{
                    'text_version_id': project['source_edition']['active_text_version_id'],
                    'translation_edition_id': edition_id,
                    'segment_id': 2,
                    **values,
                },
            ),
        ),
    )


def build(work, segment_id=2, **options):
    services, _, edition_id = work
    with services.workspace.repo.transaction() as db:
        return ReviewContext(services).build_in(
            db, services.workspace.edition(db, edition_id), segment_id, **options
        )


def entries(context, kind):
    return [item for item in context['items'] if item['kind'] == kind]


def test_shared_note_selection_keeps_secondary_replies_project_and_current_dispositions(context_work):
    services, project, eid = context_work
    first = note(
        context_work,
        'secondary',
        segment_id=1,
        additional_segments=[2],
        body='Initial cross-passage question.',
    )
    note(
        context_work,
        'reply',
        segment_id=1,
        parent_annotation_id='secondary',
        body='Evidence about the second attachment.',
    )
    note(
        context_work,
        'secondary',
        segment_id=1,
        additional_segments=[2],
        expected_revision=1,
        state='completed',
        body='Current cross-passage disposition.',
    )
    note(context_work, 'research', type='research')
    note(context_work, 'project-wide', segment_id=None, text_version_id=None, translation_edition_id=None)
    note(context_work, 'outside', segment_id=4)
    note(
        context_work, 'other-edition', translation_edition_id=project['editions'][1]['translation_edition_id']
    )
    context = build(context_work, neighbor_radius=0)
    notes = {item['content']['annotation_id']: item['content'] for item in entries(context, 'project_note')}
    assert set(notes) == {'secondary', 'reply', 'research', 'project-wide'}
    assert notes['secondary']['attachment'] == notes['reply']['attachment'] == 'secondary'
    assert notes['secondary']['body'] == 'Current cross-passage disposition.'
    assert notes['reply']['disposition']['thread_state'] == 'completed'
    assert notes['project-wide']['anchor_status'] == 'project'
    assert not any(item['source_first'] for item in entries(context, 'project_note'))
    outside = context['retrieval']['attachment_passages_outside_window']
    assert len(outside) == 1 and outside[0]['segment_id'] == 1
    assert outside[0]['available'] and not outside[0]['supplied'] and outside[0]['record_ref']
    assert context['retrieval']['all_attachment_passages_supplied'] is False
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.document(db, outside[0]['record_ref'])['source_text'] == 'བོད་ ཡིག།'
        assert (
            services.workspace.repo.document(db, first['anchor_ref'])['text_version_id']
            == project['source_edition']['active_text_version_id']
        )
        assert (
            services.workspace.repo.document(db, notes['secondary']['annotation_ref'])['annotation_revision']
            == 2
        )
        selected = services.workspace.segment(db, project['source_edition']['active_text_version_id'], 2)
        expected = services.annotations.review_notes(
            db,
            {
                'project_id': project['project']['project_id'],
                'text_version_id': selected.text_version_id,
                'translation_edition_id': eid,
                'segment_id': 2,
                'source_sha256': selected.source_sha256,
                'target_text': 'Current English.',
                'revision': 0,
                'draft_sequence': 1,
            },
        )
    assert {n['annotation_id'] for n in expected} == set(notes)


def test_reattached_thread_keeps_replies_with_historical_anchors(context_work):
    services, project, _ = context_work
    pid = project['project']['project_id']
    original = project['source_edition']
    root = note(context_work, 'root', body='These two lines form one unit.')
    reply = note(context_work, 'reply', parent_annotation_id='root', body='Evidence on the second line.')
    nested = note(context_work, 'nested', parent_annotation_id='reply', body='More evidence on that line.')
    note(context_work, 'unrelated', body='A separate question on the old second line.')

    draft = services.source_editing.open(
        original['source_edition_id'],
        SourceDraftOpen(operation_id='join-open', base_text_version_id=original['active_text_version_id']),
    )
    draft = services.source_editing.save(
        draft['source_draft_id'],
        SourceDraftSave(
            operation_id='join-save',
            client_id='fixture',
            expected_revision=draft['entity_version'],
            join_after=[1],
            reason='One syntactic unit',
        ),
    )
    joined = services.source_editing.finish(
        draft['source_draft_id'],
        SourceDraftAction(operation_id='join-finish', expected_revision=draft['entity_version']),
    )
    joined_version = joined['source_edition']['active_text_version_id']
    joined_edition = joined['editions'][0]['translation_edition_id']
    services.editorial.reattach(
        pid,
        root['annotation_id'],
        AnnotationReattach(
            operation_id='reattach-to-join',
            expected_revision=1,
            reason='The two lines are now one passage.',
            anchor=AnnotationInput(
                type='editorial',
                body=root['body'],
                text_version_id=joined_version,
                translation_edition_id=joined_edition,
                segment_id=1,
            ),
        ),
    )

    context = build((services, project, joined_edition), segment_id=1, neighbor_radius=0)
    notes = {item['content']['annotation_id']: item['content'] for item in entries(context, 'project_note')}
    assert set(notes) == {'root', 'reply', 'nested'}
    assert notes['root']['text_version_id'] == joined_version
    for saved in (reply, nested):
        retained = notes[saved['annotation_id']]
        for field in (
            'parent_annotation_id',
            'text_version_id',
            'translation_edition_id',
            'segment_id',
            'anchor_ref',
            'body',
        ):
            assert retained[field] == saved[field]
        assert (
            retained['thread_annotation_id'] == 'root'
            and retained['thread_ref'] == notes['root']['annotation_ref']
        )
        assert retained['anchor_status'] == 'unresolved' and retained['anchor_current'] is None
        assert set(retained['anchor_stale_reasons']) == {
            'source_version_changed',
            'translation_edition_changed',
        }
        assert retained['relevant_attachments'] == [
            {'segment_id': 1, 'relation': 'primary', 'via_annotation_id': 'root'}
        ]
    assert context['retrieval']['attachment_passages_outside_window'] == []
    assert not entries(
        build((services, project, joined_edition), segment_id=2, neighbor_radius=0), 'project_note'
    )


def test_context_pins_exact_drafts_full_glossary_neighbors_and_stale_anchor(context_work):
    services, project, eid = context_work
    note(context_work, 'target-note', anchor_side='target', draft_sequence=1)
    services.editor.save(
        eid,
        2,
        DraftSave(
            operation_id='same-text-new-sequence',
            client_id='fixture',
            expected_sequence=1,
            expected_parent_revision=0,
            text='Current English.',
        ),
    )
    glossary = [
        GlossaryEntry(
            entry_id='dharma',
            headword='ཆོས',
            preferred='Dharma',
            context='Use this row in the ritual sense.',
            definition='A complete retained definition.',
            rationale='A retained reason.',
            allowed=['dharma'],
            discouraged=['an invented synonym'],
            references=[
                Reference(title='Terminology source', locator='row 3', passage='Conditional wording.')
            ],
        ),
        GlossaryEntry(
            entry_id='outside-word', headword='UNRELATED', preferred='Still supply the whole governing row'
        ),
    ]
    services.policies.save(
        'context-policy',
        PolicyInput(
            name='Context policy',
            scope='project',
            scope_id=project['project']['project_id'],
            entries=glossary,
        ),
        'policy',
    )
    context = build(context_work)
    assert context == build(context_work)
    assert context['scope']['segment_ids'] == [1, 2, 3]
    assert [i['content']['source_text'] for i in entries(context, 'source_segment')] == [
        'བོད་ ཡིག།',
        'ཆོས།',
        'དགེ་བ།',
    ]
    targets = entries(context, 'current_target')
    target = next(item['content'] for item in targets if item['segment_id'] == 2)
    assert target['accepted_revision'] == 0 and target['draft_sequence'] == 2 and target['state'] == 'draft'
    assert target['text'] == 'Current English.' and target['current_record_ref']
    assert not any(item['source_first'] for item in targets)
    assert all(item['content']['state'] == 'missing' for item in entries(context, 'alignment'))
    rows = entries(context, 'governing_glossary')
    assert len(rows) == 2 and all(item['source_first'] for item in rows)
    row = next(item['content'] for item in rows if item['content']['entry_id'] == 'dharma')
    assert row['context'] == glossary[0].context and row['references'] == [
        glossary[0].references[0].model_dump()
    ]
    stale = entries(context, 'project_note')[0]['content']
    assert stale['anchor_status'] == 'unresolved' and stale['anchor_stale_reasons'] == [
        'draft_sequence_changed'
    ]
    with services.workspace.repo.connection() as db:
        for item in context['items']:
            assert services.workspace.repo.document(db, item['record_ref']) == item['content']
        assert services.workspace.repo.document(db, target['current_record_ref'])['sequence'] == 2
    assert context['retrieval']['items_truncated'] is False
    assert context['retrieval']['reference_status'] == 'available_not_consulted'


def test_context_changes_only_for_declared_note_scope_and_retains_old_snapshot(context_work):
    services, _, _ = context_work
    before = build(context_work, neighbor_radius=0)
    with services.workspace.repo.transaction() as db:
        retained = services.workspace.repo.artifact(db, before)
    note(context_work, 'unrelated', segment_id=4)
    assert build(context_work, neighbor_radius=0) == before
    note(context_work, 'new-relevant', type='research')
    after = build(context_work, neighbor_radius=0)
    assert digest(json_bytes(before)) != digest(json_bytes(after))
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.document(db, retained) == before


def test_retained_secondary_target_attachment_checks_its_primary_draft(context_work):
    services, project, eid = context_work
    # Ordinary note authoring restricts multiple attachments to source passages.
    # Older retained/imported evidence must nevertheless be read against its own
    # exact primary target, not falsely compared to the selected secondary target.
    with services.workspace.repo.transaction() as db:
        services.annotations.save_in(
            db,
            project['project']['project_id'],
            'legacy-target-secondary',
            AnnotationSave(
                operation_id='legacy-target-secondary',
                expected_revision=0,
                annotation=AnnotationInput(
                    type='editorial',
                    body='A retained cross-passage target note.',
                    text_version_id=project['source_edition']['active_text_version_id'],
                    translation_edition_id=eid,
                    segment_id=1,
                    anchor_side='target',
                    draft_sequence=1,
                ),
            ),
            notify=False,
            extra={'additional_segments': [2]},
        )
    context = build(context_work, neighbor_radius=0)
    retained = entries(context, 'project_note')[0]['content']
    assert retained['attachment'] == 'secondary' and retained['anchor_status'] == 'attached'
    assert retained['anchor_stale_reasons'] == []
    services.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='primary-target-change',
            client_id='fixture',
            expected_sequence=1,
            expected_parent_revision=0,
            text='Revised primary English.',
        ),
    )
    changed = entries(build(context_work, neighbor_radius=0), 'project_note')[0]['content']
    assert changed['anchor_status'] == 'unresolved'
    assert changed['anchor_stale_reasons'] == ['target_text_changed', 'draft_sequence_changed']
    services.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='another-primary-target-change',
            client_id='fixture',
            expected_sequence=2,
            expected_parent_revision=0,
            text='Another primary English.',
        ),
    )
    changed_again = entries(build(context_work, neighbor_radius=0), 'project_note')[0]['content']
    assert changed_again['anchor_stale_reasons'] == changed['anchor_stale_reasons']
    assert changed_again['anchor_current'] != changed['anchor_current']


def test_variant_bibliography_current_and_pinned_versions_are_distinct(context_work):
    services, project, _ = context_work
    pid = project['project']['project_id']
    ref = Reference(
        title='Parallel translation',
        author='Named comparison translator',
        locator='3a.2',
        passage='Original retained wording.',
    )
    services.editorial.save_reference(
        pid, 'bib', BibliographySave(operation_id='bib-1', expected_version=0, reference=ref)
    )
    services.editorial.save_witness(
        pid, 'witness', WitnessSave(operation_id='wit-1', expected_version=0, siglum='D', reference_id='bib')
    )
    saved = note(
        context_work,
        'variants',
        type='pedurma',
        reference_ids=['bib'],
        lemma='ཆོས',
        raw_apparatus='D: དགེ།',
        variants=[Variant(witness_id='witness', witness='D', reading='དགེ།', locator='3a.2')],
    )
    services.editorial.save_reference(
        pid,
        'bib',
        BibliographySave(
            operation_id='bib-2',
            expected_version=1,
            reference=ref.model_copy(update={'passage': 'Current revised bibliographic quotation.'}),
        ),
    )
    context = build(context_work, neighbor_radius=0)
    variant = entries(context, 'source_variant')[0]
    assert variant['source_first'] and variant['content']['variant']['reading'] == 'དགེ།'
    assert variant['content']['is_fixed_source_replacement'] is False
    bibliography = entries(context, 'bibliography')
    assert len(bibliography) == 2
    assert {entry['content']['is_current_revision'] for entry in bibliography} == {True, False}
    assert all(entry['content']['reference']['author'].startswith('Reference ') for entry in bibliography)
    with services.workspace.repo.connection() as db:
        pinned = services.workspace.repo.document(db, saved['reference_refs'][0])
        assert pinned['reference']['author'] == ref.author and pinned['reference']['passage'] == ref.passage


def test_research_uses_same_selector_and_enumerates_omitted_note_refs(context_work, monkeypatch):
    services, project, eid = context_work
    monkeypatch.setattr('kanava.research.NOTE_CONTEXT_LIMIT', 2)
    note(context_work, 'a-editorial', segment_id=1, additional_segments=[2])
    note(context_work, 'b-research', type='research')
    note(context_work, 'c-project', segment_id=None, text_version_id=None, translation_edition_id=None)
    request = ResearchInput(
        operation_id='bounded-research',
        action='find_examples',
        translation_edition_id=eid,
        segment_id=2,
        side='source',
        start=0,
        end=len('ཆོས།'),
        selected_text='ཆོས།',
        base_text_sha256=digest('ཆོས།'),
        expected_revision=0,
        expected_draft_sequence=1,
    )
    prepared = services.research.prepare(project['project']['project_id'], request)
    with services.workspace.repo.connection() as db:
        retained = services.workspace.repo.load(db, prepared['request_id'], ModelRequest)
        context = services.workspace.repo.document(db, retained.context_ref)
        assert context['schema_version'] == 2 and 'consulted_references' not in context
        notes = [item['content'] for item in context['supplied_references'] if item['kind'] == 'project_note']
        assert {n['annotation_id'] for n in notes} == {'a-editorial', 'b-research'}
        assert next(n for n in notes if n['annotation_id'] == 'a-editorial')['attachment'] == 'secondary'
        assert context['retrieval']['notes_matches'] == 3 and context['retrieval']['notes_supplied'] == 2
        assert context['retrieval']['notes_truncated'] is True
        omitted = context['retrieval']['notes_omitted']
        assert len(omitted) == 1 and not omitted[0]['content_supplied']
        assert services.workspace.repo.document(db, omitted[0]['record_ref'])['annotation_id'] == 'c-project'
    assert supplied_references({'consulted_references': [{'reference_id': 'legacy'}]}) == [
        {'reference_id': 'legacy'}
    ]
    assert services.research.detail(prepared['result_id'])['references'] == context['supplied_references']


def test_unavailable_optional_note_asset_is_explicit(context_work):
    services, project, eid = context_work
    with services.workspace.repo.transaction() as db:
        services.annotations.save_in(
            db,
            project['project']['project_id'],
            'missing-image',
            AnnotationSave(
                operation_id='missing-image',
                expected_revision=0,
                annotation=AnnotationInput(
                    type='research',
                    body='The cited scan is missing in this isolated fixture.',
                    text_version_id=project['source_edition']['active_text_version_id'],
                    translation_edition_id=eid,
                    segment_id=2,
                ),
            ),
            notify=False,
            extra={'assets': [{'path': 'scan.png', 'bytes_ref': '0' * 64, 'media_type': 'image/png'}]},
        )
    context = build(context_work, neighbor_radius=0)
    asset = entries(context, 'note_asset')[0]['content']
    assert not asset['image_available'] and asset['availability'] == 'unavailable'
    assert context['retrieval']['unavailable'] == [
        {'kind': 'image', 'bytes_ref': '0' * 64, 'path': 'scan.png', 'reason': 'retained_asset_unavailable'}
    ]


import test_completed_nontext as nontext_fixtures  # noqa: E402
import test_completed_packages as completed_fixtures  # noqa: E402

PNG = nontext_fixtures.PNG
mapped = nontext_fixtures.mapped
client = completed_fixtures.client
package = completed_fixtures.package


def test_imported_image_only_context_preserves_mapping_and_accessible_bytes(client, mapped):
    package_value, _ = mapped
    imported_work = completed_fixtures.imported(client, package_value)
    services = client.app.state.services
    with services.workspace.repo.transaction() as db:
        context = ReviewContext(services).build_in(db, imported_work['edition_id'], 1, neighbor_radius=0)
    source = entries(context, 'source_segment')[0]['content']
    assert source['source_text'] == '' and source['source_content']['kind'] == 'image'
    mapping = entries(context, 'imported_pair_mapping')[0]['content']
    assert mapping['mapping']['pair_id'] == 'EXTERNAL-000001' and mapping['historical_input']
    evidence = entries(context, 'imported_project_evidence')[0]
    assert evidence['content']['text'] == 'External reviewer evidence.'
    assert not evidence['source_first'] and not evidence['content']['current_review_or_approval']
    image = entries(context, 'source_image')[0]
    assert (
        image['source_first']
        and image['content']['image_available']
        and not image['content']['bytes_supplied']
    )
    assert client.get(image['content']['artifact_url']).content == PNG
    notes = entries(context, 'project_note')
    assert len(notes) == 2 and all(
        n['content']['disposition']['imported_disposition_is_historical'] for n in notes
    )
    assert not entries(context, 'imported_note_history')[0]['source_first']
    assert context['retrieval']['image_bytes_supplied'] is False
