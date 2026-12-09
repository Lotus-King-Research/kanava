"""Draft phonetics preserve exact source ownership and human acceptance boundaries."""

import pytest
from fastapi.testclient import TestClient
from test_backups import completed, upload

from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.completion_contracts import (
    PhoneticCandidateAccept,
    PhoneticDraftCommit,
    PhoneticDraftRecover,
    PhoneticDraftSave,
    PhoneticExceptionsSave,
)
from kanava.contracts import PhoneticEdit, PhoneticException
from kanava.errors import KanavaError
from scripts.serve_test import seed


@pytest.fixture
def phonetic_work(tmp_path):
    s = Services(tmp_path / 'library')
    p = seed(s)
    source_id = p['source_edition']['source_edition_id']
    version_id = p['source_edition']['active_text_version_id']
    initial = s.phonetics.generate(source_id, 1)
    return s, p, source_id, version_id, initial


def save_request(version_id, revision, text='Corrected KVP text.', expected=0, op='draft', client='one'):
    return PhoneticDraftSave(
        operation_id=op,
        client_id=client,
        text_version_id=version_id,
        expected_version=expected,
        base_revision=revision,
        text=text,
        reason='Explicit phonetic correction.',
    )


@pytest.mark.parametrize('blank_field', ['text', 'reason'])
def test_direct_phonetic_correction_rejects_whitespace_without_changing_revision(phonetic_work, blank_field):
    s, _, source_id, version_id, initial = phonetic_work
    app = create_app(s.workspace.repo.directory, enable_workers=False, allowed_hosts=['testserver'])
    path = f'/api/source-editions/{source_id}/phonetics/1'
    body = {
        'operation_id': 'direct-correction',
        'expected_revision': initial.revision,
        'text': ' Corrected phonetics.\n',
        'reason': ' Corrected after reading. ',
    }
    with TestClient(app, headers={'X-Kanava-Client': 'test'}) as client:
        params = {'text_version_id': version_id}
        response = client.put(path, params=params, json={**body, blank_field: ' \t\r\n\u00a0'})
        assert response.status_code == 422
        assert response.json()['code'] == 'SCHEMA_INVALID'
        assert client.get(path).json()['revision'] == initial.model_dump()

        accepted = client.put(path, params=params, json=body).raise_for_status().json()
        assert accepted['parent_revision'] == initial.revision
        assert accepted['output_text'] == body['text'] and accepted['change_reason'] == body['reason']
        assert client.put(path, params=params, json=body).raise_for_status().json() == accepted


def test_phonetic_draft_saves_empty_or_incomplete_text_without_accepting_it(phonetic_work):
    s, p, source_id, version_id, initial = phonetic_work
    request = save_request(version_id, initial.revision, text='')
    saved = s.phonetic_editing.save(source_id, 1, request)
    assert s.phonetic_editing.save(source_id, 1, request) == saved
    state = s.phonetic_editing.state(source_id, 1, version_id, 'one')
    assert state['draft']['text'] == '' and state['current']['revision'] == initial.revision
    with pytest.raises(KanavaError, match='nonblank'):
        s.phonetic_editing.commit(
            source_id,
            1,
            PhoneticDraftCommit(
                operation_id='empty-accept', client_id='one', text_version_id=version_id, expected_version=1
            ),
        )
    assert (
        Services(s.workspace.repo.directory).phonetic_editing.state(source_id, 1, version_id, 'one')['draft'][
            'text'
        ]
        == ''
    )


def test_acceptance_is_atomic_replay_safe_and_never_marks_translation_ready(phonetic_work):
    s, p, source_id, version_id, initial = phonetic_work
    s.phonetic_editing.save(source_id, 1, save_request(version_id, initial.revision, text='é 😀 KVP\r\n'))
    request = PhoneticDraftCommit(
        operation_id='accept', client_id='one', text_version_id=version_id, expected_version=1
    )
    accepted = s.phonetic_editing.commit(source_id, 1, request)
    assert s.phonetic_editing.commit(source_id, 1, request) == accepted
    assert accepted['revision']['output_text'] == 'é 😀 KVP\r\n'
    assert accepted['revision']['origin'] == 'human' and accepted['draft']['state'] == 'applied'
    with s.workspace.repo.connection() as db:
        assert not db.execute('SELECT 1 FROM ready').fetchone()
        assert s.workspace.repo.load(db, initial.phonetic_revision_id)['output_text'] == initial.output_text
        assert db.execute('SELECT count(*) FROM heads').fetchone()[0] == 8
    audit_database(s.workspace.repo.path)


