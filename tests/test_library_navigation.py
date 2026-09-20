"""Library navigation searches literal metadata and current working text."""
import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import DraftSave, ProjectCreate
from kanava.errors import KanavaError
from kanava.library import browse
from scripts.serve_test import seed


@pytest.fixture
def library(tmp_path):
    services = Services(tmp_path / 'library')
    project = seed(services)
    return services, project


def test_library_metadata_and_current_text_are_searchable(library):
    s, project = library
    pid = project['project']['project_id']
    for query in ['TYPOGRAPHY', 'Browser acceptance', 'བོད་', 'tIbEtAn TeXt.']:
        assert [p['project_id'] for p in browse(s, query)['entries']] == [pid]
    assert browse(s, '[not a regex].*')['entries'] == []
    eid = project['editions'][0]['translation_edition_id']
    s.editor.save(eid, 1, DraftSave(operation_id='library-edit', client_id='library-test',
        expected_sequence=0, expected_parent_revision=1, text='Needle only in the working draft. Straße.'))
    assert browse(s, 'needle only')['total'] == 1
    assert browse(s, 'STRASSE')['total'] == 1
    s.editor.save(eid, 1, DraftSave(operation_id='library-edit-next', client_id='library-test',
        expected_sequence=1, expected_parent_revision=1, text='Replacement working text.'))
    assert browse(s, 'needle only')['total'] == 0
    assert browse(s, 'replacement')['total'] == 1


def test_library_pages_without_hiding_older_texts_and_archive_restore(library):
    s, project = library
    for i in range(5):
        s.projects.create(ProjectCreate(title=f'Additional {i}', text='བོད།'), f'new-{i}')
    pages = [browse(s, offset=offset, limit=2) for offset in [0, 2, 4]]
    assert all(p['total'] == 6 for p in pages)
    assert len({p['project_id'] for page in pages for p in page['entries']}) == 6
    assert pages[-1]['next_offset'] is None
    p = project['project']
    s.management.update_project(p['project_id'], ProjectManage(operation_id='archive', expected_version=1, title=p['title'], archived=True))
    assert browse(s, 'Typography')['total'] == 0
    s.management.update_project(p['project_id'], ProjectManage(operation_id='restore', expected_version=2, title=p['title'], archived=False))
    assert browse(s, 'Typography')['total'] == 1


@pytest.mark.parametrize('query', ['a\x00b', '\ud800', 'a' * 1001])
def test_invalid_library_queries_are_rejected(library, query):
    with pytest.raises(KanavaError):
        browse(library[0], query)


def test_library_http_is_read_only_and_enforces_local_boundary(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        assert client.get('/api/library').json() == {'entries': [], 'total': 0, 'next_offset': None}
        assert client.get('/api/library?offset=-1').status_code == 422
        assert client.get('/api/library', headers={'Origin': 'https://foreign.example'}).status_code == 403
