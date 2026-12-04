import json

from fastapi.testclient import TestClient

from kanava.contracts import SegmentProposal
from kanava.hosted import COOKIE, create_hosted_app
from tests import test_hosted as protocol
from tests.test_golden_edition import payload as golden_payload
from tests.test_hosted import ORIGIN, login

hosted = protocol.hosted
USER = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}


def create(client, title, source='ཆོས།'):
    response = client.post('/api/projects', headers={**USER, 'X-Operation-Id': title},
                           json={'title': title, 'text': source, 'auto_process': False})
    assert response.status_code == 200, response.text
    data = response.json()
    return (data['project']['project_id'], data['editions'][0]['translation_edition_id'],
            data['source_edition']['active_text_version_id'])


def segment(services, version, text):
    with services.workspace.repo.transaction() as db:
        ref = services.workspace.repo.artifact(db, {'actor': 'test fixture'})
    services.projects.segment(version, [SegmentProposal(text=text, type='prose', formatting='body',
        list_item_id=None, boundary_uncertain=False, boundary_reason=None)], ref)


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
    assert editor.get(passage).status_code == 404
    assert owner.put(access, headers=USER, json={'username': 'unknown'}).status_code == 404
    for _ in range(2):
        granted = owner.put(access, headers=USER, json={'username': ' SECOND '})
        assert granted.status_code == 200, granted.text
    assert owner.get(access).json() == {'owner': 'first', 'editors': [{'id': second, 'username': 'second', 'enabled': 1}]}
    assert editor.put(access, headers=USER, json={'username': 'second'}).status_code == 404
    assert editor.get(path).json()['shared_by'] == 'first'
    assert {item['project_id'] for item in editor.get('/api/projects').json()} == {project, own_project}
    assert {item['project_id'] for item in owner.get('/api/projects').json()} == {project, private}
    page = editor.get('/api/library?limit=1').json()
    assert page['total'] == 2 and page['next_offset'] == 1
    assert editor.get('/api/library?limit=1&offset=1').json()['entries'][0]['project_id'] == project
    assert editor.get('/api/library', params={'query': 'ཆོས'}).json()['entries'][0]['project_id'] == project
    assert editor.get('/api/library', params={'query': 'བོད'}).json()['total'] == 0
    desk = editor.get('/api/library/desk', params={'ids': f'{project},{own_project},{private}', 'overview': True})
    assert set(desk.json()['projects']) == {project, own_project}
    assert editor.get(f'/api/sources/{version}').json()['version']['text_version_id'] == version
    assert editor.get(f'/api/sources/{private_version}').status_code == 404
    assert editor.get(f'/api/editions/{private_edition}/segments/1').status_code == 404
    appearance = editor.get('/api/appearance/context', params={'project_id': project}).json()
    assert appearance['library_id'] == editor.get('/api/appearance/context').json()['library_id']
    assert appearance['project_id'] == project
    assert editor.get('/api/appearance/context', params={'project_id': private}).status_code == 404
    settings = {'project_id': project, 'layer': 'project', 'expected_version': 0,
                'data': {'schema_version': 1, 'values': {'theme': 'daylight'}}}
    saved_appearance = editor.put('/api/appearance/preferences', headers=USER, json=settings)
    assert saved_appearance.status_code == 200, saved_appearance.text
    assert owner.get('/api/appearance/context', params={'project_id': project}).json()['layers']['project']['version'] == 1

    draft = {'client_id': 'editor', 'operation_id': 'editing-together', 'expected_sequence': 0,
             'expected_parent_revision': 0, 'text': 'Dharma.', 'alignment': None}
    written = editor.put(passage + '/draft', headers=USER, json=draft)
    assert written.status_code == 200, written.text
    assert editor.put(passage + '/draft', headers=USER, json=draft).json() == written.json()
    assert owner.get(passage).json()['draft']['text'] == 'Dharma.'
    stale = owner.put(passage + '/draft', headers=USER, json={**draft, 'operation_id': 'stale-owner-edit'})
    assert stale.status_code == 409 and stale.json()['code'] == 'DRAFT_CONFLICT'
    with services.workspace.repo.connection() as db:
        audit = db.execute("""SELECT content FROM events JOIN artifacts ON artifact_ref=hash
            WHERE kind='draft.saved' AND entity_id=?""", (edition,)).fetchall()
    assert [(event['actor'], event['account_id']) for row in audit for event in [json.loads(row[0])]] == [('local-user', second)]

    preferences = {'expected_version': 0, 'preferences': {'view': 'reader', 'editionId': edition}}
    assert editor.put(path + '/workspace', headers=USER, json=preferences).json()['version'] == 1
    assert owner.get(path + '/workspace').json()['version'] == 0
    assert editor.get(path + '/place').json()['place']['view'] == 'reader'
    assert owner.get(path + '/place').json()['place']['view'] == 'editor'
    managed = editor.patch(path + '/management', headers=USER, json={
        'operation_id': 'archive', 'expected_version': 1, 'title': 'Shared translation', 'archived': True})
    assert managed.status_code == 403 and managed.json()['code'] == 'PROJECT_OWNER_REQUIRED'

    issued = app.state.accounts.issue_agent(second, label='Editor agent', library='library', persistent=True)
    agent = {'Authorization': f"Bearer {issued['token']}", 'X-Kanava-Client': 'agent-cli'}
    restarted = create_hosted_app(app.state.accounts.directory, ORIGIN, enable_workers=False)
    with TestClient(restarted, base_url=ORIGIN) as reopened:
        assert reopened.get(passage, headers=agent).json()['draft']['text'] == 'Dharma.'
        ready = reopened.post(passage + '/ready', headers={**agent, 'X-Operation-Id': 'agent-ready'},
                              json={'revision': 1, 'ready': True})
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
        response = owner.put(f'/api/policies/{target}-glossary', headers={**USER, 'X-Operation-Id': name},
                             json={'name': name, 'scope': 'project', 'scope_id': target, 'entries': []})
        assert response.status_code == 200, response.text
    collections = editor.get(path + '/glossary', params={'edition_id': edition}).json()['collections']
    assert [item['name'] for item in collections if item['kind'] == 'glossary'] == ['Public terms']
    assert editor.get(f'/api/policies/{project}-glossary/table').status_code == 200
    assert editor.get(f'/api/policies/{private}-glossary/table').status_code == 404
    wrong_edition = editor.get(path + '/glossary', params={'edition_id': private_edition})
    assert wrong_edition.status_code == 422 and wrong_edition.json()['code'] == 'TARGET_MISMATCH'
    annotation = {'operation_id': 'shared-note', 'expected_revision': 0, 'annotation': {'type': 'editorial', 'body': 'Check terminology.'}}
    posted = editor.put(path + '/annotations/terminology-note', headers=USER, json=annotation)
    assert posted.status_code == 200, posted.text
    assert owner.get(path + '/editorial/notes/terminology-note').json()['body'] == 'Check terminology.'


