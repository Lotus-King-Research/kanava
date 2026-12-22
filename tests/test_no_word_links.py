"""Kanava no longer links each word of a translation to the Tibetan words it renders.

A passage is accepted, marked Ready (by a human), published and carried across a source checkpoint without
word links, and translation is asked for none. The links and link notes of a revision accepted while they
were made stay stored, and nothing checks, shows or counts them.
"""

import json

import pytest
from fastapi.testclient import TestClient
from test_carry_forward import PASSAGES, child_of, correct, translate

from kanava import agent_cli, passage_points, source_tokenization
from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.contracts import (
    DraftCommit,
    DraftSave,
    ExecutionProfile,
    PointDecision,
    ProjectCreate,
    PublicationRequest,
    ReadyInput,
    SegmentProposal,
    ValidationRecord,
)
from kanava.errors import KanavaError
from kanava.integrity import json_bytes, target_tokens
from kanava.passages import Passages
from kanava.pipeline import Pipeline
from kanava.storage import AUDIT_ACTOR, identity, now
from scripts.imported_fixture import NoModelCli
from scripts.serve_test import review_fixture, seed
from tests.test_pipeline import FixtureCli


def project(s, passages=PASSAGES[:2], tokenized=None):
    """A segmented project; ``tokenized`` lists the passages that already have their word grouping."""
    result = s.projects.create(
        ProjectCreate(title='Words', text='\n\n'.join(t for t, _ in passages)), identity('import_')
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


def edit(s, eid, segment_id, text, **fields):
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
            **fields,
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


def group(kind, source_ids, target_ids, reason=None):
    return {
        'kind': kind,
        'source_token_ids': source_ids,
        'target_token_ids': target_ids,
        'reason': reason,
        'transliteration_tag': None,
        'transliteration_profile_ref': None,
    }


def replace_record(s, record_id, value):
    """Replace an immutable record in an isolated library, to stand for one an earlier Kanava retained."""
    repo = s.workspace.repo
    with repo.transaction() as db:
        replacement = repo.artifact(db, value)
        trigger = db.execute(
            "SELECT sql FROM sqlite_master WHERE name='immutable_records_UPDATE'"
        ).fetchone()[0]
        db.execute('DROP TRIGGER immutable_records_UPDATE')
        db.execute('UPDATE records SET artifact_ref=? WHERE id=?', (replacement, record_id))
        db.execute(trigger)


def linked(s, eid, segment_id, groups=None, notes=None):
    """Make the passage's accepted revision and draft what they were while every word was linked.

    Three groups for 'Tibetan text.' and the notes the checks left on the last two. Returns the notes.
    """
    repo = s.workspace.repo
    with repo.connection() as db:
        head = s.workspace.head(db, eid, segment_id)
        row = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?', (eid, segment_id)
        ).fetchone()
        draft = repo.load(db, row[0], kind='draft') if row else None
        validation = repo.load(db, head['validation_record_id'], kind='validation')
        edition = s.workspace.edition(db, eid)
        words = [
            token.token_id
            for token in target_tokens(
                head['target_text'], edition.target_language, s.workspace.character(db)
            )
            if token.kind != 'whitespace'
        ]
    if groups is None:
        groups = [
            group('lexical', [1], words[:1]),
            group('target_grammar', [3], words[1:2], 'English needs the noun.'),
            group('punctuation', [4], words[2:3], 'The shad ends the sentence.'),
        ]
    if notes is None:
        notes = [
            {
                'code': item['kind'].upper() + '_REVIEW',
                'path': f'alignment[{index}]',
                'message': item['reason'],
                'severity': 'notice',
            }
            for index, item in enumerate(groups)
            if item['reason']
        ]
    replace_record(s, head['validation_record_id'], {**validation, 'diagnostics': notes})
    replace_record(s, head['pair_revision_id'], {**head, 'alignment': groups})
    if draft:
        value = {**draft, 'alignment': groups, 'alignment_valid': True}
        replace_record(s, row[0], value)
        with repo.transaction() as db:
            db.execute(
                'UPDATE drafts SET data=? WHERE edition_id=? AND segment_id=?',
                (json_bytes(value).decode(), eid, segment_id),
            )
    return notes


