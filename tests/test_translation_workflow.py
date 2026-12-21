"""Readiness is machine completion with visible findings, never human approval."""

import pytest
from fastapi.testclient import TestClient

from kanava import translation_workflow
from kanava.api import Services, create_app
from kanava.contracts import (
    DraftSave,
    EditionCreate,
    GlossaryEntry,
    PolicyInput,
    ProjectCreate,
    SegmentProposal,
)
from kanava.pipeline import Pipeline
from kanava.storage import identity
from kanava.translation_workflow import status
from tests.test_pipeline import FixtureCli


@pytest.fixture
def workflow(tmp_path):
    services = Services(tmp_path)
    fixture = FixtureCli(services)
    fixture.review_outcome = 'uncertain'
    pipeline = Pipeline(services, fixture)
    project = services.projects.create(
        ProjectCreate(title='Workflow fixture', text='བོད་ ཡིག།\n\nབོད་ ཡིག།'), 'import'
    )
    return services, pipeline, fixture, project


def test_large_workflow_status_reuses_the_report_until_another_client_writes(tmp_path, monkeypatch):
    app = create_app(tmp_path, enable_workers=False)
    services = app.state.services
    count, passage = 20_000, 'ཆོས།'
    project = services.projects.create(
        ProjectCreate(title='Long workflow', text='\n\n'.join([passage] * count), auto_process=False),
        'import-long',
    )
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    version_id = project['source_edition']['active_text_version_id']
    proposal = SegmentProposal(
        text=passage,
        type='prose',
        formatting='body',
        list_item_id=None,
        boundary_uncertain=False,
        boundary_reason=None,
    )
    services.projects.segment(version_id, [proposal] * count, services.workspace.segmentation_ref)
    scans = 0

    def counted(*args, **kwargs):
        nonlocal scans
        scans += 1
        return status(*args, **kwargs)

    monkeypatch.setattr(translation_workflow, 'status', counted)
    path = f'/api/projects/{pid}/translation-workflow'
    with TestClient(app, base_url='http://localhost') as reader:
        initial = reader.get(path).raise_for_status()
        assert initial.json() == status(services, pid)
        assert initial.json()['total_segments'] == count
        assert any(b.get('segment_ids') == list(range(1, count + 1)) for b in initial.json()['blockers'])
        for _ in range(3):
            assert reader.get(path).raise_for_status().content == initial.content
        assert scans == 1

        with TestClient(
            create_app(tmp_path, enable_workers=False),
            base_url='http://localhost',
            headers={'x-kanava-client': 'browser-client'},
        ) as writer:
            writer.put(
                f'/api/editions/{eid}/segments/1/draft',
                json={
                    'operation_id': 'draft-long',
                    'client_id': 'browser-client',
                    'expected_sequence': 0,
                    'expected_parent_revision': 0,
                    'text': 'A working translation.',
                },
            ).raise_for_status()
        updated = reader.get(path).raise_for_status().json()
        assert updated == status(services, pid)
        assert updated['editions'][0]['uncommitted_drafts'] == 1 and scans == 2


@pytest.mark.parametrize('outcome', ['pass', 'uncertain'])
def test_completion_requires_all_passages_but_not_human_ready(workflow, monkeypatch, outcome):
    services, pipeline, fixture, project = workflow
    fixture.review_outcome = outcome
    project_id = project['project']['project_id']
    initial = status(services, project_id)
    assert initial['state'] == 'processing'
    assert not initial['ready_for_review']
    assert any(b['code'] == 'MANIFEST_MISSING' for b in initial['blockers'])
    assert pipeline.run_next()
    calls = len(fixture.calls)
    policy_reads = 0
    original = services.policies.effective

    def counted(*args, **kwargs):
        nonlocal policy_reads
        policy_reads += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(services.policies, 'effective', counted)
    with services.workspace.repo.connection() as db:
        before = db.execute('SELECT count(*) FROM records').fetchone()[0]
    complete = status(services, project_id)
    assert complete['state'] == 'ready_for_review'
    assert complete['ready_for_review'] and complete['blockers'] == []
    assert policy_reads == len(project['editions'])
    assert len(fixture.calls) == calls
    for edition in complete['editions']:
        assert (
            edition['total']
            == edition['translated']
            == edition['reviewed']
            == edition['structurally_valid']
            == edition['phonetics']
            == 2
        )
        assert edition['review_outcomes'] == {outcome: 2}
        assert edition['review_findings'] == 2
        assert edition['ready_for_review']
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM records').fetchone()[0] == before


