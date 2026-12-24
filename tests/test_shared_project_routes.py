import asyncio
import json
import re

import pytest
from fastapi.routing import APIRoute
from starlette.requests import Request

from kanava.api import create_app
from kanava.errors import KanavaError
from kanava.hosted import create_hosted_app
from kanava.integrity import digest
from kanava.project_access import _BODY_KEYS, OWNER_ONLY, _project_ids, request_keys
from tests.test_hosted import ORIGIN, login
from tests.test_project_access import USER, create, editor_client, segment, share
from tests.test_project_access import hosted as hosted


@pytest.fixture
def route_apps(tmp_path):
    return (
        create_app(tmp_path / 'local', enable_workers=False),
        create_hosted_app(tmp_path / 'hosted', ORIGIN, enable_workers=False),
    )


def test_project_bound_routes_use_the_hosted_project_boundary(route_apps):
    native, outer = route_apps
    project_keys = {
        'project_id',
        'edition_id',
        'source_id',
        'version_id',
        'draft_id',
        'note_id',
        'annotation_id',
        'request_id',
        'job_id',
        'document_id',
        'publication_id',
        'policy_id',
        'preparation_id',
        'run_id',
        'record_id',
        'context_id',
        'result_id',
        'operation_id',
    }
    missing, registered = [], set()
    for app in (native, outer):
        for route in app.routes:
            if not isinstance(route, APIRoute) or not route.path.startswith('/api/'):
                continue
            for method in route.methods:
                endpoint = method, route.path
                registered.add(endpoint)
                if endpoint in OWNER_ONLY:
                    continue
                path_keys = project_keys.intersection(route.param_convertors)
                path_keys |= (
                    set(route.param_convertors)
                    if route.path.startswith(
                        (
                            '/api/appearance/presets/',
                            '/api/publication-tasks/',
                        )
                    )
                    else set()
                )
                query_keys = {p.name for p in route.dependant.query_params} & {'project_id', 'edition_id'}
                model = route.body_field.field_info.annotation if route.body_field else None
                if endpoint in _BODY_KEYS:
                    assert _BODY_KEYS[endpoint] is model
                    continue  # Valid request bodies are exercised through the hosted API below.
                if (
                    not path_keys
                    and not query_keys
                    and 'project_id' not in getattr(model, 'model_fields', {})
                ):
                    continue
                path = re.sub(r'\{[^}]+\}', 'test-key', route.path)
                query = '&'.join(f'{key}=test-key' for key in query_keys).encode()
                request = Request(
                    {'type': 'http', 'method': method, 'path': path, 'query_string': query, 'headers': []}
                )
                matched, keys = asyncio.run(request_keys(native, request))
                if matched != endpoint or not keys:
                    missing.append(endpoint)
    assert not missing, sorted(missing)
    assert (OWNER_ONLY | _BODY_KEYS.keys()) <= registered
    with native.state.services.workspace.repo.connection() as db, pytest.raises(KanavaError) as refused:
        _project_ids(db, 'unknown', 'test-key')
    assert refused.value.code == 'NOT_FOUND'


def call(client, method, path, body=None, operation=None, *, status=200, actor=USER):
    headers = actor if operation is None else {**actor, 'X-Operation-Id': operation}
    response = client.request(method, path, headers=headers, json=body)
    assert response.status_code == status, (method, path, response.text)
    return response.json()


