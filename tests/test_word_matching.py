(
    """Word matching is the project's own setting, chosen at setup and switchable later.\n"""
    "\n"
    "Off: a passage is accepted, marked Ready (by a human) and carried across a source checkpoint without "
    "word links,\n"
    "translation is asked for none, and imported English is accepted without any model call. On is the "
    "default, and\n"
    "every existing project keeps it."
)

import json

import pytest
from conftest import retain_execution
from fastapi.testclient import TestClient
from test_carry_forward import PASSAGES, child_of, correct, translate
from test_imported_acceptance import build_package, imported, start
from test_research_memory import library as library  # noqa: F401  (fixture)

from kanava import agent_cli, source_tokenization
from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.contracts import (
    DraftCommit,
    DraftSave,
    ProcessingSettings,
    ProjectCreate,
    ProjectPipelineUpdate,
    PublicationRequest,
    ReadyInput,
    SegmentProposal,
    TranslationResponse,
)
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.pipeline import NO_WORD_LINKS, Pipeline
from kanava.storage import AUDIT_ACTOR, identity
from scripts.imported_fixture import AlignCli
from tests.test_pipeline import FixtureCli


def switch(s, project_id, enabled):
    return s.management.update_pipeline(
        project_id,
        ProjectPipelineUpdate(operation_id=identity('switch_'), stage='word_matching', enabled=enabled),
    )


def project(s, *, word_matching, passages=PASSAGES[:2], tokenized=None):
    """A segmented project; ``tokenized`` lists the passages that already have their word grouping."""
    result = s.projects.create(
        ProjectCreate(title='Words', text='\n\n'.join(t for t, _ in passages), word_matching=word_matching),
        identity('import_'),
    )
    version = result['source_edition']['active_text_version_id']
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {'actor': 'test fixture'})
        db.execute("UPDATE jobs SET state='cancelled'")
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text=t,
                type='verse',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for t, _ in passages
        ],
        ref,
    )
    for segment_id, (_, chunks) in enumerate(passages, 1):
        if tokenized is None or segment_id in tokenized:
            s.projects.tokenize(version, segment_id, chunks, ref)
    return result


def edit(s, eid, segment_id, text):
    state = s.editor.state(eid, segment_id)
    return s.editor.save(
        eid,
        segment_id,
        DraftSave(
            client_id='test',
            operation_id=identity('save_'),
            text=text,
            expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
            expected_parent_revision=state['head']['revision'] if state['head'] else 0,
        ),
    )


def accept(s, eid, segment_id):
    state = s.editor.state(eid, segment_id)
    return s.editor.commit(
        eid,
        segment_id,
        DraftCommit(
            operation_id=identity('commit_'),
            reason='Edit',
            expected_sequence=state['draft']['sequence'],
            expected_parent_revision=state['head']['revision'] if state['head'] else 0,
        ),
    )


def jobs(s, kind):
    with s.workspace.repo.connection() as db:
        return [
            dict(row)
            for row in db.execute('SELECT id,state,payload FROM jobs WHERE kind=?', (kind,)).fetchall()
        ]


def unlinked_translation(s, editions, segment_id, text):
    """A translation answer with no word links, as a model returns when word matching is off."""
    request = s.translations.prepare(
        [e['translation_edition_id'] for e in editions], segment_id, identity('request_')
    )
    response = TranslationResponse.model_validate(
        {
            'request_id': request.request_id,
            'text_version_id': request.text_version_id,
            'target_segment_id': segment_id,
            'source_token_snapshot_id': request.source_token_snapshot_id,
            'outputs': [
                {
                    'translation_edition_id': t.translation_edition_id,
                    'target_language': t.target_language,
                    'target_text': text,
                    'alignment': [],
                    'translation_issues': [],
                }
                for t in request.edition_targets
            ],
        }
    )
    return s.translations.commit(
        request.request_id, retain_execution(s.workspace, request, response), response, retain_unaligned=True
    )


