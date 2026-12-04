"""Archiving stops translation work: nothing new is written to, or reviewed in, archived work (#118)."""
import pytest
from test_pipeline import FixtureCli

from kanava.api import Services
from kanava.completion_contracts import EditionUpdate, ProjectManage
from kanava.contracts import ProjectCreate, SourceEdition


@pytest.fixture
def library(tmp_path):
    s = Services(tmp_path / 'library')
    created = s.projects.create(ProjectCreate(title='Archive fixture', text='བོད་ ཡིག།\n\nབོད་ ཡིག།', include_word_translation=True),
                                'archive-import')
    fixture = FixtureCli(s)
    s.pipeline.cli = fixture
    return s, created, fixture


def archive_project(s, project_id, archived=True):
    with s.workspace.repo.connection() as db:
        project, version = s.workspace.repo.entity(db, project_id, kind='project')
    s.management.update_project(project_id, ProjectManage(operation_id=f'archive-{archived}', expected_version=version,
                                                          title=project['title'], archived=archived))


def archive_edition(s, edition_id):
    with s.workspace.repo.connection() as db:
        edition, version = s.workspace.repo.entity(db, edition_id, kind='translation_edition')
    s.management.update_edition(edition_id, EditionUpdate(operation_id='archive-' + edition_id, expected_version=version,
                                                          name=edition['name'], archived=True))


def written(s, edition_id):
    with s.workspace.repo.connection() as db:
        heads = db.execute('SELECT count(*) FROM heads WHERE edition_id=?', (edition_id,)).fetchone()[0]
        # Reviews of any revision of the edition, so an edition with text but no review still counts zero.
        reviews = db.execute("SELECT count(*) FROM events e JOIN revisions v ON e.entity_id=v.id "
                             "WHERE v.edition_id=? AND e.kind='review.created'", (edition_id,)).fetchone()[0]
        proposals = db.execute('SELECT count(*) FROM proposal_state WHERE edition_id=?', (edition_id,)).fetchone()[0]
    return heads, reviews, proposals


def test_archiving_the_project_during_a_model_call_stops_its_writes_until_restored(library):
    s, created, fixture = library
    pid, job_id = created['project']['project_id'], created['job_id']
    editions = [e['translation_edition_id'] for e in created['editions']]
    fixture.during_call = lambda operation: archive_project(s, pid) if operation == 'translation' and len(fixture.calls) == 2 else None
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
    translation_targets = [[t['translation_edition_id'] for t in prompt['request']['edition_targets']]
                           for operation, prompt in fixture.calls if operation == 'translation']
    assert translation_targets and all(targets == [active] for targets in translation_targets)


def test_an_edition_archived_during_its_model_call_receives_nothing(library):
    """The generation in flight never reaches the archived edition; its sibling keeps it as proposals, never a partial commit."""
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
    # The passage in flight waits as a proposal for the active edition; the next one is translated for it alone.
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

    def archive_source(operation):
        # The last review is the run's last guarded write, so nothing after it could block the run instead.
        if operation == 'review' and [name for name, _ in fixture.calls].count('review') == 4:
            fixture.during_call = None
            with s.workspace.repo.transaction() as db:
                source, version = s.workspace.repo.entity(db, source_id, SourceEdition, 'source_edition')
                source.archived = True
                s.workspace.repo.put_entity(db, source_id, 'source_edition', source, version, source.project_id)

    fixture.during_call = archive_source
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
                    output.translation_issues = [{'code': 'ambiguous_reading', 'note': 'Broken reference.', 'source_token_ids': [999]}]
        return value

    fixture.during_call, fixture.transform_result = archive_once, break_archived
    assert s.pipeline.run_next()
    assert written(s, archived) == (0, 0, 0)
    first = s.editor.state(active, 1)
    assert first['head'] is None and [p['state'] for p in first['proposals']] == ['pending']