def test_new_projects_inherit_only_their_own_active_library_collections(hosted):
    app, owner, _, second = hosted
    login(owner)
    other = editor_client(app, second)
    for client, collection, term in [(owner, 'first-house', 'Teaching'), (other, 'second-house', 'Dharma')]:
        call(client, 'PUT', '/api/policies/ordinary', {'name': 'Ordinary', 'scope': 'global'}, 'ordinary')
        existing, old_edition, _ = create(client, 'Existing project')
        policy = {
            'name': collection,
            'scope': 'global',
            'selected_only': True,
            'entries': [{'entry_id': 'term', 'headword': 'ཆོས་', 'preferred': term}],
            'guidelines': {'translation': f'Use {term} for this term.'},
        }
        call(client, 'PUT', f'/api/policies/{collection}', policy, 'house-policy')
        call(client, 'PUT', '/api/policies/inactive', {**policy, 'active': False}, 'inactive-policy')
        call(
            client,
            'PUT',
            '/api/policies/project-only',
            {**policy, 'scope': 'project', 'scope_id': existing},
            'project-policy',
        )
        _, edition, _ = create(client, 'New project')
        inherited = call(client, 'GET', f'/api/editions/{edition}/policy-context')
        assert inherited['selection'] == sorted([collection, 'ordinary'])
        effective = inherited['effective']
        assert [p['policy_id'] for p in effective['collections']] == inherited['selection']
        assert effective['entries'][0]['preferred'] == term
        assert effective['guidelines'][0]['sections'] == policy['guidelines']
        prior = call(client, 'GET', f'/api/editions/{old_edition}/policy-context')
        assert prior['selection'] is None


def research_input(edition, text, operation, *, sequence=0):
    return {
        'operation_id': operation,
        'action': 'find_examples',
        'translation_edition_id': edition,
        'segment_id': 1,
        'side': 'source',
        'start': 0,
        'end': len(text),
        'selected_text': text,
        'base_text_sha256': digest(text),
        'expected_revision': 0,
        'expected_draft_sequence': sequence,
    }


