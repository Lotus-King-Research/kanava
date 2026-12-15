import json
import sqlite3
import time

from fastapi.testclient import TestClient

from kanava import library
from kanava.api import create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import SegmentProposal
from kanava.file_backups import export_library, restore_library
from kanava.hosted import COOKIE, create_hosted_app
from tests import test_hosted as protocol
from tests.test_golden_edition import payload as golden_payload
from tests.test_hosted import ORIGIN, login

hosted = protocol.hosted
USER = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}


def create(client, title, source='ཆོས།'):
    response = client.post(
        '/api/projects',
        headers={**USER, 'X-Operation-Id': title},
        json={'title': title, 'text': source, 'auto_process': False},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    return (
        data['project']['project_id'],
        data['editions'][0]['translation_edition_id'],
        data['source_edition']['active_text_version_id'],
    )


def segment(services, version, text):
    with services.workspace.repo.transaction() as db:
        ref = services.workspace.repo.artifact(db, {'actor': 'test fixture'})
    services.projects.segment(
        version,
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )


def test_shared_project_retains_one_working_copy_and_revokes_access(hosted):
    app, owner, first, second = hosted
    login(owner)
    project, edition, version = create(owner, 'Shared translation')
    private, private_edition, private_version = create(owner, 'Private translation', 'བོད།')
    services = app.state.libraries[first, 'library'].state.services
    segment(services, version, 'ཆོས།')
    segment(services, private_version, 'བོད།')
    path = f'/api/projects/{project}'
    passage = f'/api/editions/{edition}/segments/1'
    access = path + '/access'
    editor = TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(second, 'session')})
    own_project, _, _ = create(editor, 'Editor project', 'ཡིག།')
    assert editor.get(path).status_code == 404
    assert editor.get(path + '/ready').status_code == 404
    assert editor.get(passage).status_code == 404
    assert owner.put(access, headers=USER, json={'username': 'unknown'}).status_code == 404
    for _ in range(2):
        granted = owner.put(access, headers=USER, json={'username': ' SECOND '})
        assert granted.status_code == 200, granted.text
    assert owner.get(access).json() == {
        'owner': 'first',
        'editors': [{'id': second, 'username': 'second', 'enabled': 1}],
    }
    for method, url, kwargs in [
        ('GET', access, {}),
        ('PUT', access, {'json': {'username': 'second'}}),
        ('DELETE', f'{access}/{second}', {}),
    ]:
        refused = editor.request(method, url, headers=USER, **kwargs)
        assert refused.status_code == 403 and refused.json()['code'] == 'PROJECT_OWNER_REQUIRED'
    assert editor.get(path).json()['shared_by'] == 'first'
    assert editor.get(path + '/ready').json()['state'] == 'manual'
    assert {item['project_id'] for item in editor.get('/api/projects').json()} == {project, own_project}
    assert {item['project_id'] for item in owner.get('/api/projects').json()} == {project, private}
    page = editor.get('/api/library?limit=1').json()
    assert page['total'] == 2 and page['next_offset'] == 1
    assert editor.get('/api/library?limit=1&offset=1').json()['entries'][0]['project_id'] == project
    assert editor.get('/api/library', params={'query': 'ཆོས'}).json()['entries'][0]['project_id'] == project
    assert editor.get('/api/library', params={'query': 'བོད'}).json()['total'] == 0
    desk = editor.get(
        '/api/library/desk', params={'ids': f'{project},{own_project},{private}', 'overview': True}
    )
    assert set(desk.json()['projects']) == {project, own_project}
    assert editor.get(f'/api/sources/{version}').json()['version']['text_version_id'] == version
    assert editor.get(f'/api/sources/{private_version}').status_code == 404
    assert editor.get(f'/api/editions/{private_edition}/segments/1').status_code == 404
    appearance = editor.get('/api/appearance/context', params={'project_id': project}).json()
    assert appearance['library_id'] == editor.get('/api/appearance/context').json()['library_id']
    assert appearance['project_id'] == project
    assert editor.get('/api/appearance/context', params={'project_id': private}).status_code == 404
    settings = {
        'project_id': project,
        'layer': 'project',
        'expected_version': 0,
        'data': {'schema_version': 1, 'values': {'theme': 'daylight'}},
    }
    saved_appearance = editor.put('/api/appearance/preferences', headers=USER, json=settings)
    assert saved_appearance.status_code == 200, saved_appearance.text
    assert (
        owner.get('/api/appearance/context', params={'project_id': project}).json()['layers']['project'][
            'version'
        ]
        == 1
    )

    draft = {
        'client_id': 'editor',
        'operation_id': 'editing-together',
        'expected_sequence': 0,
        'expected_parent_revision': 0,
        'text': 'Dharma.',
        'alignment': None,
    }
    written = editor.put(passage + '/draft', headers=USER, json=draft)
    assert written.status_code == 200, written.text
    assert editor.put(passage + '/draft', headers=USER, json=draft).json() == written.json()
    assert owner.get(passage).json()['draft']['text'] == 'Dharma.'
    stale = owner.put(passage + '/draft', headers=USER, json={**draft, 'operation_id': 'stale-owner-edit'})
    assert stale.status_code == 409 and stale.json()['code'] == 'DRAFT_CONFLICT'
    with services.workspace.repo.connection() as db:
        audit = db.execute(
            """SELECT content FROM events JOIN artifacts ON artifact_ref=hash
            WHERE kind='draft.saved' AND entity_id=?""",
            (edition,),
        ).fetchall()
    assert [(event['actor'], event['account_id']) for row in audit for event in [json.loads(row[0])]] == [
        ('local-user', second)
    ]

    preferences = {'expected_version': 0, 'preferences': {'view': 'reader', 'editionId': edition}}
    assert editor.put(path + '/workspace', headers=USER, json=preferences).json()['version'] == 1
    assert owner.get(path + '/workspace').json()['version'] == 0
    assert editor.get(path + '/place').json()['place']['view'] == 'reader'
    assert owner.get(path + '/place').json()['place']['view'] == 'editor'
    managed = editor.patch(
        path + '/management',
        headers=USER,
        json={
            'operation_id': 'archive',
            'expected_version': 1,
            'title': 'Shared translation',
            'archived': True,
        },
    )
    assert managed.status_code == 403 and managed.json()['code'] == 'PROJECT_OWNER_REQUIRED'

    issued = app.state.accounts.issue_agent(second, label='Editor agent', library='library', persistent=True)
    agent = {'Authorization': f"Bearer {issued['token']}", 'X-Kanava-Client': 'agent-cli'}
    restarted = create_hosted_app(app.state.accounts.directory, ORIGIN, enable_workers=False)
    with TestClient(restarted, base_url=ORIGIN) as reopened:
        assert reopened.get(passage, headers=agent).json()['draft']['text'] == 'Dharma.'
        assert (
            reopened.get('/api/operations/editing-together', headers=agent).json()['result'] == written.json()
        )
        ready = reopened.post(
            passage + '/ready',
            headers={**agent, 'X-Operation-Id': 'agent-ready'},
            json={'revision': 1, 'ready': True},
        )
        assert ready.status_code == 403 and ready.json()['code'] == 'HUMAN_REVIEW_REQUIRED'
        ready = reopened.post(
            path + '/ready',
            headers={**agent, 'X-Operation-Id': 'agent-project-ready'},
            json={'snapshot_ref': 'a' * 64},
        )
        assert ready.status_code == 403 and ready.json()['code'] == 'HUMAN_REVIEW_REQUIRED'
    assert owner.delete(f'{access}/{second}', headers=USER).status_code == 200
    assert editor.get(path).status_code == 404
    assert editor.get(passage, headers=agent).status_code == 404
    assert editor.put(passage + '/draft', headers=USER, json=draft).status_code == 404
    assert owner.get(passage).json()['draft']['text'] == 'Dharma.'