def test_setting_is_chosen_at_setup_switchable_and_absent_from_existing_projects(
    tmp_path, monkeypatch, capsys
):
    app = create_app(tmp_path / 'library', enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Kanava-Client': 'kanava-test'}) as client:

        def create(**options):
            response = client.post(
                '/api/projects',
                headers={'X-Operation-Id': identity('create_')},
                json={'title': 'Words', 'text': 'བོད་ ཡིག།', **options},
            )
            assert response.status_code == 200, response.text
            return response.json()['project']

        default = create()
        assert default['word_matching'] is False
        assert client.get(f"/api/projects/{default['project_id']}/pipeline").json()['word_matching'] is False
        for enabled in (create(include_word_translation=True), create(word_matching=True)):
            assert 'word_matching' not in enabled
            assert (
                client.get(f"/api/projects/{enabled['project_id']}/pipeline").json()['word_matching'] is True
            )
        assert create(include_word_translation=True, word_matching=False)['word_matching'] is False
        off = create(word_matching=False, fully_automatic=True)
        assert off['word_matching'] is False
        settings = client.get(f"/api/projects/{off['project_id']}/pipeline").json()
        # Fully automatic turns on the automation stages, never word matching.
        assert settings == {
            'auto_translate': True,
            'auto_review': True,
            'auto_fix': True,
            'final_edit': True,
            'prepare_signoff': False,
            'word_matching': False,
        }
        switched = client.patch(
            f"/api/projects/{off['project_id']}/pipeline",
            json={'operation_id': identity('switch_'), 'stage': 'word_matching', 'enabled': True},
        ).json()
        assert switched['pipeline']['word_matching'] is True and 'word_matching' not in switched['project']

    # The agent CLI sets the same switch through the same operation.
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kwargs: TestClient(app, base_url=kwargs['base_url'])
    )
    assert (
        agent_cli.main(
            [
                '--no-profile',
                'pipeline',
                off['project_id'],
                '--set',
                'word_matching',
                'off',
                '--operation-id',
                identity('cli_'),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)['word_matching'] is False


def test_off_a_passage_is_accepted_and_marked_ready_without_word_links(tmp_path, person_actor):
    s = Services(tmp_path)
    result = project(s, word_matching=False, tokenized={1})
    eid, pid = result['editions'][0]['translation_edition_id'], result['project']['project_id']

    # A typed passage is complete without links, and nothing is queued to make them.
    draft = edit(s, eid, 1, 'Tibetan script.')
    assert (draft['alignment_valid'], draft['alignment'], draft['diagnostics']) == (True, [], [])
    assert jobs(s, 'alignment') == []
    pair = accept(s, eid, 1)['revision']
    assert (pair['target_text'], pair['alignment'], pair['origin']) == ('Tibetan script.', [], 'human')
    with s.workspace.repo.connection() as db:
        change = s.workspace.repo.document(db, pair['change_record_ref'])
        assert s.workspace.repo.document(db, change['after_ref'])['word_matching'] == 'off'
        validation = s.workspace.repo.load(db, pair['validation_record_id'], kind='validation')
        assert validation['diagnostics'] == []  # Nothing extra to acknowledge at Ready.
    state = s.editor.state(eid, 1)
    assert state['draft']['text'] == state['head']['target_text'] and state['draft']['alignment'] == []

    # A passage without its word grouping gets it locally when accepted; no model is asked.
    assert edit(s, eid, 2, 'Dharma.')['source_token_snapshot_id'] is None
    assert accept(s, eid, 2)['revision']['source_token_snapshot_id']
    assert jobs(s, 'alignment') == []

    # Ready stays a human decision.
    token = AUDIT_ACTOR.set('agent')
    try:
        with pytest.raises(KanavaError) as refused:
            s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True), identity('ready_'))
    finally:
        AUDIT_ACTOR.reset(token)
    assert refused.value.code == 'HUMAN_REVIEW_REQUIRED'
    assert s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True), identity('ready_'))['ready'] is True
    assert s.editor.state(eid, 1)['ready'] is True

    # Switched back on, links are required again from the next edit.
    switch(s, pid, True)
    assert edit(s, eid, 1, 'Tibetan writing.')['alignment_valid'] is False
    with pytest.raises(KanavaError) as incomplete:
        accept(s, eid, 1)
    assert incomplete.value.code == 'ALIGNMENT_INCOMPLETE'
    assert [job['state'] for job in jobs(s, 'alignment')] == ['queued']