def test_partial_work_and_retry(workflow):
    services, pipeline, fixture, project = workflow
    translations = 0

    def stop_after_first(operation):
        nonlocal translations
        if operation == 'translation':
            translations += 1
            if translations == 2:
                fixture.fail_operation = 'translation'

    fixture.during_call = stop_after_first
    assert pipeline.run_next()
    partial = status(services, project['project']['project_id'])
    assert partial['state'] == 'blocked' and not partial['ready_for_review']
    assert all(e['translated'] == e['reviewed'] == 1 and e['total'] == 2 for e in partial['editions'])
    assert any(b['code'] == 'TRANSLATION_MISSING' and b['segment_ids'] == [2] for b in partial['blockers'])
    fixture.fail_operation = fixture.during_call = None
    pipeline.control(project['job_id'], 'retry')
    assert pipeline.run_next()
    assert status(services, project['project']['project_id'])['ready_for_review']


def instruct(services, project_id, revision=0, *, term=False):
    """Save the project's instructions: guideline wording, and with term a glossary entry for a term of every
    passage's Tibetan. Only the entry puts reviews out of date, and its save reviews those passages again."""
    services.policies.save(
        'instructions',
        PolicyInput(
            name='Instructions',
            scope='project',
            scope_id=project_id,
            expected_revision=revision,
            guidelines={'style': 'Use concise English.'},
            entries=[GlossaryEntry(entry_id='term', headword='བོད་', preferred='Tibet')] if term else [],
        ),
        identity(),
    )


def test_policy_change_requires_current_review_and_recovers(workflow):
    services, pipeline, _, project = workflow
    assert pipeline.run_next()
    project_id = project['project']['project_id']
    # Reworded guidelines leave every review current and the project ready for review.
    instruct(services, project_id)
    assert status(services, project_id)['ready_for_review']
    # A changed glossary term puts the reviews of its passages out of date, and its save reviews them again.
    instruct(services, project_id, 1, term=True)
    changed = status(services, project_id)
    assert changed['state'] == 'processing' and not changed['ready_for_review']
    assert all(e['reviewed'] == 0 for e in changed['editions'])
    assert any(b['code'] == 'AI_REVIEW_MISSING_OR_STALE' for b in changed['blockers'])
    for _ in range(2):
        assert pipeline.run_next()
    assert status(services, project_id)['ready_for_review']


def test_missing_review_and_differing_draft_are_incomplete(workflow):
    services, pipeline, fixture, project = workflow
    fixture.fail_operation = 'review'
    assert pipeline.run_next()
    pipeline.control(project['job_id'], 'cancel')
    eid = project['editions'][0]['translation_edition_id']
    report = status(services, project['project']['project_id'])
    assert report['state'] == 'incomplete'
    assert all(e['translated'] == 2 and e['reviewed'] == 0 for e in report['editions'])
    assert any(
        b['code'] == 'AI_REVIEW_MISSING_OR_STALE' and b['segment_ids'] == [1, 2] for b in report['blockers']
    )
    services.editor.on_saved = None
    services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='edit',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Changed text.',
            alignment=None,
        ),
    )
    report = status(services, project['project']['project_id'])
    assert not report['ready_for_review']
    assert any(b['code'] == 'DRAFT_UNCOMMITTED' and b['segment_ids'] == [1] for b in report['blockers'])