def test_shared_glossary_and_project_notes_stay_project_bound(hosted):
    app, owner, _, second = hosted
    login(owner)
    project, edition, _ = create(owner, 'Shared project')
    private, private_edition, _ = create(owner, 'Unshared project')
    path = f'/api/projects/{project}'
    editor = TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(second, 'session')})
    assert owner.put(path + '/access', headers=USER, json={'username': 'second'}).status_code == 200
    for target, name in [(project, 'Public terms'), (private, 'Private terms')]:
        response = owner.put(
            f'/api/policies/{target}-glossary',
            headers={**USER, 'X-Operation-Id': name},
            json={'name': name, 'scope': 'project', 'scope_id': target, 'entries': []},
        )
        assert response.status_code == 200, response.text
    collections = editor.get(path + '/glossary', params={'edition_id': edition}).json()['collections']
    assert [item['name'] for item in collections if item['kind'] == 'glossary'] == ['Public terms']
    assert editor.get(f'/api/policies/{project}-glossary/table').status_code == 200
    assert editor.get(f'/api/policies/{private}-glossary/table').status_code == 404
    wrong_edition = editor.get(path + '/glossary', params={'edition_id': private_edition})
    assert wrong_edition.status_code == 422 and wrong_edition.json()['code'] == 'TARGET_MISMATCH'
    annotation = {
        'operation_id': 'shared-note',
        'expected_revision': 0,
        'annotation': {'type': 'editorial', 'body': 'Check terminology.'},
    }
    posted = editor.put(path + '/annotations/terminology-note', headers=USER, json=annotation)
    assert posted.status_code == 200, posted.text
    assert owner.get(path + '/editorial/notes/terminology-note').json()['body'] == 'Check terminology.'


