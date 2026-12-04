"""Archiving stops translation work: nothing new is written to, or reviewed in, archived work (#118)."""
import pytest
from test_pipeline import FixtureCli

from kanava.api import Services
from kanava.completion_contracts import EditionUpdate, ProjectManage
from kanava.contracts import ProjectCreate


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
        reviews = db.execute("SELECT count(*) FROM events e JOIN heads h ON e.entity_id=h.record_id "
                             "WHERE h.edition_id=? AND e.kind='review.created'", (edition_id,)).fetchone()[0]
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