def test_missing_phonetics_blocks_completion(workflow):
    services, pipeline, _, project = workflow
    assert pipeline.run_next()
    version_id = project['source_edition']['active_text_version_id']
    with services.workspace.repo.transaction() as db:
        db.execute("DELETE FROM settings WHERE scope=? AND key='phonetic:1'", (version_id,))
    report = status(services, project['project']['project_id'])
    assert not report['ready_for_review']
    assert all(e['phonetics'] == 1 for e in report['editions'])
    assert any(
        b['code'] == 'PHONETICS_MISSING_OR_STALE' and b['segment_ids'] == [1] for b in report['blockers']
    )


def test_only_current_source_and_active_editions_count(workflow):
    from kanava.completion_contracts import EditionUpdate

    services, pipeline, _, project = workflow
    readable = project['editions'][0]
    extra = services.projects.add_edition(
        project['project']['project_id'],
        EditionCreate(
            name='Another reading',
            source_edition_id=readable['source_edition_id'],
            text_version_id=readable['text_version_id'],
        ),
        'extra-edition',
    )
    assert pipeline.run_next()
    assert pipeline.run_next()
    eid = extra['edition']['translation_edition_id']
    services.management.update_edition(
        eid,
        EditionUpdate(name='Archived translation', archived=True, expected_version=1, operation_id='archive'),
    )
    report = status(services, project['project']['project_id'])
    assert report['ready_for_review'] and len(report['editions']) == 1
    child = services.projects.derive_source(
        project['source_edition']['source_edition_id'],
        'བོད་ ཡིག།',
        'Corrected source',
        'New source edition',
        1,
        'derive',
    )
    report = status(services, project['project']['project_id'])
    assert not report['ready_for_review']
    assert report['text_version_id'] == child['source_edition']['active_text_version_id']
    assert {e['translation_edition_id'] for e in report['editions']} == {
        e['translation_edition_id'] for e in child['editions']
    }
    assert {j['job_id'] for j in report['jobs']} == {child['job_id']}
    assert pipeline.run_next()
    assert status(services, project['project']['project_id'])['ready_for_review']


def test_material_defects_require_revision_after_complete_machine_coverage(workflow):
    services, pipeline, fixture, project = workflow
    fixture.review_outcome = 'changes_requested'
    assert pipeline.run_next()
    project_id = project['project']['project_id']
    report = status(services, project_id)
    assert report['state'] == 'revision_required' and not report['ready_for_review']
    for edition in report['editions']:
        assert edition['total'] == edition['translated'] == edition['reviewed'] == 2
        assert edition['review_outcomes'] == {'changes_requested': 2}
        assert not edition['ready_for_review']
    assert len(report['blockers']) == 1
    assert all(
        item['code'] == 'AI_REVISION_REQUIRED' and item['segment_ids'] == [1, 2]
        for item in report['blockers']
    )
    # Work in progress and blocked execution remain distinct from a completed review requiring revision.
    with services.workspace.repo.transaction() as db:
        job_id = services.projects.enqueue_processing_in(
            db,
            project_id,
            project['source_edition']['source_edition_id'],
            [edition['translation_edition_id'] for edition in project['editions']],
        )
    assert status(services, project_id)['state'] == 'processing'
    pipeline.control(job_id, 'pause')
    assert status(services, project_id)['state'] == 'blocked'
    pipeline.control(job_id, 'cancel')
    assert status(services, project_id)['state'] == 'revision_required'


def test_only_the_current_attributed_review_requires_revision(workflow):
    services, pipeline, fixture, project = workflow
    fixture.review_outcome = 'changes_requested'
    assert pipeline.run_next()
    project_id = project['project']['project_id']
    instruct(services, project_id, term=True)
    stale = status(services, project_id)
    assert stale['state'] == 'processing'
    assert any(item['code'] == 'AI_REVIEW_MISSING_OR_STALE' for item in stale['blockers'])
    assert not any(item['code'] == 'AI_REVISION_REQUIRED' for item in stale['blockers'])
    fixture.review_outcome = 'uncertain'
    for _ in range(2):
        assert pipeline.run_next()
    current = status(services, project_id)
    assert current['ready_for_review'] and current['state'] == 'ready_for_review'
    assert all(
        edition['review_outcomes'] == {'uncertain': 2} and edition['review_findings'] == 2
        for edition in current['editions']
    )