def test_a_project_has_no_word_matching_choice(tmp_path, monkeypatch, capsys):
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

        # A window or agent started before word links were removed may still send its choice: it is ignored.
        for options in ({}, {'word_matching': True}, {'word_matching': False, 'fully_automatic': True}):
            created = create(**options)
            assert created['word_matching'] is False  # The retained value that meant no links.
        settings = client.get(f"/api/projects/{created['project_id']}/pipeline").json()
        # The switches, and what a window opened before word links were removed reads: without an answer it
        # would take the project to link its words.
        assert settings == {
            'auto_translate': True,
            'auto_review': True,
            'auto_fix': True,
            'final_edit': True,
            'prepare_signoff': False,
            'word_matching': False,
        }
        switched = client.patch(
            f"/api/projects/{created['project_id']}/pipeline",
            json={'operation_id': identity('switch_'), 'stage': 'word_matching', 'enabled': True},
        )
        assert switched.status_code == 422

    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kwargs: TestClient(app, base_url=kwargs['base_url'])
    )
    arguments = ['--no-profile', 'pipeline', created['project_id'], '--set', 'word_matching', 'off']
    assert agent_cli.main([*arguments, '--operation-id', identity('cli_')]) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'ARGUMENT_ERROR'


def test_a_passage_is_accepted_and_marked_ready_without_word_links(tmp_path, person_actor):
    s = Services(tmp_path)
    eid = project(s, tokenized={1})['editions'][0]['translation_edition_id']

    # A typed passage is complete as it stands, and nothing is queued to link its words.
    draft = edit(s, eid, 1, 'Tibetan script.')
    assert (draft['alignment_valid'], draft['alignment'], draft['diagnostics']) == (True, [], [])
    assert jobs(s, 'alignment') == []
    pair = accept(s, eid, 1)['revision']
    assert (pair['target_text'], pair['alignment'], pair['origin']) == ('Tibetan script.', [], 'human')
    with s.workspace.repo.connection() as db:
        change = s.workspace.repo.document(db, pair['change_record_ref'])
        assert 'word_matching' not in s.workspace.repo.document(db, change['after_ref'])
        validation = s.workspace.repo.load(db, pair['validation_record_id'], kind='validation')
        assert (validation['result'], validation['diagnostics']) == ('pass', [])
    state = s.editor.state(eid, 1)
    assert state['draft']['text'] == state['head']['target_text'] and state['draft']['alignment'] == []
    assert state['points'] == [] and not state['accept_on_ready']
    # A window opened before word links were removed still reads these two.
    assert (state['ready_draft'], state['validation_findings']) == (None, [])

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
    audit_database(s.workspace.repo.path)


def test_links_a_window_opened_earlier_still_sends_are_not_kept(tmp_path, person_actor):
    s = Services(tmp_path)
    eid = project(s)['editions'][0]['translation_edition_id']
    edit(s, eid, 1, 'Tibetan script.')
    state = s.editor.state(eid, 1)
    links = [group('lexical', [state['source_tokens']['tokens'][0]['token_id']], [1])]
    saved = edit(
        s,
        eid,
        1,
        'Tibetan script.',
        source_token_snapshot_id=state['source_tokens']['token_snapshot_id'],
        alignment=links,
    )
    assert (saved['alignment'], saved['alignment_valid'], saved['diagnostics']) == ([], True, [])
    # Its Ready names the link request it believes the draft waits for; there is none to wait for.
    approval = ReadyInput(
        revision=0,
        accept_draft={'sequence': saved['sequence'], 'alignment_request_id': identity('alignment_')},
        acknowledge_findings=True,
    )
    result = s.editor.ready(eid, 1, approval, identity('ready_'))
    assert result['ready'] and result['pair']['alignment'] == []
    assert jobs(s, 'alignment') == []


def test_first_ready_reuses_the_dictionary_loaded_at_startup(tmp_path, person_actor):
    engine = source_tokenization._engine
    engine.cache_clear()
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app, headers={'X-Kanava-Client': 'test'}) as client:
        assert engine.cache_info().currsize == 1
        s = app.state.services
        eid = project(s, tokenized=set())['editions'][0]['translation_edition_id']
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


def test_ready_accepts_only_the_seen_draft_in_one_write(tmp_path, person_actor):
    s = Services(tmp_path)
    eid = project(s)['editions'][0]['translation_edition_id']
    first = edit(s, eid, 1, 'Tibetan script.')
    assert s.editor.state(eid, 1)['accept_on_ready']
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