def test_first_ready_reuses_the_dictionary_loaded_at_startup(tmp_path, person_actor):
    engine = source_tokenization._engine
    engine.cache_clear()
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app, headers={'X-Kanava-Client': 'test'}) as client:
        assert engine.cache_info().currsize == 1
        s = app.state.services
        eid = project(s, word_matching=False, tokenized=set())['editions'][0]['translation_edition_id']
        draft = edit(s, eid, 1, 'Tibetan script.')
        assert draft['source_token_snapshot_id'] is None
        response = client.post(
            f'/api/editions/{eid}/segments/1/ready',
            headers={'X-Operation-Id': 'first-ready'},
            json={
                'revision': 0,
                'accept_draft': {'sequence': draft['sequence']},
                'acknowledge_findings': True,
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['ready'] and result['pair']['source_token_snapshot_id']
        assert engine.cache_info().misses == 1 and engine.cache_info().hits >= 1
        assert not jobs(s, 'alignment')


def test_dictionary_preload_failure_keeps_the_library_open_and_checks_integrity(tmp_path, monkeypatch):
    source_tokenization._engine.cache_clear()
    monkeypatch.setattr(source_tokenization, 'PACK_SHA', 'invalid')
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        assert client.get('/api/health').status_code == 200
        with pytest.raises(KanavaError) as error:
            source_tokenization.word_chunks('བོད།')
        assert error.value.code == 'INTEGRITY_CHECK_FAILED'


def test_readable_ready_accepts_only_the_seen_draft_in_one_write(tmp_path, person_actor):
    s = Services(tmp_path)
    eid = project(s, word_matching=False)['editions'][0]['translation_edition_id']
    first = edit(s, eid, 1, 'Tibetan script.')
    state = s.editor.state(eid, 1)
    assert state['accept_on_ready'] and not state['ready_draft']
    approval = ReadyInput(revision=0, accept_draft={'sequence': first['sequence']}, acknowledge_findings=True)
    latest = edit(s, eid, 1, 'Tibetan writing.')
    with pytest.raises(KanavaError) as stale:
        s.editor.ready(eid, 1, approval, 'stale')
    assert stale.value.code == 'DRAFT_CONFLICT'
    assert not s.editor.state(eid, 1)['head']
    approval.accept_draft.sequence = latest['sequence']
    result = s.editor.ready(eid, 1, approval, 'approve')
    assert s.editor.ready(eid, 1, approval, 'approve') == result
    assert result['ready'] and result['pair']['target_text'] == 'Tibetan writing.'
    assert not s.editor.state(eid, 1)['accept_on_ready']
    assert not jobs(s, 'alignment')


def test_switching_off_settles_waiting_word_linking_without_a_model_call(library):
    s, p, eid, _ = library
    edit(s, eid, 1, 'Changed text.')
    [waiting] = jobs(s, 'alignment')
    with s.workspace.repo.transaction() as db:  # Due now rather than after the editor's short pause.
        db.execute(
            (
                "UPDATE jobs SET payload=json_set(payload,'$.available_at','2000-01-01T00:00:00.000Z') WHERE "
                "id=?"
            ),
            (waiting['id'],),
        )
    switch(s, p['project']['project_id'], False)
    cli = FixtureCli(s)
    assert Pipeline(s, cli).run_next()
    assert cli.calls == []
    assert jobs(s, 'alignment')[0]['state'] == 'completed'
    request_id = json.loads(waiting['payload'])['alignment_request_id']
    assert (
        next(i for i in s.realignment.list(eid, 1) if i['request_id'] == request_id)['state'] == 'superseded'
    )
    # The text saved while it was on is now accepted without links.
    assert accept(s, eid, 1)['revision']['alignment'] == []
    assert s.editor.state(eid, 1)['draft']['alignment_valid'] is True


def test_off_saves_partial_manual_links(tmp_path):
    s = Services(tmp_path)
    created = project(s, word_matching=False)
    eid = created['editions'][0]['translation_edition_id']
    edit(s, eid, 1, 'Tibetan script.')
    state = s.editor.state(eid, 1)
    groups = [
        {
            'kind': 'lexical',
            'source_token_ids': [state['source_tokens']['tokens'][0]['token_id']],
            'target_token_ids': [state['target_tokens'][0]['token_id']],
            'reason': None,
            'transliteration_profile_ref': None,
            'transliteration_tag': None,
        }
    ]
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id=identity('link_'),
            expected_sequence=state['draft']['sequence'],
            expected_parent_revision=0,
            text=state['draft']['text'],
            source_token_snapshot_id=state['source_tokens']['token_snapshot_id'],
            alignment=groups,
        ),
    )
    reopened = s.editor.state(eid, 1)['draft']
    assert (reopened['alignment'], reopened['alignment_valid'], reopened['diagnostics']) == (groups, True, [])
    assert jobs(s, 'alignment') == []