def test_editor_uses_start_points_research_reuse_and_receipts_in_the_shared_library(hosted):
    app, owner, first, second = hosted
    login(owner)
    editor = editor_client(app, second)
    text = 'ཆོས།'
    project, edition, version = create(owner, 'Shared research', text)
    private, private_edition, private_version = create(owner, 'Private research', text)
    path, ed = f'/api/projects/{project}', f'/api/editions/{edition}'
    private_path, private_ed = f'/api/projects/{private}', f'/api/editions/{private_edition}'
    services = app.state.libraries[first, 'library'].state.services
    segment(services, version, text)
    segment(services, private_version, text)
    for base, wording, key in [
        (ed, 'Shared wording.', 'shared-draft'),
        (private_ed, 'Private wording.', 'private-draft'),
    ]:
        call(
            owner,
            'PUT',
            base + '/segments/1/draft',
            {
                'operation_id': key,
                'client_id': 'owner',
                'expected_sequence': 0,
                'expected_parent_revision': 0,
                'text': wording,
            },
        )
    private_result = call(
        owner,
        'POST',
        private_path + '/research',
        research_input(private_edition, text, 'private-result', sequence=1),
    )
    private_detail = f"/api/research/{private_result['result_id']}"
    old_result = call(
        owner, 'POST', path + '/research', research_input(edition, text, 'old-result', sequence=1)
    )
    old_detail = f"/api/research/{old_result['result_id']}"
    assert any(
        r['content'].get('project_id') == private for r in call(owner, 'GET', old_detail)['references']
    )
    private_record = call(owner, 'GET', f'/api/memory?q={text}&edition_id={private_edition}')['entries'][0][
        'record_id'
    ]
    start_path, points = path + '/start-context', ed + '/segments/1/points/old-point'
    point_decision = {'operation_id': 'answer-old-point', 'outcome': 'keep'}
    assert call(editor, 'POST', points, point_decision, status=404)['code'] == 'NOT_FOUND'
    assert call(editor, 'GET', start_path, status=404)['code'] == 'NOT_FOUND'
    assert call(editor, 'GET', path + '/research') == []
    assert call(editor, 'GET', '/api/operations/shared-draft') == {'found': False, 'result': None}
    share(owner, project)

    start = call(editor, 'GET', start_path)
    assert start == call(owner, 'GET', start_path)
    started = call(
        editor,
        'POST',
        path + '/start',
        {
            'process': {key: start[key] for key in ('source_edition_id', 'edition_ids')},
            'job_guard': start['job_guard'],
            'policy': {
                'filename': 'editor.json',
                'text': json.dumps({'name': 'Shared standard', 'scope': 'global'}),
            },
        },
        'editor-start',
    )
    job = f"/api/jobs/{started['job_id']}"
    assert call(editor, 'GET', job) == call(owner, 'GET', job)
    assert call(editor, 'POST', points, point_decision, status=409)['code'] == 'POINT_SUPERSEDED'
    assert call(editor, 'GET', ed + '/imported-acceptance') == {'edition_id': edition, 'imported': False}
    assert (
        call(editor, 'POST', ed + '/imported-acceptance', {'operation_id': 'editor-import'}, status=403)[
            'code'
        ]
        == 'PROJECT_OWNER_REQUIRED'
    )
    assert (
        call(
            editor,
            'PATCH',
            ed,
            {
                'operation_id': 'archive-edition',
                'expected_version': 1,
                'name': 'Shared edition',
                'archived': True,
            },
            status=403,
        )['code']
        == 'PROJECT_OWNER_REQUIRED'
    )

    memory = call(editor, 'GET', f'/api/memory?q={text}&edition_id={edition}')['entries']
    assert len(memory) == 1 and memory[0]['project_id'] == project
    reuse = {'client_id': 'editor', 'expected_sequence': 1, 'expected_parent_revision': 0}
    reuse_path = ed + '/segments/1/reuse'
    forbidden = {**reuse, 'operation_id': 'reuse-private', 'record_id': private_record}
    assert call(editor, 'POST', reuse_path, forbidden, status=404)['code'] == 'NOT_FOUND'
    allowed = {**reuse, 'operation_id': 'reuse-shared', 'record_id': memory[0]['record_id']}
    reused = call(editor, 'POST', reuse_path, allowed)
    assert reused['text'] == 'Shared wording.' and reused['sequence'] == 2
    assert call(owner, 'GET', ed + '/segments/1')['draft'] == reused
    assert call(editor, 'POST', reuse_path, allowed) == reused

    research = call(
        editor, 'POST', path + '/research', research_input(edition, text, 'shared-result', sequence=2)
    )
    assert call(editor, 'GET', path + '/research') == call(owner, 'GET', path + '/research')
    detail = f"/api/research/{research['result_id']}"
    result = call(editor, 'GET', detail)
    assert result['references'] and {r['content']['project_id'] for r in result['references']} == {project}
    pinned = call(editor, 'POST', detail + '/pin')
    assert call(owner, 'GET', path + '/editorial/notes/' + pinned['annotation_id'])['body'] == pinned['body']
    for hidden in (old_detail, private_detail):
        assert editor.get(hidden).status_code == 404
        assert editor.post(hidden + '/pin', headers=USER).status_code == 404
    assert call(editor, 'GET', private_path + '/research') == []
    assert call(editor, 'GET', private_ed + '/policy-drafts', status=404)['code'] == 'NOT_FOUND'
    assert call(editor, 'GET', f'/api/sources/{private_version}', status=404)['code'] == 'ARTIFACT_MISSING'

    # Receipt and library-wide probes use the same signed-in editor that can read the shared draft.
    for key in ('shared-draft', 'reuse-shared', 'shared-result', 'Shared research'):
        receipt = f'/api/operations/{key}'
        assert call(editor, 'GET', receipt) == call(owner, 'GET', receipt)
        assert call(editor, 'GET', receipt)['found']
    assert call(editor, 'GET', '/api/operations/private-draft') == {'found': False, 'result': None}
    settings = {'expected_version': 0, 'data': {'view': 'owner only'}}
    for scope in ('global', project):
        setting = f'/api/settings/{scope}/view'
        call(owner, 'PUT', setting, settings)
        assert call(editor, 'GET', setting) == {'data': {}, 'version': 0}
    owner_backups = call(owner, 'GET', '/api/backups')
    assert (
        call(editor, 'GET', '/api/backups')['preferences']['directory']
        != owner_backups['preferences']['directory']
    )
    assert call(editor, 'GET', '/auth/session')['username'] == 'second'
    artifact = call(owner, 'GET', f'/api/sources/{version}')['manifest_ref']
    assert call(editor, 'GET', f'/api/artifacts/{artifact}', status=404)['code'] == 'ARTIFACT_MISSING'

    issued = app.state.accounts.issue_agent(second, label='Shared editor', library='library', persistent=True)
    agent = {'Authorization': f"Bearer {issued['token']}", 'X-Kanava-Client': 'browser'}
    assert call(editor, 'GET', start_path, actor=agent) == call(owner, 'GET', start_path)
    bibliography = {'operation_id': 'agent-bib', 'expected_version': 0, 'reference': {'title': 'A witness'}}
    refused = call(editor, 'PUT', path + '/bibliography/bib', bibliography, status=403, actor=agent)
    assert refused['code'] == 'HUMAN_EDITOR_REQUIRED'
    assert refused['message'] == 'Sign in as a collaborator to make this change.'
    assert (
        call(editor, 'GET', private_path + '/start-context', status=404, actor=agent)['code'] == 'NOT_FOUND'
    )
    assert (
        call(
            editor,
            'POST',
            ed + '/imported-acceptance',
            {'operation_id': 'agent-import'},
            status=403,
            actor=agent,
        )['code']
        == 'PROJECT_OWNER_REQUIRED'
    )
    assert call(owner, 'DELETE', f'{path}/access/{second}') == {'removed': True}
    assert call(editor, 'GET', '/api/operations/reuse-shared') == {'found': False, 'result': None}
    assert call(editor, 'GET', detail, status=404, actor=agent)['code'] == 'ARTIFACT_MISSING'