def test_shared_golden_edition_opens_after_preparation_is_linked_to_project(hosted):
    app, owner, first, second = hosted
    login(owner)
    services = app.state.libraries[first, 'library'].state.services
    payload = golden_payload([])
    created = owner.post('/api/golden-editions', headers={**USER, 'X-Operation-Id': 'golden-prepare'}, json=payload)
    assert created.status_code == 200, created.text
    draft = created.json()
    assert draft['project_id'] is None
    golden = f"/api/golden-editions/{draft['preparation_id']}"
    for index, action in enumerate(('run', 'run', 'accept', 'run')):
        advanced = owner.post(golden + '/control', headers={**USER, 'X-Operation-Id': f'golden-step-{index}'},
                              json={'expected_version': draft['entity_version'], 'action': action})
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

    # Freezing unlinks the preparation from the project; the grant still covers it.
    for index, action in enumerate(('accept', 'accept', 'run')):
        advanced = owner.post(golden + '/control', headers={**USER, 'X-Operation-Id': f'golden-freeze-{index}'},
                              json={'expected_version': draft['entity_version'], 'action': action})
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
    assert editor.get(golden + '/text').json() == frozen_text.json()

    assert owner.delete(f'{project}/access/{second}', headers=USER).status_code == 200
    assert editor.get(golden).status_code == 404
    assert editor.get(golden + '/text').status_code == 404
