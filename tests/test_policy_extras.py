"""Guideline preset provenance and portable policy checkpoint recovery."""

import json

import pytest
from fastapi.testclient import TestClient
from test_backups import completed, upload

from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.completion_contracts import (
    GuidelinePresetSave,
    PolicyCheckpointRecover,
    PresetDraftUse,
)
from kanava.contracts import Guidelines, PolicyDraftAction, PolicyDraftContent, PolicyDraftSave
from kanava.errors import KanavaError
from scripts.serve_test import seed


@pytest.fixture
def policy_work(tmp_path):
    services = Services(tmp_path / 'library')
    data = seed(services)
    pid, eid = data['project']['project_id'], data['editions'][0]['translation_edition_id']
    policy = PolicyDraftContent(
        policy_id='test-policy',
        name='Working instructions',
        scope='project',
        scope_id=pid,
        guidelines=Guidelines(translation='Faithful modern prose.'),
    )
    request = PolicyDraftSave(
        client_id='test', project_id=pid, translation_edition_id=eid, expected_sequence=0, policy=policy
    )
    draft = services.policy_drafts.save('test-draft', request, 'first-draft')
    return services, pid, eid, request, draft


def test_guideline_presets_are_versioned_and_do_not_apply_policy(policy_work):
    s, pid, eid, request, draft = policy_work
    guides = Guidelines(translation='Preserve every qualification.', style='')
    save = GuidelinePresetSave(
        operation_id='preset', expected_version=0, name='Faithful prose', guidelines=guides
    )
    preset = s.policy_extras.save_preset('preset', save)
    assert s.policy_extras.save_preset('preset', save) == preset
    assert preset['guidelines']['style'] == ''
    with s.workspace.repo.connection() as db:
        assert not db.execute("SELECT 1 FROM entities WHERE kind='policy'").fetchone()
        assert not db.execute('SELECT 1 FROM ready').fetchone()
    with pytest.raises(KanavaError):
        s.policy_extras.save_preset(
            'preset', save.model_copy(update={'operation_id': 'stale', 'name': 'Stale edit'})
        )
    retired = s.policy_extras.save_preset(
        'preset', save.model_copy(update={'operation_id': 'retire', 'expected_version': 1, 'active': False})
    )
    assert retired['entity_version'] == 2 and not retired['active']
    assert s.policy_extras.presets(limit=1)['items'][0]['preset_ref']


def test_preset_use_requires_exact_saved_draft_and_revision(policy_work):
    s, pid, eid, request, draft = policy_work
    preset = s.policy_extras.save_preset(
        'preset',
        GuidelinePresetSave(operation_id='preset', name='Exact draft', guidelines=request.policy.guidelines),
    )
    use = PresetDraftUse(
        operation_id='use', client_id='test', expected_sequence=1, preset_id='preset', preset_revision=1
    )
    result = s.policy_extras.preset_use('test-draft', use)
    assert result['preset_ref'] and result['sequence'] == 1
    assert s.policy_extras.preset_use('test-draft', use) == result
    altered = request.policy.model_copy(update={'guidelines': Guidelines(style='Different wording.')})
    s.policy_drafts.save(
        'test-draft', request.model_copy(update={'expected_sequence': 1, 'policy': altered}), 'second'
    )
    with pytest.raises(KanavaError, match='exact reviewed preset'):
        s.policy_extras.preset_use(
            'test-draft', use.model_copy(update={'operation_id': 'wrong', 'expected_sequence': 2})
        )
    with pytest.raises(KanavaError):
        s.policy_extras.preset_use(
            'test-draft', use.model_copy(update={'operation_id': 'wrong-owner', 'client_id': 'other'})
        )
    assert preset['guidelines'] == request.policy.guidelines.model_dump()
    audit_database(s.workspace.repo.path)


def test_preset_import_route_retains_exact_original_utf8_and_rejects_unknown_fields(policy_work):
    s, *_ = policy_work
    raw = '\ufeff' + json.dumps(
        {
            'schema_version': 1,
            'name': 'Imported',
            'guidelines': {'translation': 'བོད་\r\n é 😀', 'style': '', 'terminology': '', 'context': ''},
        },
        ensure_ascii=False,
    )
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    body = {'operation_id': 'import', 'text': raw, 'filename': '../preset.json'}
    path = '/api/guideline-presets/import'
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        imported = client.post(path, json=body).raise_for_status().json()
        assert client.get(
            f"/api/artifacts/{imported['import_ref']}"
        ).raise_for_status().content == raw.encode('utf-8')
        assert client.post(path, json=body).raise_for_status().json() == imported
        bad = json.dumps({'name': 'Bad', 'guidelines': {}, 'hidden': 'ignored?'})
        refused = client.post(path, json={**body, 'operation_id': 'bad', 'text': bad})
        assert (refused.status_code, refused.json()['code']) == (422, 'SCHEMA_INVALID')
    assert imported['import_filename'] == 'preset.json'
    assert imported['guidelines']['translation'] == 'བོད་\r\n é 😀'
    audit_database(s.workspace.repo.path)