def editor_client(app, member):
    return TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(member, 'session')})


def share(owner, project, username='second'):
    granted = owner.put(f'/api/projects/{project}/access', headers=USER, json={'username': username})
    assert granted.status_code == 200, granted.text


def test_re_adding_an_editor_binds_the_grant_to_their_selected_library(hosted):
    app, owner, _, second = hosted
    login(owner)
    project, _, _ = create(owner, 'Shared across libraries')
    editor = editor_client(app, second)
    share(owner, project)
    create_app(app.state.accounts.directory / 'accounts' / second / 'alternate', enable_workers=False)
    assert editor.put('/api/account/library', headers=USER, json={'name': 'alternate'}).status_code == 200
    assert editor.get(f'/api/projects/{project}').status_code == 404
    share(owner, project)
    assert editor.get(f'/api/projects/{project}').json()['shared_by'] == 'first'
    assert [item['project_id'] for item in editor.get('/api/projects').json()] == [project]


def test_a_grant_is_refused_while_the_editor_has_their_own_copy_of_the_project(hosted, tmp_path):
    app, owner, first, second = hosted
    login(owner)
    project, _, _ = create(owner, 'Restored elsewhere')
    accounts = app.state.accounts.directory / 'accounts'
    export_library(accounts / first / 'library', tmp_path / 'export')
    restore_library(tmp_path / 'export', accounts / second / 'restored')
    editor = editor_client(app, second)
    assert editor.put('/api/account/library', headers=USER, json={'name': 'restored'}).status_code == 200
    assert 'shared_by' not in editor.get(f'/api/projects/{project}').json()
    refused = owner.put(f'/api/projects/{project}/access', headers=USER, json={'username': 'second'})
    assert refused.status_code == 409 and refused.json()['code'] == 'PROJECT_EDITOR_CONFLICT'
    assert owner.get(f'/api/projects/{project}/access').json()['editors'] == []