def test_formatting_edit_queues_missing_links_after_switching_on(tmp_path):
    s = Services(tmp_path)
    created = project(s, word_matching=False)
    eid = created['editions'][0]['translation_edition_id']
    edit(s, eid, 1, 'Tibetan script.')
    accepted = accept(s, eid, 1)
    switch(s, created['project']['project_id'], True)

    pair, previous = accepted['revision'], accepted['draft']
    saved = s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id=identity('format_'),
            expected_sequence=previous['sequence'],
            expected_parent_revision=pair['revision'],
            text=pair['target_text'],
            source_token_snapshot_id=pair['source_token_snapshot_id'],
            alignment=pair['alignment'],
            marks=[{'kind': 'bold', 'start': 0, 'end': 7}],
        ),
    )
    assert saved['alignment_valid'] is False
    [queued] = s.realignment.list(eid, 1)
    assert (queued['state'], queued['automatic'], queued['base']['sequence']) == (
        'queued',
        True,
        saved['sequence'],
    )


def test_off_translation_asks_for_no_links_and_keeps_its_text(tmp_path):
    s = Services(tmp_path)
    cli = FixtureCli(s)
    cli.transform_result = lambda operation, result: (
        result.model_copy(
            update={'outputs': [output.model_copy(update={'alignment': []}) for output in result.outputs]}
        )
        if operation == 'translation'
        else result
    )
    created = s.projects.create(
        ProjectCreate(title='Words', text='བོད་ ཡིག།\n\nབོད་ ཡིག།', word_matching=False, auto_review=False),
        identity('import_'),
    )
    pipeline = Pipeline(s, cli)
    assert pipeline.run_next()
    assert pipeline.detail(created['job_id'])['run']['state'] == 'completed'
    translations = [prompt for operation, prompt in cli.calls if operation == 'translation']
    assert translations and all(NO_WORD_LINKS in prompt['instructions'] for prompt in translations)
    assert not any(
        'previous_attempt_diagnostics' in prompt for prompt in translations
    )  # No repair call for links.
    assert not [operation for operation, _ in cli.calls if operation == 'alignment']
    with s.workspace.repo.connection() as db:
        heads = [
            s.workspace.head(db, created['editions'][0]['translation_edition_id'], sid) for sid in (1, 2)
        ]
        assert db.execute("SELECT count(*) FROM proposal_state").fetchone()[0] == 0
    assert [(head['target_text'], head['alignment'], head['origin']) for head in heads] == [
        ('Tibetan text.', [], 'ai')
    ] * 2