def test_a_word_linking_job_left_waiting_ends_without_a_model_call(tmp_path):
    s = Services(tmp_path)
    created = project(s)
    eid = created['editions'][0]['translation_edition_id']
    edit(s, eid, 1, 'Tibetan script.')
    r = s.workspace.repo
    with r.transaction() as db:  # A request and its job, as queued while every word was linked.
        edition = s.workspace.edition(db, eid)
        settings, _ = r.setting(db, 'global', 'execution', {})
        request_id, job_id = identity('alignment_'), identity('job_')
        item = {
            'schema_version': 1,
            'request_id': request_id,
            'job_id': job_id,
            'project_id': edition.project_id,
            'translation_edition_id': eid,
            'text_version_id': edition.text_version_id,
            'segment_id': 1,
            'state': 'queued',
            'result_ref': None,
            'automatic': True,
            'created_at': now(),
        }
        r.put_entity(db, request_id, 'alignment_request', item, 0, edition.project_id)
        payload = {
            'source_edition_id': edition.source_edition_id,
            'text_version_id': edition.text_version_id,
            'edition_ids': [eid],
            'alignment_request_id': request_id,
            'execution_profile_ref': r.artifact(db, ExecutionProfile.from_retained(settings)),
            'available_at': '2000-01-01T00:00:00.000Z',
        }
        db.execute(
            'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                job_id,
                edition.project_id,
                identity('run_'),
                'alignment',
                json_bytes(payload).decode(),
                'queued',
                None,
                None,
                now(),
                now(),
            ),
        )
    pipeline = Pipeline(s, NoModelCli())
    assert pipeline.run_next()
    [job] = jobs(s, 'alignment')
    assert job['state'] == 'completed'
    assert pipeline.detail(job_id)['run']['current_stage'] == 'word_matching_off'
    with r.connection() as db:
        assert r.entity(db, request_id, kind='alignment_request')[0]['state'] == 'superseded'
    # The text saved then is accepted as it stands.
    assert accept(s, eid, 1)['revision']['alignment'] == []


def test_translation_asks_for_no_links_and_keeps_its_text(tmp_path):
    s = Services(tmp_path)
    cli = FixtureCli(s)
    created = s.projects.create(
        ProjectCreate(title='Words', text='བོད་ ཡིག།\n\nབོད་ ཡིག།', auto_review=False), identity('import_')
    )
    pipeline = Pipeline(s, cli)
    assert pipeline.run_next()
    assert pipeline.detail(created['job_id'])['run']['state'] == 'completed'
    translations = [prompt for operation, prompt in cli.calls if operation == 'translation']
    assert translations
    for prompt in translations:
        assert 'alignment' not in json.dumps(prompt, ensure_ascii=False).lower()
        assert 'previous_attempt_diagnostics' not in prompt  # No repair call for links.
    assert not {operation for operation, _ in cli.calls} & {'alignment', 'review'}
    eid = created['editions'][0]['translation_edition_id']
    with s.workspace.repo.connection() as db:
        heads = [s.workspace.head(db, eid, sid) for sid in (1, 2)]
        assert db.execute("SELECT count(*) FROM proposal_state").fetchone()[0] == 0
        attempt = s.workspace.repo.load(db, heads[0]['attempt_id'], kind='execution')
        schema = json.dumps(s.workspace.repo.document(db, attempt['response_schema_ref']))
    assert 'target_text' in schema and 'alignment' not in schema
    assert [(head['target_text'], head['alignment'], head['origin']) for head in heads] == [
        ('Tibetan text.', [], 'ai')
    ] * 2
    assert jobs(s, 'alignment') == []
    audit_database(s.workspace.repo.path)


def test_a_translation_answer_that_still_carries_links_is_accepted_without_them(tmp_path):
    """A call sent before word links were removed may be answered after: its text is kept, its links not."""
    s = Services(tmp_path)
    cli = FixtureCli(s)

    def with_links(operation, result):
        if operation != 'translation':
            return result
        links = [
            {
                'source_token_ids': [1, 3],
                'target_spans': [{'start': 0, 'end': 13}],
                'kind': 'lexical',
                'reason': None,
                'transliteration_tag': None,
                'transliteration_profile_ref': None,
            }
        ]
        return result.model_copy(
            update={
                'outputs': [
                    output.model_validate({**output.model_dump(), 'alignment': links})
                    for output in result.outputs
                ]
            }
        )

    cli.transform_result = with_links
    created = s.projects.create(
        ProjectCreate(title='Words', text='བོད་ ཡིག།', auto_review=False), identity('import_')
    )
    pipeline = Pipeline(s, cli)
    assert pipeline.run_next()
    assert pipeline.detail(created['job_id'])['run']['state'] == 'completed'
    head = s.editor.state(created['editions'][0]['translation_edition_id'], 1)['head']
    assert (head['target_text'], head['alignment']) == ('Tibetan text.', [])
    audit_database(s.workspace.repo.path)