def test_editors_copy_an_edition_glossary_of_the_shared_project(hosted):
    app, owner, _, second = hosted
    login(owner)
    project, edition, _ = create(owner, 'Edition glossary')
    _, other_edition, _ = create(owner, 'Unshared edition glossary')
    path = f'/api/projects/{project}'
    share(owner, project)
    for policy, target in [('edition-terms', edition), ('other-edition-terms', other_edition)]:
        saved = owner.put(
            f'/api/policies/{policy}',
            headers={**USER, 'X-Operation-Id': policy},
            json={'name': policy, 'scope': 'edition', 'scope_id': target, 'entries': []},
        )
        assert saved.status_code == 200, saved.text
    editor = editor_client(app, second)
    version = editor.get(path + '/glossary', params={'edition_id': edition}).json()['selection_version']
    copied = editor.post(
        path + '/glossary/collections',
        headers={**USER, 'X-Operation-Id': 'copy-edition-terms'},
        json={
            'name': 'Edition terms copy',
            'source_id': 'edition-terms',
            'expected_selection_version': version,
        },
    )
    assert copied.status_code == 200, copied.text
    collections = editor.get(path + '/glossary', params={'edition_id': edition}).json()['collections']
    assert {'Edition terms copy', 'edition-terms'} <= {item['name'] for item in collections}
    refused = editor.post(
        path + '/glossary/collections',
        headers={**USER, 'X-Operation-Id': 'copy-other-terms'},
        json={
            'name': 'Other copy',
            'source_id': 'other-edition-terms',
            'expected_selection_version': copied.json()['selection_version'],
        },
    )
    assert refused.json()['code'] == 'GLOSSARY_SCOPE'


def test_editors_export_appearance_presets_saved_in_the_shared_project(hosted):
    app, owner, _, second = hosted
    login(owner)
    project, _, _ = create(owner, 'Shared appearance')
    share(owner, project)
    created = owner.post(
        '/api/appearance/presets',
        headers={**USER, 'X-Operation-Id': 'house-style'},
        json={
            'name': 'House style',
            'project_id': project,
            'data': {'schema_version': 1, 'values': {'theme': 'daylight'}},
        },
    )
    assert created.status_code == 200, created.text
    preset = created.json()['preset_id']
    editor = editor_client(app, second)
    listed = editor.get('/api/appearance/context', params={'project_id': project}).json()['presets']
    assert preset in {item['preset_id'] for item in listed}
    exported = editor.get(f'/api/appearance/presets/{preset}/export')
    assert exported.status_code == 200, exported.text
    assert exported.json() == owner.get(f'/api/appearance/presets/{preset}/export').json()


def test_an_unavailable_collaborator_library_does_not_block_the_editors_own_project(hosted, monkeypatch):
    app, owner, first, second = hosted
    login(owner)
    project, _, _ = create(owner, 'Collaborator project')
    share(owner, project)
    editor = editor_client(app, second)
    own, own_edition, _ = create(editor, 'Editor project', 'ཡིག།')

    def unavailable():
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(
        app.state.libraries[first, 'library'].state.services.workspace.repo, 'connection', unavailable
    )
    opened = editor.get(f'/api/projects/{own}')
    assert opened.status_code == 200, opened.text
    assert editor.get(f'/api/editions/{own_edition}/summary').status_code == 200


def test_library_pages_shared_and_owned_projects_by_recency(hosted):
    app, owner, _, second = hosted
    login(owner)
    editor = editor_client(app, second)
    order = []
    for client, title in [
        (editor, 'Editor older project'),
        (owner, 'Newer shared project'),
        (editor, 'Editor newest project'),
    ]:
        order.insert(0, create(client, title)[0])
        time.sleep(0.005)
    share(owner, order[1])
    pages = [editor.get('/api/library', params={'limit': 1, 'offset': offset}).json() for offset in range(3)]
    assert [page['entries'][0]['project_id'] for page in pages] == order
    assert [(page['total'], page['next_offset']) for page in pages] == [(3, 1), (3, 2), (3, None)]
    assert pages[1]['entries'][0]['shared_by'] == 'first'
    assert [entry['project_id'] for entry in editor.get('/api/library').json()['entries']] == order