def test_editor_uses_project_policy_history_drafts_and_recovery(hosted):
    app, owner, _, second = hosted
    login(owner)
    editor = editor_client(app, second)
    project, edition, _ = create(owner, 'Shared policy')
    private, private_edition, _ = create(owner, 'Private policy')
    ed, path = f'/api/editions/{edition}', f'/api/projects/{project}'
    draft_path = '/api/policy-drafts/editor-draft'
    private_draft = '/api/policy-drafts/private-draft'
    private_policy = {'policy_id': 'private-working', 'name': 'Private working collection', 'scope': 'global'}
    call(
        owner,
        'PUT',
        private_draft,
        {
            'client_id': 'owner',
            'project_id': private,
            'translation_edition_id': private_edition,
            'expected_sequence': 0,
            'policy': private_policy,
        },
        'private-working',
    )
    call(
        owner,
        'PUT',
        '/api/policies/private-library-policy',
        {
            'name': 'Private library collection',
            'scope': 'global',
            'selected_only': True,
        },
        'private-library-policy',
    )
    share(owner, project)

    policy = '/api/policies/shared-terms'
    base = {'name': 'Shared terms', 'scope': 'edition', 'scope_id': edition}
    assert call(editor, 'PUT', policy, base, 'new-edition-policy')['entity_version'] == 1
    assert call(owner, 'GET', policy + '/history') == call(editor, 'GET', policy + '/history')
    assert [use['edition_id'] for use in call(editor, 'GET', policy + '/usage')['editions']] == [edition]
    assert call(editor, 'GET', policy + '/impact') == call(owner, 'GET', policy + '/impact')
    impact_page = call(editor, 'GET', policy + '/impact-page?expected_revision=1')
    assert impact_page['policy_id'] == 'shared-terms' and impact_page['policy_revision'] == 1
    assert call(editor, 'GET', policy + '/revisions/1')['policy']['name'] == base['name']
    assert (
        call(editor, 'POST', policy + '/restore', {'revision': 1, 'expected_revision': 1}, 'restore-terms')[
            'entity_version'
        ]
        == 2
    )
    select = path + '/shared-policies'
    assert (
        call(
            editor,
            'PUT',
            select,
            {'collection_ids': ['private-library-policy'], 'expected_version': 0},
            'no-private-policy',
            status=403,
        )['code']
        == 'PROJECT_OWNER_REQUIRED'
    )
    assert (
        call(editor, 'PUT', select, {'collection_ids': [], 'expected_version': 0}, 'no-shared-policies')[
            'selection_version'
        ]
        == 1
    )

    binding = {'project_id': project, 'translation_edition_id': edition, 'client_id': 'editor'}
    draft = {
        **binding,
        'expected_sequence': 0,
        'policy': {**base, 'policy_id': 'shared-terms', 'revision': 2, 'name': 'Edited terms'},
    }
    assert call(editor, 'PUT', private_draft, draft, 'write-private-draft', status=404)['code'] == 'NOT_FOUND'
    saved = call(editor, 'PUT', draft_path, draft, 'shared-policy-draft')
    assert call(editor, 'GET', draft_path) == call(owner, 'GET', draft_path) == saved
    for suffix in ('policy-drafts', 'policy-recovery-history'):
        assert [row['id'] for row in call(editor, 'GET', f'{ed}/{suffix}')['items']] == ['editor-draft']
    checkpoint = call(editor, 'GET', draft_path + '/checkpoints')['items'][0]['record_id']
    assert call(editor, 'GET', f'{draft_path}/checkpoints/{checkpoint}') == saved
    copy = {**binding, 'expected_sequence': 1}
    copied = call(editor, 'POST', draft_path + '/copy', copy, 'copy-draft')
    recovered = call(
        editor,
        'POST',
        draft_path + '/recover-checkpoint',
        {
            **binding,
            'operation_id': 'recover-draft',
            'record_id': checkpoint,
            'expected_version': 1,
        },
    )
    assert copied['policy'] == recovered['policy'] == saved['policy']
    assert (
        call(
            editor,
            'POST',
            f"/api/policy-drafts/{copied['draft_id']}/discard",
            {
                'client_id': 'editor',
                'expected_sequence': 1,
            },
            'discard-draft',
        )['state']
        == 'discarded'
    )
    action = {'client_id': 'editor', 'expected_sequence': 1}
    preview = call(editor, 'POST', draft_path + '/compare', action, 'compare-draft')
    assert preview['conflicts'] == []
    merged = call(
        editor, 'POST', draft_path + '/merge', {**action, 'preview_id': preview['preview_id']}, 'merge-draft'
    )
    assert merged['sequence'] == 2
    applied = call(editor, 'POST', draft_path + '/apply', {**action, 'expected_sequence': 2}, 'apply-draft')
    assert call(owner, 'GET', policy + '/revisions/3')['policy'] == applied['policy']