def test_on_translation_prompt_is_unchanged(tmp_path):
    s = Services(tmp_path)
    cli = FixtureCli(s)
    s.projects.create(
        ProjectCreate(title='Words', text='བོད་ ཡིག།', auto_review=False, word_matching=True),
        identity('import_'),
    )
    assert Pipeline(s, cli).run_next()
    translations = [prompt for operation, prompt in cli.calls if operation == 'translation']
    assert translations and not any(NO_WORD_LINKS in prompt['instructions'] for prompt in translations)
    assert all(
        'Every non-whitespace source/target token occurrence needs exactly one alignment group.'
        in prompt['instructions']
        for prompt in translations
    )


@pytest.mark.parametrize('mode', ['segment', 'whole'])
def test_translation_dispatched_without_links_is_accepted_after_switching_on(tmp_path, mode):
    s = Services(tmp_path)
    cli = FixtureCli(s)
    created = s.projects.create(
        ProjectCreate(
            title='Words',
            text='བོད་ ཡིག།\n\nབོད་ ཡིག།',
            word_matching=False,
            auto_review=False,
            processing=ProcessingSettings(mode=mode),
        ),
        identity('import_'),
    )
    eid, pid = created['editions'][0]['translation_edition_id'], created['project']['project_id']

    def omit_links(response):
        return response.model_copy(
            update={'outputs': [output.model_copy(update={'alignment': []}) for output in response.outputs]}
        )

    def after_dispatch(operation, result):
        if operation != 'translation' or NO_WORD_LINKS not in cli.calls[-1][1]['instructions']:
            return result
        switch(s, pid, True)
        if mode == 'whole':
            return result.model_copy(update={'items': [omit_links(item) for item in result.items]})
        return omit_links(result)

    cli.transform_result = after_dispatch
    pipeline = Pipeline(s, cli)
    assert pipeline.run_next()
    assert pipeline.detail(created['job_id'])['run']['state'] == 'completed'
    assert s.editor.state(eid, 1)['head']['alignment'] == []
    assert bool(s.editor.state(eid, 2)['head']['alignment']) == (mode == 'segment')
    assert [operation for operation, _ in cli.calls].count('translation') == (2 if mode == 'segment' else 1)
    audit_database(s.workspace.repo.path)


def test_off_revisions_without_links_carry_across_a_source_checkpoint(tmp_path):
    s = Services(tmp_path)
    created = project(s, word_matching=False, passages=PASSAGES)
    for segment_id in range(1, len(PASSAGES) + 1):
        result = unlinked_translation(s, created['editions'], segment_id, f'English {segment_id}.')
        assert result['kind'] == 'accepted' and 'alignment_error' not in result
    switch(s, created['project']['project_id'], True)
    eid = created['editions'][0]['translation_edition_id']
    result, _, _ = correct(s, created, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, eid)
    outcomes = {e['segment_id']: e['outcome'] for e in s.carry_forward.report(child)['entries']}
    assert outcomes[1] == outcomes[5] == 'carried'
    with s.workspace.repo.connection() as db:
        for segment_id in (1, 5):
            old, new = s.workspace.head(db, eid, segment_id), s.workspace.head(db, child, segment_id)
            assert (new['target_text'], new['alignment'], new['origin']) == (
                old['target_text'],
                [],
                'memory_reuse',
            )
    audit_database(s.workspace.repo.path)


def test_off_revisions_publish_and_survive_a_backup_restore(tmp_path, person_actor):
    from pathlib import Path

    from kanava.backups import Backups

    s = Services(tmp_path / 'library')
    created = project(s, word_matching=False)
    eid, pid = created['editions'][0]['translation_edition_id'], created['project']['project_id']
    for segment_id, text in ((1, 'Tibetan script.'), (2, 'Dharma.')):
        edit(s, eid, segment_id, text)
        accept(s, eid, segment_id)
        s.editor.ready(eid, segment_id, ReadyInput(revision=1, ready=True), identity('ready_'))
    switch(s, pid, True)
    preview = s.publications.preview(
        pid,
        PublicationRequest(
            source_edition_id=created['source_edition']['source_edition_id'],
            translation_edition_id=eid,
            mode='final',
        ),
    )
    assert preview['shown_units'] == 2 and 'Dharma.' in preview['html']

    backups = Backups(s.workspace)
    task = backups.enqueue(identity('backup_'))
    backups.run_next()
    archive = Path(next(t for t in backups.list() if t['task_id'] == task['task_id'])['archive_path'])
    upload = identity('upload_')
    (backups.incoming / (upload + '.kanava')).write_bytes(archive.read_bytes())
    target = tmp_path / 'restored'
    restore = backups.enqueue(identity('restore_'), upload_id=upload, destination=str(target))
    backups.run_next()
    assert next(t for t in backups.list() if t['task_id'] == restore['task_id'])['state'] == 'completed'
    restored = Services(target).editor.state(eid, 2)
    assert (restored['head']['target_text'], restored['head']['alignment'], restored['ready']) == (
        'Dharma.',
        [],
        True,
    )