def test_revisions_publish_and_survive_a_backup_restore(tmp_path, person_actor):
    from pathlib import Path

    from kanava.backups import Backups

    s = Services(tmp_path / 'library')
    created = project(s)
    eid, pid = created['editions'][0]['translation_edition_id'], created['project']['project_id']
    for segment_id, text in ((1, 'Tibetan script.'), (2, 'Dharma.')):
        edit(s, eid, segment_id, text)
        accept(s, eid, segment_id)
        s.editor.ready(eid, segment_id, ReadyInput(revision=1, ready=True), identity('ready_'))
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


# Revisions accepted while every word was linked.

FINDING = {
    'code': 'word_choice',
    'note': 'The last word is too plain.',
    'source_token_ids': [3],
    'target_spans': [{'start': 8, 'end': 12}],
    'suggestion': None,
}


@pytest.fixture
def earlier(tmp_path, person_actor):
    """A passage accepted with word links and their notes, then reviewed: one finding about a noted word."""
    s = Services(tmp_path)
    p = seed(s, uncertainty=True)
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    eid = p['editions'][0]['translation_edition_id']
    notes = linked(s, eid, 1)
    review_fixture(s, eid, 1, findings=[FINDING])
    return s, p, eid, notes


def as_they_were(s, eid, segment_id, notes):
    """The passage's points as Kanava made them while the notes on its word links were points."""
    e = s.editor
    with s.workspace.repo.connection() as db:
        edition = s.workspace.edition(db, eid)
        head = s.workspace.head(db, eid, segment_id)
        source = s.workspace.segment(db, edition.text_version_id, segment_id).source_text
        tokens = [
            token.model_dump()
            for token in target_tokens(
                head['target_text'], edition.target_language, s.workspace.character(db)
            )
        ]
        found = passage_points.voices(
            head,
            e._reviews(db, head['pair_revision_id']),
            e.p.checks(e.p.effective(db, edition), source, head['target_text'], forms=True),
            e.p.status(db, edition, source, head['policy_snapshot_ref'])['conflicts'],
            e._suggestions(db, eid, segment_id),
            link_notes=notes,
            target_tokens=tokens,
        )
        pair_ref = s.workspace.repo.reference(db, head['pair_revision_id'])
        current = passage_points.points(s.workspace.repo, db, eid, segment_id, pair_ref, found)
        return current, pair_ref, e._basis(db, head)


def test_notes_on_earlier_word_links_are_not_points_and_an_answer_stays_with_its_finding(earlier):
    s, p, eid, notes = earlier
    before, pair_ref, basis = as_they_were(s, eid, 1, notes)
    kinds = [sorted({voice['code'] for voice in point['voices']}) for point in before]
    # Then: the finding and the note about the same word were one point; the other note was its own.
    assert ['TARGET_GRAMMAR_REVIEW', 'word_choice'] in kinds and ['PUNCTUATION_REVIEW'] in kinds
    assert len(before) == 3  # And the translator's own doubt.
    shared = next(point for point in before if len(point['voices']) > 1)
    doubt = next(point for point in before if point['voices'][0]['kind'] == 'doubt')
    with s.workspace.repo.transaction() as db:  # Someone kept the wording on the finding and the doubt then.
        for point, reason in ((shared, 'Plain is right here.'), (doubt, '')):
            passage_points.decide(
                s.workspace.repo,
                s.workspace,
                db,
                eid,
                1,
                pair_ref,
                before,
                point['point_id'],
                'keep',
                reason,
                basis=basis,
            )
        record, _ = s.workspace.repo.setting(db, eid, passage_points.KEY.format(1), {})
    assert record['open'] == 1  # The note about the shad was still waiting for an answer.

    after = s.editor.state(eid, 1)['points']
    assert [[voice['code'] for voice in point['voices']] for point in after] == [
        ['word_choice'],
        ['ambiguous_reading'],
    ]
    kept = after[0]
    assert kept['point_id'] != shared['point_id'] and after[1]['point_id'] == doubt['point_id']
    assert (kept['decision']['outcome'], kept['decision']['reason']) == ('keep', 'Plain is right here.')
    assert after[1]['decision']['outcome'] == 'keep'

    # The counts that read many passages agree with the passage: nothing waits for an answer any more.
    with s.workspace.repo.connection() as db:
        assert Passages(s).answered(db, s.workspace.edition(db, eid))[1]['open'] == 0
    index = Passages(s).index(eid, include_waiting=True)
    assert 'ai_findings' not in next(item for item in index['items'] if item['segment_id'] == 1)['statuses']
    assert index['counts']['ai_findings'] == 0 and index['waiting']['count'] == 0

    # Answering again records the answer under the point's id now, and the count with it.
    again = s.editor.decide_point(
        eid,
        1,
        kept['point_id'],
        PointDecision(operation_id=identity(), outcome='keep', reason='Still right.'),
    )
    assert again['decision']['reason'] == 'Still right.'
    with s.workspace.repo.connection() as db:
        record, _ = s.workspace.repo.setting(db, eid, passage_points.KEY.format(1), {})
    assert set(record['decisions']) == {kept['point_id'], doubt['point_id']} and record['open'] == 0


