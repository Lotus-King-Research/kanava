"""Library navigation searches literal metadata and current working text."""

import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import DraftSave, ProjectCreate
from kanava.desk import desk
from kanava.errors import KanavaError
from kanava.library import browse, page
from kanava.note_contracts import ThreadPost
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
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='library-edit',
            client_id='library-test',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Needle only in the working draft. Straße.',
        ),
    )
    assert browse(s, 'needle only')['total'] == 1
    assert browse(s, 'STRASSE')['total'] == 1
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='library-edit-next',
            client_id='library-test',
            expected_sequence=1,
            expected_parent_revision=1,
            text='Replacement working text.',
        ),
    )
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
    s.management.update_project(
        p['project_id'],
        ProjectManage(operation_id='archive', expected_version=1, title=p['title'], archived=True),
    )
    assert browse(s, 'Typography')['total'] == 0
    s.management.update_project(
        p['project_id'],
        ProjectManage(operation_id='restore', expected_version=2, title=p['title'], archived=False),
    )
    assert browse(s, 'Typography')['total'] == 1


@pytest.mark.parametrize('query', ['a\x00b', '\ud800', 'a' * 1001])
def test_invalid_library_queries_are_rejected(library, query):
    with pytest.raises(KanavaError):
        browse(library[0], query)


def test_library_http_is_read_only_and_enforces_local_boundary(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        assert client.get('/api/library').json() == {
            'entries': [],
            'total': 0,
            'next_offset': None,
            'counts': {'active': 0, 'archived': 0, 'all': 0},
            'open_notes': 0,
            'order': 'activity',
            'show': 'active',
        }
        assert client.get('/api/library?offset=-1').status_code == 422
        assert client.get('/api/library?order=attention').status_code == 422
        assert client.get('/api/library?show=deleted').status_code == 422
        assert client.get('/api/library', headers={'Origin': 'https://foreign.example'}).status_code == 403


def _projects(s, titles):
    return {
        title: s.projects.create(ProjectCreate(title=title, text='བོད།'), f'order-{title}')['project'][
            'project_id'
        ]
        for title in titles
    }


def test_library_orders_by_last_activity_title_or_open_notes(library):
    s, seeded = library
    ids = _projects(s, ['Beta', 'alpha', 'Gamma'])
    ids['Typography and editing fixture'] = seeded['project']['project_id']
    # Work on the seeded text is its latest activity, though its project record is the oldest.
    eid = seeded['editions'][0]['translation_edition_id']
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='order-edit',
            client_id='library-test',
            expected_sequence=0,
            expected_parent_revision=1,
            text='The latest work.',
        ),
    )
    order = lambda key: [p['title'] for p in browse(s, order=key)['entries']]  # noqa: E731
    assert order('activity')[0] == 'Typography and editing fixture'
    assert order('title') == ['alpha', 'Beta', 'Gamma', 'Typography and editing fixture']
    s.note_threads.post(
        ids['Gamma'],
        ThreadPost(
            operation_id='order-note',
            note_id='order-note',
            body='A question.',
            edition_id=desk(s, [ids['Gamma']])['projects'][ids['Gamma']]['editions'][0][
                'translation_edition_id'
            ],
        ),
    )
    assert order('notes')[0] == 'Gamma'
    assert browse(s, order='notes')['open_notes'] == 1
    # The order and the overview's last activity are one rule.
    overview = desk(s, list(ids.values()), overview=True)['projects']
    by_activity = sorted(
        overview.values(), key=lambda p: p['overview']['last_activity_at'] or '', reverse=True
    )
    assert [p['project_id'] for p in by_activity] == [
        p['project_id'] for p in browse(s, order='activity')['entries']
    ]


def test_library_shows_active_archived_or_all_with_counts(library):
    s, seeded = library
    ids = _projects(s, ['Kept', 'Shelved'])
    current = browse(s, 'Shelved')['entries'][0]
    s.management.update_project(
        ids['Shelved'],
        ProjectManage(
            operation_id='shelve', expected_version=current['entity_version'], title='Shelved', archived=True
        ),
    )
    active, archived, every = (browse(s, show=show) for show in ('active', 'archived', 'all'))
    assert {e['title'] for e in active['entries']} == {'Kept', 'Typography and editing fixture'}
    assert [e['title'] for e in archived['entries']] == ['Shelved'] and archived['entries'][0][
        'archived'
    ] is True
    assert len(every['entries']) == 3
    assert active['counts'] == archived['counts'] == every['counts'] == {'active': 2, 'archived': 1, 'all': 3}
    assert (active['total'], archived['total'], every['total']) == (2, 1, 3)
    # Counts follow the search.
    assert browse(s, 'shelved', show='archived')['counts'] == {'active': 0, 'archived': 1, 'all': 1}


def test_library_pages_several_libraries_in_one_order(tmp_path):
    own, other = Services(tmp_path / 'own'), Services(tmp_path / 'other')
    mine = _projects(own, ['Bravo', 'Delta'])
    theirs = _projects(other, ['Alpha', 'Charlie'])
    shared = {theirs['Alpha']: 'Teacher', theirs['Charlie']: 'Teacher'}
    titles = page([(own, None), (other, shared)], order='title')
    assert [e['title'] for e in titles['entries']] == ['Alpha', 'Bravo', 'Charlie', 'Delta']
    assert titles['entries'][0]['shared_by'] == 'Teacher' and 'shared_by' not in titles['entries'][1]
    assert titles['counts'] == {'active': 4, 'archived': 0, 'all': 4}
    second = page([(own, None), (other, shared)], offset=2, limit=2, order='title')
    assert [e['title'] for e in second['entries']] == ['Charlie', 'Delta'] and second['next_offset'] is None
    newest = own.projects.create(ProjectCreate(title='Echo', text='བོད།'), 'order-echo')['project'][
        'project_id'
    ]
    assert page([(own, None), (other, shared)], order='activity')['entries'][0]['project_id'] == newest
    assert set(mine) == {'Bravo', 'Delta'}


def test_library_rejects_unknown_order_or_show(library):
    s, _ = library
    for bad in ({'order': 'attention'}, {'show': 'deleted'}):
        with pytest.raises(KanavaError):
            browse(s, **bad)