def test_library_search_shows_each_project_as_it_matched(hosted, monkeypatch):
    (
        """A library's matches are ranked and read in one snapshot: a rename between the two still shows """
        "the project as it\n"
        "matched, never as a project that does not match (#205)."
    )
    app, owner, first, second = hosted
    login(owner)
    editor = editor_client(app, second)
    create(editor, 'Lotus notes')
    project, _, _ = create(owner, 'Lotus commentary')
    share(owner, project)
    services = app.state.libraries[first, 'library'].state.services
    entries, renamed = library._entries, []

    def renamed_meanwhile(repo, db, ids):
        if repo is services.workspace.repo and not renamed:
            renamed.append(project)
            with repo.connection() as other:
                version = repo.entity(other, project, kind='project')[1]
            services.management.update_project(
                project,
                ProjectManage(
                    operation_id='rename-during-search', expected_version=version, title='Renamed text'
                ),
            )
        return entries(repo, db, ids)

    monkeypatch.setattr(library, '_entries', renamed_meanwhile)
    page = editor.get('/api/library', params={'query': 'lotus'}).json()
    assert renamed and page['total'] == 2
    assert sorted(entry['title'] for entry in page['entries']) == ['Lotus commentary', 'Lotus notes']
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.entity(db, project, kind='project')[0]['title'] == 'Renamed text'


def test_a_library_page_reads_only_its_own_projects(hosted, monkeypatch):
    (
        """Paging owned and shared projects reads only the projects on the page, however deep, and each """
        "library's search\n"
        "index is brought up to date once (#205); a page past the last match reads none."
    )
    app, owner, first, second = hosted
    login(owner)
    editor = editor_client(app, second)
    for n in range(6):
        create(editor, f'Editor lotus {n}')
    project, _, _ = create(owner, 'Shared lotus')
    share(owner, project)
    reads, syncs = [], []
    entries = library._entries
    monkeypatch.setattr(
        library, '_entries', lambda repo, db, ids: reads.extend(ids) or entries(repo, db, ids)
    )
    for key in ((first, 'library'), (second, 'library')):
        search = app.state.libraries[key].state.services.project_search
        sync = search.sync
        monkeypatch.setattr(search, 'sync', lambda sync=sync, key=key: syncs.append(key) or sync())
    past = editor.get('/api/library', params={'offset': 1000, 'limit': 40}).json()
    assert (past['entries'], past['total'], past['next_offset'], past['counts']) == (
        [],
        7,
        None,
        {'active': 7, 'archived': 0, 'all': 7},
    )
    # The largest offset SQLite can hold is past every match too; it is never added to the page size in a
    # query.
    edge = editor.get('/api/library', params={'offset': 2**63 - 1, 'limit': 40})
    assert edge.status_code == 200, edge.text
    assert (edge.json()['entries'], edge.json()['next_offset']) == ([], None)
    assert reads == []
    page = editor.get('/api/library', params={'query': 'lotus', 'offset': 5, 'limit': 1}).json()
    assert (page['total'], page['next_offset'], len(page['entries'])) == (7, 6, 1)
    assert reads == [page['entries'][0]['project_id']]
    assert sorted(syncs) == sorted([(first, 'library'), (second, 'library')])


def test_a_shared_glossary_table_is_not_confused_with_an_owned_policy_of_the_same_id(hosted):
    app, owner, _, second = hosted
    login(owner)
    project, _, _ = create(owner, 'Shared glossary table')
    share(owner, project)
    editor = editor_client(app, second)
    own, _, _ = create(editor, 'Editor glossary table', 'ཡིག།')
    for client, target in [(owner, project), (editor, own)]:
        saved = client.put(
            '/api/policies/house-terms',
            headers={**USER, 'X-Operation-Id': 'house-terms-' + target},
            json={'name': 'House terms', 'scope': 'project', 'scope_id': target, 'entries': []},
        )
        assert saved.status_code == 200, saved.text
    table, row = '/api/policies/house-terms/table', ['ཆོས', 'dharma', '', '', '', '', '', '']
    edited = editor.patch(
        table,
        params={'project_id': project},
        headers=USER,
        json={
            'operation_id': 'shared-row',
            'client_id': 'editor',
            'patches': [{'entry_id': 'dharma', 'before': None, 'after': row}],
        },
    )
    assert edited.status_code == 200, edited.text
    assert [item['cells'] for item in owner.get(table).json()['rows']] == [row]
    assert editor.get(table, params={'project_id': project}).json() == owner.get(table).json()
    assert editor.get(table, params={'project_id': own}).json()['rows'] == []
    assert editor.get(table).json()['rows'] == []
    # A save still pending after access ends must not reach the owned policy with the same ID.
    assert owner.delete(f'/api/projects/{project}/access/{second}', headers=USER).status_code == 200
    late = editor.patch(
        table,
        params={'project_id': project},
        headers=USER,
        json={
            'operation_id': 'late-shared-row',
            'client_id': 'editor',
            'patches': [{'entry_id': 'late', 'before': None, 'after': row}],
        },
    )
    assert late.status_code == 404 and late.json()['code'] == 'NOT_FOUND'
    assert editor.get(table, params={'project_id': project}).status_code == 404
    assert editor.get(table).json()['rows'] == []