def test_editor_reattaches_apparatus_and_registers_source_records(hosted):
    app, owner, first, second = hosted
    login(owner)
    project, edition, version = create(owner, 'Shared source', 'བོད་ ཡིག།')
    path = f'/api/projects/{project}'
    services = app.state.libraries[first, 'library'].state.services
    segment(services, version, 'བོད་ ཡིག།')
    source_id = call(owner, 'GET', path)['project']['selected_source_edition_id']
    editor = editor_client(app, second)
    share(owner, project)
    note_path = path + '/annotations/variant'
    note = {
        'type': 'pedurma',
        'body': 'Variant witness',
        'text_version_id': version,
        'segment_id': 1,
        'start': 0,
        'end': 4,
        'anchor_text': 'བོད་',
        'variants': [{'witness': 'D', 'reading': 'ཆོས་'}],
    }
    call(
        owner, 'PUT', note_path, {'operation_id': 'write-variant', 'expected_revision': 0, 'annotation': note}
    )
    edited = call(
        editor,
        'POST',
        note_path + '/reattach',
        {
            'operation_id': 'move-variant',
            'expected_revision': 1,
            'anchor': note,
            'reason': 'Retain the exact source range.',
        },
    )
    assert edited['annotation_revision'] == 2
    history = call(editor, 'GET', path + '/editorial/variant/history')
    assert [entry['entity_version'] for entry in history['entries']] == [2, 1]
    drafted = call(
        editor,
        'POST',
        note_path + '/variant-draft',
        {
            'operation_id': 'apply-variant',
            'client_id': 'editor',
            'expected_annotation_revision': 2,
            'source_edition_id': source_id,
            'variant_index': 0,
        },
    )
    assert drafted['passages'][0]['text'] == 'ཆོས་ ཡིག།'
    assert (
        call(owner, 'GET', '/api/source-drafts/' + drafted['source_draft_id'])['passages']
        == drafted['passages']
    )

    fixed = call(editor, 'GET', f'/api/editions/{edition}/segments/1')['segment']
    binding = {'text_version_id': version, 'segment_id': 1}
    concordance = {
        'segments': [
            {
                'segment': binding,
                'source_sha256': fixed['source_sha256'],
                'records': [
                    {
                        'id': 'witness-a',
                        'kind': 'print_annotation',
                        'url': 'https://example.test/folio',
                        'sha256': 'a' * 64,
                        'quotes': {'carrier': 'བོད་'},
                        'source_scope': 'Printed witness',
                    }
                ],
            }
        ]
    }
    records = path + '/concordance/records'
    assert call(editor, 'POST', records, concordance)['updated_segments'] == 1
    assert call(owner, 'POST', records, concordance)['updated_segments'] == 0

    document = call(
        owner,
        'POST',
        path + '/publication-documents',
        {
            'source_edition_id': source_id,
            'layout': 'source',
        },
        'publication-doc',
    )
    publication = call(
        owner,
        'POST',
        path + '/publications',
        {
            'document_id': document['document_id'],
            'formats': ['text'],
        },
        'saved-publication',
    )
    saved_url = '/api/publications/' + publication['publication_id']
    assert (
        call(editor, 'DELETE', saved_url, operation='editor-delete', status=403)['code']
        == 'PROJECT_OWNER_REQUIRED'
    )
    assert call(owner, 'DELETE', saved_url, operation='owner-delete')['deleted']


