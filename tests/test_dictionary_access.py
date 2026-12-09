import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import ResearchInput, SegmentProposal
from kanava.dictionary_access import NO_DICTIONARIES, execution_policy
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.policy_matching import PolicyMatcher
from kanava.review_prompt import _policy
from tests.test_dictionaries import catalog_files, tsv


@pytest.fixture
def library(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    s = app.state.services
    data = tsv([('ཆོས་', 'First definition.'), ('ཆོས་', 'Second definition.')])
    catalog_csv, tree = catalog_files(data, ('first', 'second'))
    with s.workspace.repo.transaction() as db:
        catalog = s.dictionaries.store_catalog(db, catalog_csv, tree, activate=True)
    path = s.dictionaries.files.temporary()
    path.write_bytes(data)
    sha, _ = s.dictionaries.files.put(path)
    for label in ('first', 'second'):
        s.dictionaries.install(catalog.catalog_id, label, 0, raw_import_sha=sha)
    with TestClient(
        app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'dictionary-user'}
    ) as client:
        yield client, s


def choose(client, scope, sources, version=0, **kwargs):
    return client.put(
        f'/api/settings/{scope}/reference_dictionaries',
        json={'expected_version': version, 'data': {'sources': sources}},
        **kwargs,
    )


def project(client, sources=(), operation='project'):
    return client.post(
        '/api/projects',
        headers={'X-Operation-Id': operation},
        json={'text': 'ཆོས་', 'auto_process': False, 'reference_dictionaries': list(sources)},
    )


def test_setup_defaults_deny_and_requires_organization_permission(library):
    client, _ = library
    assert project(client, ['first']).status_code == 403
    assert client.get('/api/projects').json() == []
    assert choose(client, 'global', ['unknown']).status_code == 422
    assert choose(client, 'global', ['first', 'first']).status_code == 422
    assert choose(client, 'global', ['first']).status_code == 200
    response = project(client, ['first'])
    assert response.status_code == 200
    pid = response.json()['project']['project_id']
    access = client.get('/api/dictionaries/access', params={'project_id': pid}).json()
    assert access['allowed_sources'] == ['first']
    assert [source['label'] for source in access['sources']] == ['first']
    empty = project(client, operation='empty').json()
    eid = empty['editions'][0]['translation_edition_id']
    policy = client.get(f'/api/editions/{eid}/policy-context').json()['effective']
    assert policy['reference_dictionaries']['instructions'] == NO_DICTIONARIES
    assert 'separately installed' in policy['reference_dictionaries']['organization_glossary']
    assert choose(client, pid, ['second'], 1).status_code == 403
    assert choose(client, pid, [], 0).status_code == 409


def test_agent_lookup_is_scoped_and_cannot_bypass_with_preferences_or_glossary_search(library):
    client, s = library
    choose(client, 'global', ['first', 'second']).raise_for_status()
    created = project(client, ['first']).json()
    pid = created['project']['project_id']
    eid = created['editions'][0]['translation_edition_id']
    agent = {'X-Kanava-Client': 'agent-cli'}
    client.put(
        '/api/settings/global/dictionary_preferences',
        json={'expected_version': 0, 'data': {'selected_sources': ['second']}},
    ).raise_for_status()
    assert client.get('/api/dictionaries/lookup', params={'q': 'chos'}, headers=agent).status_code == 403
    query = {'q': 'chos', 'project_id': pid, 'limit': 1}
    page = client.get('/api/dictionaries/lookup', params=query, headers=agent).json()
    assert page['matched'] == 2 and page['next_offset'] == 1
    assert {row['source_label'] for row in page['entries']} == {'first'}
    assert (
        client.get(
            '/api/dictionaries/lookup', params={**query, 'sources': 'second'}, headers=agent
        ).status_code
        == 403
    )
    # Human lookup preferences still work independently of agent permissions.
    assert {
        row['source_label']
        for row in client.get('/api/dictionaries/lookup', params={'q': 'chos'}).json()['entries']
    } == {'second'}
    search = f'/api/projects/{pid}/glossary/search'
    page = client.get(search, params={'edition_id': eid, 'query': 'chos'}, headers=agent).json()
    assert {row['source_label'] for row in page['entries']} == {'first'}
    assert (
        client.get(
            search, params={'edition_id': eid, 'collection': 'padma:second'}, headers=agent
        ).status_code
        == 403
    )
    assert choose(client, 'global', ['first'], 1, headers=agent).status_code == 403
    assert choose(client, pid, ['second'], 1, headers=agent).status_code == 403
    choose(client, 'global', [], 1).raise_for_status()
    assert client.get('/api/dictionaries/lookup', params=query, headers=agent).json()['entries'] == []
    with s.workspace.repo.connection() as db:
        assert s.workspace.repo.setting(db, pid, 'reference_dictionaries')[0]['sources'] == ['first']


def test_research_and_model_policies_follow_permissions_and_queued_research_rechecks_them(library):
    client, s = library
    choose(client, 'global', ['first']).raise_for_status()
    created = project(client, ['first']).json()
    pid, eid = created['project']['project_id'], created['editions'][0]['translation_edition_id']
    version = created['source_edition']['active_text_version_id']
    r = s.workspace.repo
    with r.transaction() as db:
        ref = r.artifact(db, {'actor': 'dictionary permission test'})
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text='ཆོས་',
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )
    s.projects.tokenize(version, 1, ['ཆོས་'], ref)
    request = s.translations.prepare([eid], 1, 'translation-with-permissions')
    with r.connection() as db:
        context = r.document(db, request.context_snapshot_ref)
        rules = next(iter(context['policy_documents'].values()))
        assert rules['reference_dictionaries']['allowed_sources'] == ['first']
        retained = s.policies.effective(db, s.workspace.edition(db, eid))
        projected, _ = _policy(retained, ['ཆོས་'], [])
        assert projected['reference_dictionaries'] == rules['reference_dictionaries']
        original_fingerprint = s.policies.fingerprint(retained, 'ཆོས་')
        matcher = PolicyMatcher(retained)
        assert matcher.fingerprint('ཆོས་') == original_fingerprint

    def research(operation):
        result = s.research.prepare(
            pid,
            ResearchInput(
                operation_id=operation,
                action='lookup_word',
                translation_edition_id=eid,
                segment_id=1,
                side='source',
                start=0,
                end=4,
                selected_text='ཆོས་',
                base_text_sha256=digest('ཆོས་'),
                expected_revision=0,
                expected_draft_sequence=0,
            ),
        )
        with r.connection() as db:
            return r.document(db, r.load(db, result['request_id'])['context_ref'])

    queued = research('enabled-research')
    entries = [row for row in queued['supplied_references'] if row['kind'] == 'dictionary_entry']
    assert len(entries) == 2 and {row['content']['source_label'] for row in entries} == {'first'}
    choose(client, 'global', [], 1).raise_for_status()
    with r.connection() as db:
        with pytest.raises(KanavaError, match='permissions changed'):
            execution_policy(r, db, pid, queued)
        current = s.policies.effective(db, s.workspace.edition(db, eid))
        assert s.policies.fingerprint(current, 'ཆོས་') != original_fingerprint
        assert not matcher.equivalent(PolicyMatcher(current), 'ཆོས་')
        assert execution_policy(r, db, pid, {})['instructions'] == NO_DICTIONARIES
    assert not any(
        row['kind'] == 'dictionary_entry' for row in research('disabled-research')['supplied_references']
    )