def replace_pair(s, pair):
    """Replace an immutable pair in an isolated library to exercise validation of stored revisions."""
    repo = s.workspace.repo
    with repo.transaction() as db:
        replacement = repo.artifact(db, pair)
        trigger = db.execute(
            "SELECT sql FROM sqlite_master WHERE name='immutable_records_UPDATE'"
        ).fetchone()[0]
        db.execute('DROP TRIGGER immutable_records_UPDATE')
        db.execute('UPDATE records SET artifact_ref=? WHERE id=?', (replacement, pair['pair_revision_id']))
        db.execute(trigger)


def test_missing_required_links_fail_audit_carry_forward_and_publication(tmp_path):
    s = Services(tmp_path)
    created = project(s, word_matching=True, passages=PASSAGES)
    eid, pid = created['editions'][0]['translation_edition_id'], created['project']['project_id']
    [pair] = translate(s, created['editions'], 1)['revisions']
    replace_pair(s, {**pair, 'alignment': []})
    switch(s, pid, False)

    with pytest.raises(KanavaError) as backup:
        audit_database(s.workspace.repo.path)
    with pytest.raises(KanavaError) as publication:
        s.publications.preview(
            pid,
            PublicationRequest(
                source_edition_id=created['source_edition']['source_edition_id'],
                translation_edition_id=eid,
                mode='draft',
            ),
        )
    for rejected in (backup, publication):
        assert {diagnostic.code for diagnostic in rejected.value.diagnostics} == {
            'ALIGNMENT_OWNERSHIP_INVALID'
        }

    result, _, _ = correct(s, created, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, eid)
    entry = s.carry_forward.report(child)['entries'][0]
    assert (entry['segment_id'], entry['outcome'], entry['reason']) == (1, 'translate', 'mapping_unverified')
    assert s.editor.state(child, 1)['head'] is None


def test_legacy_ai_revision_uses_the_project_state_at_acceptance(tmp_path):
    s = Services(tmp_path)
    created = project(s, word_matching=False)
    [pair] = unlinked_translation(s, created['editions'], 1, 'Tibetan script.')['revisions']
    repo = s.workspace.repo
    with repo.transaction() as db:
        change = repo.document(db, pair['change_record_ref'])
        candidate = repo.document(db, change['after_ref'])
        legacy_ref = repo.artifact(db, {**change, 'after_ref': candidate['response_ref']})
    replace_pair(s, {**pair, 'change_record_ref': legacy_ref})
    switch(s, created['project']['project_id'], True)
    audit_database(repo.path)


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app, headers={'X-Kanava-Client': 'kanava-test'}) as client:
        yield client


