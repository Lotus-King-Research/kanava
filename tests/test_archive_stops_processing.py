"""Archiving stops translation work: nothing new is written to, or reviewed in, archived work (#118)."""

import pytest
from conftest import response_for, retain_execution, two_translations
from test_pipeline import FixtureCli

from kanava.api import Services
from kanava.completion_contracts import EditionUpdate, ProjectManage
from kanava.contracts import ProjectCreate, SegmentProposal, SourceEdition, TranslationIssue
from kanava.storage import identity


def make_library(path, **settings):
    s = Services(path / 'library')
    with two_translations():
        created = s.projects.create(
            ProjectCreate(title='Archive fixture', text='བོད་ ཡིག།\n\nབོད་ ཡིག།', word_matching=True, **settings),
            'archive-import',
        )
    fixture = FixtureCli(s)
    s.pipeline.cli = fixture
    return s, created, fixture


@pytest.fixture
def library(tmp_path):
    return make_library(tmp_path)


def archive_project(s, project_id, archived=True):
    with s.workspace.repo.connection() as db:
        project, version = s.workspace.repo.entity(db, project_id, kind='project')
    s.management.update_project(
        project_id,
        ProjectManage(
            operation_id=f'archive-{archived}',
            expected_version=version,
            title=project['title'],
            archived=archived,
        ),
    )


def archive_edition(s, edition_id):
    with s.workspace.repo.connection() as db:
        edition, version = s.workspace.repo.entity(db, edition_id, kind='translation_edition')
    s.management.update_edition(
        edition_id,
        EditionUpdate(
            operation_id='archive-' + edition_id,
            expected_version=version,
            name=edition['name'],
            archived=True,
        ),
    )


def archive_source(s, source_id):
    with s.workspace.repo.transaction() as db:
        source, version = s.workspace.repo.entity(db, source_id, SourceEdition, 'source_edition')
        source.archived = True
        s.workspace.repo.put_entity(db, source_id, 'source_edition', source, version, source.project_id)


def written(s, edition_id):
    with s.workspace.repo.connection() as db:
        heads = db.execute('SELECT count(*) FROM heads WHERE edition_id=?', (edition_id,)).fetchone()[0]
        # Reviews of any revision of the edition, so an edition with text but no review still counts zero.
        reviews = db.execute(
            "SELECT count(*) FROM events e JOIN revisions v ON e.entity_id=v.id "
            "WHERE v.edition_id=? AND e.kind='review.created'",
            (edition_id,),
        ).fetchone()[0]
        proposals = db.execute(
            'SELECT count(*) FROM proposal_state WHERE edition_id=?', (edition_id,)
        ).fetchone()[0]
    return heads, reviews, proposals


def test_archiving_the_project_during_a_model_call_stops_its_writes_until_restored(library):
    s, created, fixture = library
    pid, job_id = created['project']['project_id'], created['job_id']
    editions = [e['translation_edition_id'] for e in created['editions']]
    fixture.during_call = lambda operation: (
        archive_project(s, pid) if operation == 'translation' and len(fixture.calls) == 2 else None
    )
    assert s.pipeline.run_next()
    job = s.pipeline.detail(job_id)['job']
    assert job['state'] == 'blocked' and 'PROJECT_ARCHIVED' in job['error']
    assert all(written(s, eid) == (0, 0, 0) for eid in editions)
    # Restoring the project and resuming accepts the retained generation, and the run finishes.
    fixture.during_call = None
    archive_project(s, pid, archived=False)
    s.pipeline.control(job_id, 'resume')
    assert s.pipeline.run_next()
    assert s.pipeline.detail(job_id)['job']['state'] == 'completed'
    assert all(written(s, eid)[0] == 2 for eid in editions)
    # The first passage's retained generation was accepted; only the second passage needed a model call.
    assert [operation for operation, _ in fixture.calls].count('translation') == 2


def test_an_edition_archived_before_processing_is_neither_translated_nor_reviewed(library):
    s, created, fixture = library
    archived, active = [e['translation_edition_id'] for e in created['editions']]
    archive_edition(s, archived)
    assert s.pipeline.run_next()
    assert s.pipeline.detail(created['job_id'])['job']['state'] == 'completed'
    assert written(s, archived) == (0, 0, 0)
    heads, reviews, _ = written(s, active)
    assert heads == 2 and reviews == 2
    translation_targets = [
        [t['translation_edition_id'] for t in prompt['request']['edition_targets']]
        for operation, prompt in fixture.calls
        if operation == 'translation'
    ]
    assert translation_targets and all(targets == [active] for targets in translation_targets)


def test_an_edition_archived_during_its_model_call_receives_nothing(library):
    (
        """The generation in flight never reaches the archived edition; its sibling keeps it as proposals, """
        "never a partial commit."
    )
    s, created, fixture = library
    archived, active = [e['translation_edition_id'] for e in created['editions']]
    calls = []

    def archive_once(operation):
        if operation == 'translation' and not calls:
            calls.append(operation)
            archive_edition(s, archived)

    fixture.during_call = archive_once
    assert s.pipeline.run_next()
    assert written(s, archived) == (0, 0, 0)
    # The passage in flight waits as a proposal for the active edition; the next one is translated for it
    # alone.
    first, second = s.editor.state(active, 1), s.editor.state(active, 2)
    assert first['head'] is None and [p['state'] for p in first['proposals']] == ['pending']
    assert first['proposals'][0]['new_text']
    assert second['head'] is not None