def test_shared_golden_edition_opens_after_preparation_is_linked_to_project(hosted):
    app, owner, first, second = hosted
    login(owner)
    services = app.state.libraries[first, 'library'].state.services
    payload = golden_payload([])
    created = owner.post(
        '/api/golden-editions', headers={**USER, 'X-Operation-Id': 'golden-prepare'}, json=payload
    )
    assert created.status_code == 200, created.text
    draft = created.json()
    assert draft['project_id'] is None
    golden = f"/api/golden-editions/{draft['preparation_id']}"
    for index, action in enumerate(('run', 'run', 'accept', 'run')):
        advanced = owner.post(
            golden + '/control',
            headers={**USER, 'X-Operation-Id': f'golden-step-{index}'},
            json={'expected_version': draft['entity_version'], 'action': action},
        )
        assert advanced.status_code == 200, advanced.text
        if action == 'run':
            assert services.pipeline.run_next()
        draft = owner.get(golden).json()
        assert draft['state'] != 'blocked', draft['error']
    project = f"/api/projects/{draft['project_id']}"
    expected_text = owner.get(golden + '/text')
    assert expected_text.status_code == 200, expected_text.text

    editor = TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(second, 'session')})
    assert editor.get(golden).status_code == 404
    assert owner.put(project + '/access', headers=USER, json={'username': 'second'}).status_code == 200
    assert editor.get(project).json()['project']['golden_preparation_id'] == draft['preparation_id']
    assert editor.get(golden).json() == draft
    assert editor.get(golden + '/text').json() == expected_text.json()

    frozen_sources = editor.put(
        golden + '/sources',
        headers={**USER, 'X-Operation-Id': 'editor-witnesses'},
        json={'expected_version': draft['entity_version'], 'witnesses': payload['witnesses']},
    )
    assert frozen_sources.status_code == 409 and frozen_sources.json()['code'] == 'REVISION_CONFLICT'
    variant = expected_text.json()['variants'][0]['variant_id']
    chosen = editor.put(
        golden + '/reading',
        headers={**USER, 'X-Operation-Id': 'editor-reading'},
        json={'expected_version': draft['entity_version'], 'variant_id': variant, 'reading': 0},
    )
    assert chosen.status_code == 200 and chosen.json()['decision_count'] == 1, chosen.text
    assert owner.get(golden + '/text').json()['variants'][0]['decision']['actor_username'] == 'second'
    # Returning to the original reading after an edit belongs to the person who restored it.
    for reason in ('Updated wording', ''):
        chosen = owner.put(
            golden + '/reading',
            headers={**USER, 'X-Operation-Id': 'owner-reading-' + str(len(reason))},
            json={
                'expected_version': chosen.json()['entity_version'],
                'variant_id': variant,
                'reading': 0,
                'reason': reason,
            },
        )
        assert chosen.status_code == 200
    assert 'actor_username' not in owner.get(golden + '/text').json()['variants'][0]['decision']
    cleared = editor.post(
        golden + '/reading/clear',
        headers={**USER, 'X-Operation-Id': 'editor-clear'},
        json={'expected_version': chosen.json()['entity_version'], 'variant_id': variant},
    )
    assert cleared.status_code == 200 and cleared.json()['decision_count'] == 0, cleared.text
    draft = owner.get(golden).json()
    assert editor.get(golden + '/variant').json() == owner.get(golden + '/variant').json()

    # Freezing unlinks the preparation from the project; the grant still covers it.
    for index, action in enumerate(('accept', 'accept', 'run')):
        advanced = editor.post(
            golden + '/control',
            headers={**USER, 'X-Operation-Id': f'golden-freeze-{index}'},
            json={'expected_version': draft['entity_version'], 'action': action},
        )
        assert advanced.status_code == 200, advanced.text
        if action == 'run':
            assert services.pipeline.run_next()
        draft = owner.get(golden).json()
        assert draft['state'] != 'blocked', draft['error']
    assert draft['result']['project_id'] == draft['project_id']
    assert 'golden_preparation_id' not in owner.get(project).json()['project']
    frozen_text = owner.get(golden + '/text')
    assert frozen_text.status_code == 200, frozen_text.text
    assert editor.get(golden).json() == draft
    # The same text and readings, each named for the person asking: the editor recorded them all, so the owner
    # reads them as theirs by username (#400).
    owners = frozen_text.json()
    # A cold replay must attribute the identical choice made again after clearing to the new editor.
    services.workspace.repo._golden_people.clear()
    assert owner.get(golden + '/text').json() == owners
    assert {variant['decision'].pop('actor_username') for variant in owners['variants']} == {'second'}
    assert editor.get(golden + '/text').json() == owners

    assert owner.delete(f'{project}/access/{second}', headers=USER).status_code == 200
    assert editor.get(golden).status_code == 404
    assert editor.get(golden + '/text').status_code == 404