def test_off_imported_english_is_accepted_unchanged_without_any_model_call(client, person_actor):
    s = client.app.state.services
    response = client.post(
        '/api/completed-packages/import',
        json={'operation_id': identity('import_'), 'package': build_package(5)},
    )
    assert response.status_code == 200, response.text
    eid, pid = response.json()['edition_id'], response.json()['project_id']
    with s.workspace.repo.connection() as db:
        before = [s.workspace.draft(db, eid, sid) for sid in range(1, 6)]
    switch(s, pid, False)
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert status['word_matching'] is False and status['pending'] == 5
    started = client.post(
        f'/api/editions/{eid}/imported-acceptance', json={'operation_id': identity('accept_')}
    )
    assert started.status_code == 200, started.text

    cli = AlignCli(s)
    pipeline = Pipeline(s, cli)
    while pipeline.run_next():
        pass
    assert cli.calls == []  # No model call of any kind.
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['accepted'], status['accepted_unchanged'], status['pending'], status['failed']) == (
        5,
        5,
        0,
        0,
    )
    assert (
        status['job']['current_stage'] == 'imported_accepted' and status['words'] == status['phonetics'] == 5
    )
    with s.workspace.repo.connection() as db:
        r = s.workspace.repo
        for sid, draft in enumerate(before, 1):
            head = s.workspace.head(db, eid, sid)
            assert (
                head['target_text'] == draft['text'] and digest(head['target_text']) == draft['text_sha256']
            )
            assert (head['alignment'], head['origin'], head['request_id']) == ([], 'agent', None)
            assert s.editor.retained_marks(db, head) == draft['marks']
            lineage = r.document(db, r.document(db, head['change_record_ref'])['lineage_ref'])
            assert (lineage['kind'], lineage['word_matching'], lineage['source_revision']) == (
                'imported_english_acceptance',
                'off',
                'pinned-test-commit',
            )
            assert 'alignment' not in lineage and lineage['human_ready'] is False
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='review'").fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
    history = s.editor.history(eid, 1)
    assert (
        history[0]['imported']['alignment_model'] is None
        and history[0]['imported']['source_pair_id'] == 'WORK-1'
    )
    # Ready is now possible, for a human only.
    assert s.editor.ready(
        eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity('ready_')
    )['ready']


@pytest.mark.parametrize('switch_after', [0, 1])
def test_imported_acceptance_uses_new_mode_for_pending_passages(client, monkeypatch, switch_after):
    s = client.app.state.services
    result = imported(client, 4)
    eid, pid = result['edition_id'], result['project_id']
    switch(s, pid, False)
    assert client.get(f'/api/editions/{eid}/imported-acceptance').json()['word_matching'] is False
    start(client, eid, parallel=1)
    if switch_after == 0:
        switch(s, pid, True)
    else:
        accept_unlinked = s.imported_acceptance._accept_unlinked

        def reenable(context, segment_id):
            settled = accept_unlinked(context, segment_id)
            if segment_id == switch_after:
                switch(s, pid, True)
            return settled

        monkeypatch.setattr(s.imported_acceptance, '_accept_unlinked', reenable)

    cli = AlignCli(s)
    assert Pipeline(s, cli).run_next()
    assert [len(call['members']) for call in cli.calls] == [4 - switch_after]
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['accepted'], status['failed'], status['job']['state']) == (4, 0, 'completed')
    assert [bool(s.editor.state(eid, sid)['head']['alignment']) for sid in range(1, 5)] == (
        [False] * switch_after + [True] * (4 - switch_after)
    )


def test_imported_acceptance_skips_repairs_and_later_split_batches_after_switching_off(client, monkeypatch):
    s = client.app.state.services
    result = imported(client, 5)
    eid, pid = result['edition_id'], result['project_id']
    start(client, eid, batch_size=5, parallel=1)
    monkeypatch.setattr(s.imported_acceptance, '_fits', lambda _context, requests: len(requests) <= 2)

    cli = AlignCli(s, broken={1})
    execute = cli.execute

    def disable(*args, **kwargs):
        response = execute(*args, **kwargs)
        switch(s, pid, False)
        return response

    monkeypatch.setattr(cli, 'execute', disable)
    assert Pipeline(s, cli).run_next()
    assert [len(call['members']) for call in cli.calls] == [2]
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['accepted'], status['failed'], status['job']['state']) == (5, 0, 'completed')
    assert [bool(s.editor.state(eid, sid)['head']['alignment']) for sid in range(1, 6)] == (
        [False, True, False, False, False]
    )