def test_an_edition_archived_during_its_review_receives_no_review(library):
    s, created, fixture = library
    archived, active = [e['translation_edition_id'] for e in created['editions']]
    reviews = []

    def archive_on_first_review(operation):
        if operation == 'review' and not reviews:
            reviews.append(operation)
            archive_edition(s, archived)

    fixture.during_call = archive_on_first_review
    assert s.pipeline.run_next()
    assert s.pipeline.detail(created['job_id'])['job']['state'] == 'completed'
    # Translation and review overlap, so it keeps the passages translated before it was archived (one or
    # both), but no review or new proposal reaches it. Every accepted revision of its sibling is reviewed.
    heads, reviews, proposals = written(s, archived)
    assert heads in (1, 2) and (reviews, proposals) == (0, 0)
    heads, reviews, _ = written(s, active)
    assert heads >= 1 and reviews == heads


def test_a_source_archived_during_a_review_blocks_the_run_instead_of_completing_it(library):
    s, created, fixture = library
    source_id = created['source_edition']['source_edition_id']

    def archive_on_last_review(operation):
        # The last review is the run's last guarded write, so nothing after it could block the run instead.
        if operation == 'review' and [name for name, _ in fixture.calls].count('review') == 4:
            fixture.during_call = None
            archive_source(s, source_id)

    fixture.during_call = archive_on_last_review
    assert s.pipeline.run_next()
    job = s.pipeline.detail(created['job_id'])['job']
    assert job['state'] == 'blocked' and 'EDITION_ARCHIVED' in job['error']
    assert sum(written(s, e['translation_edition_id'])[1] for e in created['editions']) == 3


def test_an_archived_editions_discarded_output_is_not_judged(library):
    """An invalid output for an edition archived mid-call cannot reject its active sibling's proposal."""
    s, created, fixture = library
    archived, active = [e['translation_edition_id'] for e in created['editions']]
    calls = []

    def archive_once(operation):
        if operation == 'translation' and not calls:
            calls.append(operation)
            archive_edition(s, archived)

    def break_archived(operation, value):
        if operation == 'translation':
            for output in value.outputs:
                if output.translation_edition_id == archived:
                    output.translation_issues = [
                        TranslationIssue(
                            code='ambiguous_reading', note='Broken reference.', source_token_ids=[999]
                        )
                    ]
        return value

    fixture.during_call, fixture.transform_result = archive_once, break_archived
    assert s.pipeline.run_next()
    assert written(s, archived) == (0, 0, 0)
    first = s.editor.state(active, 1)
    assert first['head'] is None and [p['state'] for p in first['proposals']] == ['pending']


def translate_first_by_hand(s, created, edition_id, group_id=None):
    """Fill one edition's first passage outside the run, so the run asks only its sibling for that passage."""
    version = created['source_edition']['active_text_version_id']
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {'actor': 'test fixture'})
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text='བོད་ ཡིག།',
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
                group_id=group_id,
            )
        ]
        * 2,
        ref,
    )
    s.projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], ref)
    request = s.translations.prepare([edition_id], 1, identity())
    response = response_for(request)
    s.translations.commit(request.request_id, retain_execution(s.workspace, request, response), response)


@pytest.mark.parametrize('grouped', [False, True], ids=['passage', 'group'])
def test_an_edition_archived_as_a_passages_only_target_never_stops_its_siblings(tmp_path, grouped):
    """Archived mid-call while it is the only edition a passage was requested for, it receives nothing, and
    the run still translates and reviews its active sibling's remaining passages."""
    s, created, fixture = make_library(tmp_path)
    archived, active = [e['translation_edition_id'] for e in created['editions']]
    translate_first_by_hand(s, created, active, '1' if grouped else None)
    calls = []

    def archive_once(operation):
        if operation == 'translation' and not calls:
            calls.append(operation)
            archive_edition(s, archived)

    fixture.during_call = archive_once
    assert s.pipeline.run_next()
    job = s.pipeline.detail(created['job_id'])['job']
    assert job['state'] == 'completed', job.get('error')
    assert written(s, archived) == (0, 0, 0)
    first, second = s.editor.state(active, 1), s.editor.state(active, 2)
    assert first['head'] is not None
    if grouped:
        # One generation served both passages of the group; its second passage was requested for both
        # editions, so the active edition keeps that share as a proposal, never a partial commit.
        assert second['head'] is None and [p['state'] for p in second['proposals']] == ['pending']
    else:
        # The second passage was requested after the archive, for the active edition alone.
        assert second['head'] is not None
        assert written(s, active)[:2] == (2, 2)


def test_a_source_archived_with_a_passages_only_target_still_blocks_the_run(library):
    s, created, fixture = library
    archived, active = [e['translation_edition_id'] for e in created['editions']]
    translate_first_by_hand(s, created, active)

    def archive_both(operation):
        if operation == 'translation':
            fixture.during_call = None
            archive_edition(s, archived)
            archive_source(s, created['source_edition']['source_edition_id'])

    fixture.during_call = archive_both
    assert s.pipeline.run_next()
    job = s.pipeline.detail(created['job_id'])['job']
    assert job['state'] == 'blocked' and 'source edition was archived' in job['error']
    assert written(s, archived) == (0, 0, 0) and s.editor.state(active, 2)['head'] is None