def test_editor_and_agent_record_external_review_through_the_shared_project(hosted):
    app, owner, first, second = hosted
    login(owner)
    project, edition, version = create(owner, 'Shared review')
    path = f'/api/projects/{project}'
    services = app.state.libraries[first, 'library'].state.services
    segment(services, version, 'ཆོས།')
    editor = editor_client(app, second)
    share(owner, project)
    call(
        editor,
        'PUT',
        f'/api/editions/{edition}/segments/1/draft',
        {
            'operation_id': 'draft-for-review',
            'client_id': 'editor',
            'expected_sequence': 0,
            'expected_parent_revision': 0,
            'text': 'Draft error.',
        },
    )
    issued = app.state.accounts.issue_agent(
        second, label='External reviewer', library='library', persistent=True
    )
    agent = {'Authorization': f"Bearer {issued['token']}", 'X-Kanava-Client': 'agent-cli'}
    started = call(
        editor,
        'POST',
        path + '/review-runs',
        {
            'operation_id': 'shared-run',
            'label': 'Software fixture',
            'translation_edition_id': edition,
            'expected_text_version_id': version,
            'lead_reviewer_id': 'lead',
            'checker_ids': ['checker'],
            'edit_authority': 'draft_corrections',
        },
        actor=agent,
    )
    run = '/api/review-runs/' + started['run_id']
    scope = run + '/segments/1'
    assert call(editor, 'GET', path + '/review-runs') == call(owner, 'GET', path + '/review-runs')
    owner_session = call(
        owner,
        'POST',
        run + '/sessions',
        {
            'operation_id': 'owner-session',
            'reviewer_id': 'lead',
            'external_session_id': 'owner-execution',
            'tool': 'pytest',
            'execution_evidence': 'Synthetic review protocol test.',
        },
    )
    assert (
        call(
            editor,
            'PUT',
            f"{run}/sessions/{owner_session['session_id']}/usage",
            {
                'operation_id': 'other-account-usage',
                'external_session_id': 'owner-execution',
                'expected_version': 0,
                'complete': True,
                'usage': {'input_tokens': 10, 'output_tokens': 5},
            },
            status=403,
            actor=agent,
        )['code']
        == 'REVIEW_IDENTITY_FORBIDDEN'
    )

    def review_context(reviewer, purpose='review'):
        session = call(
            editor,
            'POST',
            run + '/sessions',
            {
                'operation_id': reviewer + '-session',
                'reviewer_id': reviewer,
                'external_session_id': reviewer,
                'tool': 'pytest',
                'execution_evidence': 'Synthetic review protocol test.',
            },
            actor=agent,
        )
        assert session['account_id'] == second and session['reviewer_kind'] == 'external_agent'
        call(
            editor,
            'PUT',
            f"{run}/sessions/{session['session_id']}/usage",
            {
                'operation_id': reviewer + '-usage',
                'external_session_id': reviewer,
                'expected_version': 0,
                'complete': True,
                'usage': {'input_tokens': 10, 'output_tokens': 5},
            },
            actor=agent,
        )
        item = call(editor, 'GET', run + '/status')['items'][0]
        opened = call(
            editor,
            'POST',
            scope + '/contexts',
            {
                'operation_id': reviewer + '-context',
                'session_id': session['session_id'],
                'purpose': purpose,
                'expected_binding': item['current_binding'],
                'expected_subject_ref': item['subject_ref'] if purpose == 'verification' else None,
            },
            actor=agent,
        )
        context = '/api/review-contexts/' + opened['context_id']
        early = {'operation_id': reviewer + '-reveal', 'stage': 'reveal'}
        assert (
            call(editor, 'POST', context + '/pages', early, status=409, actor=agent)['code']
            == 'REVIEW_SOURCE_FIRST'
        )
        source = call(
            editor,
            'POST',
            context + '/pages',
            {'operation_id': reviewer + '-source', 'stage': 'source'},
            actor=agent,
        )
        assert source['next_offset'] is None and all(part['source_first'] for part in source['items'])
        call(
            editor,
            'POST',
            context + '/reading',
            {
                'operation_id': reviewer + '-reading',
                'initial_analysis': 'Synthetic source reading.',
                'prior_exposure': 'none_declared',
            },
            actor=agent,
        )
        assert call(editor, 'POST', context + '/pages', early, actor=agent)['next_offset'] is None
        return item, opened['context_id'], session['session_id']

    item, context, session = review_context('lead')
    review = {
        'question': 'What is the fixture bound to?',
        'alternatives': 'No substantive alternatives evaluated.',
        'evidence': 'Exact fixed source is supplied as source_1.',
        'decision': 'Exercise an exact synthetic correction.',
        'confidence': 0.7,
        'severity': 'none',
        'cited_reference_ids': ['source_1'],
    }
    recorded = call(
        editor,
        'PUT',
        scope + '/review',
        {
            **review,
            'operation_id': 'shared-decision',
            'context_id': context,
            'expected_version': item['entity_version'],
            'outcome': 'correct',
            'exact_edit': {'start': 6, 'end': 11, 'old_text': 'error', 'new_text': 'correction'},
        },
        actor=agent,
    )
    corrected = call(
        editor,
        'POST',
        scope + '/corrections',
        {
            'operation_id': 'shared-correction',
            'session_id': session,
            'expected_version': 1,
            'expected_binding': recorded['currentness']['current_binding'],
        },
        actor=agent,
    )
    assert corrected['draft']['text'] == 'Draft correction.'
    item, context, _ = review_context('checker', 'verification')
    checked = call(
        editor,
        'POST',
        scope + '/verifications',
        {
            **review,
            'operation_id': 'shared-verification',
            'context_id': context,
            'expected_version': item['entity_version'],
            'outcome': 'verified',
        },
        actor=agent,
    )
    assert checked['record']['independently_verified']
    record = '/api/review-records/' + recorded['record_id']
    assert call(owner, 'GET', record) == call(editor, 'GET', record)
    assert call(owner, 'GET', '/api/operations/shared-correction')['result'] == corrected