def test_phonetic_draft_recovery_route_requires_the_compared_revision(phonetic_work):
    s, p, source_id, version_id, initial = phonetic_work
    s.phonetic_editing.save(source_id, 1, save_request(version_id, initial.revision))
    current = s.phonetics.edit(
        source_id,
        1,
        PhoneticEdit(
            expected_revision=initial.revision,
            text='Another saved correction.',
            reason='Other explicit edit.',
            operation_id='other',
        ),
        text_version_id=version_id,
    )
    newer = s.phonetic_editing.save(
        source_id,
        1,
        save_request(version_id, initial.revision, text='Retained later typing.', expected=1, op='later'),
    )
    with pytest.raises(KanavaError, match='Compare'):
        s.phonetic_editing.commit(
            source_id,
            1,
            PhoneticDraftCommit(
                operation_id='stale-accept', client_id='one', text_version_id=version_id, expected_version=2
            ),
        )
    recover = PhoneticDraftRecover(
        operation_id='recover',
        client_id='two',
        text_version_id=version_id,
        expected_version=0,
        expected_head_revision=current['revision'],
        recovery_draft_id=newer['draft_id'],
        expected_recovery_version=2,
    )
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    path = f'/api/source-editions/{source_id}/phonetics/1/draft/recover'
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        body = recover.model_dump()
        refused = client.post(path, json={**body, 'expected_head_revision': initial.revision})
        assert (refused.status_code, refused.json()['code']) == (409, 'REVISION_CONFLICT')
        recovered = client.post(path, json=body).raise_for_status().json()
    assert recovered['text'] == 'Retained later typing.' and recovered['base_revision'] == current['revision']
    assert recovered['recovered_from_ref']
    assert (
        s.phonetic_editing.state(source_id, 1, version_id, 'one')['draft']['base_revision']
        == initial.revision
    )
    with pytest.raises(KanavaError):
        s.phonetic_editing.save(source_id, 1, save_request('wrong-version', initial.revision))
    audit_database(s.workspace.repo.path)


def test_phonetic_exceptions_route_and_explicit_engine_candidate_adoption(phonetic_work):
    s, p, source_id, version_id, initial = phonetic_work
    current = s.phonetics.edit(
        source_id,
        1,
        PhoneticEdit(
            expected_revision=initial.revision,
            text='Protected human rendering.',
            reason='Protected.',
            operation_id='human',
        ),
        text_version_id=version_id,
    )
    save = PhoneticExceptionsSave(
        operation_id='exceptions',
        text_version_id=version_id,
        expected_version=0,
        entries=[PhoneticException(entry_id='name', source='བོད་', phonetic='special')],
    )
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    path = f'/api/source-editions/{source_id}/phonetic-exceptions'
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        body = save.model_dump()
        stored = client.put(path, json=body).raise_for_status().json()
        assert stored == {'version': 1, 'entries': body['entries']}
        refused = client.put(
            path,
            json={
                **body,
                'operation_id': 'duplicate',
                'expected_version': 1,
                'entries': [body['entries'][0], {**body['entries'][0], 'entry_id': 'duplicate'}],
            },
        )
        assert (refused.status_code, refused.json()['code']) == (422, 'SCHEMA_INVALID')
        assert client.get(path, params={'text_version_id': version_id}).raise_for_status().json() == stored
    candidate = s.phonetics.generate(source_id, 1)
    state = s.phonetic_editing.state(source_id, 1, version_id, 'one')
    assert state['current']['output_text'] == current['output_text']
    proposed = next(
        c for c in state['candidates'] if c['phonetic_revision_id'] == candidate.phonetic_revision_id
    )
    assert proposed['output_text'] == candidate.output_text
    accepted = s.phonetic_editing.accept_candidate(
        source_id,
        1,
        PhoneticCandidateAccept(
            operation_id='adopt',
            text_version_id=version_id,
            expected_revision=current['revision'],
            candidate_id=proposed['candidate_id'],
            reason='Reviewed the exact proposed rendering.',
        ),
    )
    assert accepted['output_text'] == candidate.output_text and accepted['origin'] == 'human'
    audit_database(s.workspace.repo.path)


def test_portable_restore_recovers_phonetic_drafts_without_new_acceptance(phonetic_work, tmp_path):
    s, p, source_id, version_id, initial = phonetic_work
    s.phonetic_editing.save(source_id, 1, save_request(version_id, initial.revision))
    archive = completed(s.backups, s.backups.enqueue('phonetic-backup'))
    target = tmp_path / 'restored'
    completed(
        s.backups,
        s.backups.enqueue(
            'phonetic-restore', upload_id=upload(s.backups, archive['archive_path']), destination=str(target)
        ),
    )
    restored = Services(target)
    state = restored.phonetic_editing.state(source_id, 1, version_id, 'fresh-browser')
    assert state['draft'] is None and len(state['recoverable']) == 1
    assert state['current']['revision'] == initial.revision
    assert restored.phonetic_editing.draft(state['recoverable'][0]['id'])['text'] == 'Corrected KVP text.'
    audit_database(restored.workspace.repo.path)