def test_shared_project_publishes_with_each_persons_own_typography(hosted):
    app, owner, first, second = hosted
    login(owner)
    created = owner.post(
        '/api/projects',
        headers={**USER, 'X-Operation-Id': 'shared-typography'},
        json={'title': 'Shared typography', 'text': 'ཆོས།', 'auto_process': False},
    ).json()
    project = created['project']['project_id']
    segment(
        app.state.libraries[first, 'library'].state.services,
        created['source_edition']['active_text_version_id'],
        'ཆོས།',
    )
    assert (
        owner.put(f'/api/projects/{project}/access', headers=USER, json={'username': 'second'}).status_code
        == 200
    )
    editor = TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(second, 'session')})

    def house(client, size, project_id=None):
        saved = client.put(
            '/api/appearance/preferences',
            headers=USER,
            json={
                'project_id': project_id,
                'layer': 'house',
                'expected_version': 0,
                'data': {'schema_version': 1, 'values': {'target-size': size}},
            },
        )
        assert saved.status_code == 200, saved.text

    house(owner, 18)
    # Saved while the shared project is open, the editor's typography still goes to their own library.
    house(editor, 23, project)
    assert owner.get('/api/appearance/context', params={'project_id': project}).json()['layers']['house'][
        'data'
    ]['values'] == {'target-size': 18}
    mine = editor.get('/api/appearance/context', params={'project_id': project, 'view': 'publication'}).json()
    assert mine['layers']['house']['data']['values'] == {'target-size': 23}
    assert mine['effective']['values']['target-size'] == 23
    assert editor.get('/api/appearance/context').json()['layers']['house']['data']['values'] == {
        'target-size': 23
    }
    request = {
        'source_edition_id': created['source_edition']['source_edition_id'],
        'translation_edition_id': created['editions'][0]['translation_edition_id'],
    }
    for client, size in [(owner, 18), (editor, 23)]:
        preview = client.post(
            f'/api/projects/{project}/publication-preview?start=0&limit=1', headers=USER, json=request
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()['values']['target-size'] == size
        assert f'--target-size:{size}px;' in preview.json()['html']