def test_an_earlier_revision_is_marked_ready_published_audited_and_carried_whatever_its_links(
    tmp_path, person_actor
):
    s = Services(tmp_path)
    created = project(s, passages=PASSAGES)
    eid, pid = created['editions'][0]['translation_edition_id'], created['project']['project_id']
    for segment_id in range(1, len(PASSAGES) + 1):
        translate(s, created['editions'], segment_id)
    # Links that would never have validated: a word in two groups, and a group about no word of the text.
    notes = linked(
        s,
        eid,
        1,
        groups=[group('lexical', [1, 3], [1]), group('lexical', [1], [1, 99]), group('punctuation', [4], [])],
        notes=[
            {'code': 'PUNCTUATION_REVIEW', 'path': 'alignment[2]', 'message': 'A shad.', 'severity': 'error'}
        ],
    )
    assert notes
    state = s.editor.state(eid, 1)
    assert state['points'] == [] and state['validation_findings'] == []
    assert not state['accept_on_ready']
    ready = ReadyInput(revision=1, ready=True, acknowledge_findings=True)
    assert s.editor.ready(eid, 1, ready, identity('ready_'))['ready'] is True
    audit_database(s.workspace.repo.path)
    preview = s.publications.preview(
        pid,
        PublicationRequest(
            source_edition_id=created['source_edition']['source_edition_id'],
            translation_edition_id=eid,
            mode='draft',
        ),
    )
    assert preview['shown_units'] == len(PASSAGES)

    result, _, _ = correct(s, created, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, eid)
    outcomes = {entry['segment_id']: entry['outcome'] for entry in s.carry_forward.report(child)['entries']}
    assert outcomes[1] == outcomes[5] == 'carried'
    with s.workspace.repo.connection() as db:
        old, new = s.workspace.head(db, eid, 1), s.workspace.head(db, child, 1)
        validation = s.workspace.repo.load(db, new['validation_record_id'], ValidationRecord, 'validation')
    # The text is carried; the links and their notes are not.
    assert old['alignment'] and (new['target_text'], new['alignment'], new['origin']) == (
        old['target_text'],
        [],
        'memory_reuse',
    )
    assert validation.diagnostics == []
    audit_database(s.workspace.repo.path)


def test_an_earlier_draft_that_differs_only_in_links_is_not_waiting_to_be_accepted(earlier):
    s, p, eid, _ = earlier
    edit(s, eid, 1, 'Tibetan text.')
    with s.workspace.repo.connection() as db:
        head = s.workspace.head(db, eid, 1)
        row = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=1', (eid,)
        ).fetchone()
        draft = s.workspace.repo.load(db, row[0], kind='draft')
    value = {
        **draft,
        'alignment': None,
        'alignment_valid': False,
    }  # As a draft whose links were being redone.
    replace_record(s, row[0], value)
    with s.workspace.repo.transaction() as db:
        db.execute(
            'UPDATE drafts SET data=? WHERE edition_id=? AND segment_id=1', (json_bytes(value).decode(), eid)
        )
    state = s.editor.state(eid, 1)
    assert state['head']['alignment'] == head['alignment'] != [] and state['draft']['alignment'] is None
    assert not state['accept_on_ready']
    index = Passages(s).index(eid)
    assert 'draft' not in next(item for item in index['items'] if item['segment_id'] == 1)['statuses']
    # Marks changed on it later still make a change to accept, and it is accepted without links.
    edit(s, eid, 1, head['target_text'], marks=[{'kind': 'bold', 'start': 0, 'end': 7}])
    assert s.editor.state(eid, 1)['accept_on_ready']
    assert accept(s, eid, 1)['revision']['alignment'] == []