def test_discarded_and_applied_checkpoints_recover_as_new_unapplied_drafts(policy_work):
    s, pid, eid, request, draft = policy_work
    first = s.policy_extras.checkpoints('test-draft')['items'][0]
    s.policy_drafts.action(
        'test-draft', PolicyDraftAction(client_id='test', expected_sequence=1), 'discard', 'discard'
    )
    history = s.policy_extras.history_list(eid)
    assert history['items'][0]['state'] == 'discarded'
    recover = PolicyCheckpointRecover(
        operation_id='recover',
        client_id='new-client',
        project_id=pid,
        translation_edition_id=eid,
        record_id=first['record_id'],
        expected_version=2,
    )
    copied = s.policy_extras.recover('test-draft', recover)
    assert copied['state'] == 'active' and copied['sequence'] == 1 and copied['draft_id'] != 'test-draft'
    assert copied['recovered_from_ref'] and copied['client_id'] == 'new-client'
    assert copied['policy'] == draft['policy']
    assert s.policy_extras.recover('test-draft', recover) == copied
    applied = s.policy_drafts.action(
        copied['draft_id'],
        PolicyDraftAction(client_id='new-client', expected_sequence=1),
        'apply-copy',
        'apply',
    )
    assert applied['policy']['revision'] == 1
    applied_checkpoint = s.policy_extras.checkpoints(copied['draft_id'])['items'][0]
    recovered = s.policy_extras.recover(
        copied['draft_id'],
        recover.model_copy(
            update={
                'operation_id': 'recover-applied',
                'record_id': applied_checkpoint['record_id'],
                'expected_version': 2,
            }
        ),
    )
    assert recovered['state'] == 'active' and recovered['applied_result_ref'] is None
    assert recovered['applied_from_sequence'] is None
    with s.workspace.repo.connection() as db:
        assert s.workspace.repo.entity(db, request.policy.policy_id, kind='policy')[0]['revision'] == 1
        assert not db.execute('SELECT 1 FROM ready').fetchone()
    audit_database(s.workspace.repo.path)


def test_checkpoint_pages_and_stale_recovery_fail_safely(policy_work):
    s, pid, eid, request, draft = policy_work
    old = s.policy_extras.checkpoints('test-draft')
    s.policy_drafts.save(
        'test-draft',
        request.model_copy(
            update={'expected_sequence': 1, 'policy': request.policy.model_copy(update={'name': 'Updated'})}
        ),
        'update',
    )
    page = s.policy_extras.checkpoints('test-draft', limit=1)
    assert page['items'][0]['draft_sequence'] == 2 and page['next_before']
    earlier = s.policy_extras.checkpoints('test-draft', before=page['next_before'], limit=1)
    assert earlier['items'][0]['draft_sequence'] == 1 and earlier['next_before'] is None
    with pytest.raises(KanavaError, match='history changed'):
        s.policy_extras.recover(
            'test-draft',
            PolicyCheckpointRecover(
                operation_id='stale',
                client_id='test',
                project_id=pid,
                translation_edition_id=eid,
                record_id=old['items'][0]['record_id'],
                expected_version=1,
            ),
        )
    second = seed(s, title='Other', operation_id='other')
    with pytest.raises(KanavaError):
        s.policy_extras.recover(
            'test-draft',
            PolicyCheckpointRecover(
                operation_id='other-project',
                client_id='test',
                project_id=second['project']['project_id'],
                translation_edition_id=second['editions'][0]['translation_edition_id'],
                record_id=old['items'][0]['record_id'],
                expected_version=2,
            ),
        )


def test_portable_backup_contains_presets_and_discarded_draft_history(policy_work, tmp_path):
    s, pid, eid, request, draft = policy_work
    preset = s.policy_extras.save_preset(
        'preset',
        GuidelinePresetSave(operation_id='preset', name='Portable', guidelines=request.policy.guidelines),
    )
    s.policy_drafts.action(
        'test-draft', PolicyDraftAction(client_id='test', expected_sequence=1), 'discard', 'discard'
    )
    archive = completed(s.backups, s.backups.enqueue('policy-extra-backup'))
    destination = tmp_path / 'restored'
    completed(
        s.backups,
        s.backups.enqueue(
            'policy-extra-restore',
            upload_id=upload(s.backups, archive['archive_path']),
            destination=str(destination),
        ),
    )
    restored = Services(destination)
    assert restored.policy_extras.presets()['items'][0]['guidelines'] == preset['guidelines']
    assert restored.policy_extras.history_list(eid)['items'][0]['state'] == 'discarded'
    assert len(restored.policy_extras.checkpoints('test-draft')['items']) == 2
    audit_database(restored.workspace.repo.path)
