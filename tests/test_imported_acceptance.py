"""Imported English → accepted text: fixed words, phonetics, exact commits. No model is asked."""

import json

import pytest
from fastapi.testclient import TestClient
from test_completed_packages import file
from test_hosted import ORIGIN, login
from test_hosted import hosted as hosted  # noqa: F401  (fixture)

from kanava.api import create_app
from kanava.completed_contracts import ImportedAcceptanceStart
from kanava.contracts import DraftSave, ReadyInput
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.pipeline import Pipeline
from kanava.storage import AUDIT_ACTOR, KANAVA_AUTOMATION, identity
from kanava.translation_workflow import status as workflow_status
from scripts.imported_fixture import NoModelCli

WORDS = ['བོད།', 'ཆོས།', 'སངས་རྒྱས།', 'བླ་མ།', 'སེམས།', 'རིག་པ།', 'སྟོང་པ།', 'འོད་གསལ།']
ENGLISH = [
    '*Tibetan.*',
    'Dharma.',
    'The **Buddha**.',
    'Teacher.',
    'Mind.',
    'Awareness.',
    'Emptiness.',
    'Clear light.',
]


def build_package(count=5):
    """A small completed-work package in the pinned paired-text/2 contract, with emphasis marks."""
    ids = [f'WORK-{i}' for i in range(1, count + 1)]
    src = [WORDS[i % len(WORDS)] for i in range(count)]
    eng = [ENGLISH[i % len(ENGLISH)] + (' [N-1](notes.md#n-1)' if i < 2 else '') for i in range(count)]
    note = {
        'id': 'N-1',
        'pairs': ids[:2],
        'source_edition': 'fixed',
        'golden_objects': ['G1', 'G2'],
        'exact_tibetan': {'G1': src[0]},
        'printed_pages': [1],
        'category': 'uncertainty',
        'problem_and_evidence': 'Unresolved reading.',
        'working_treatment': 'Preserve.',
        'uncertainty': 'Not resolved.',
        'review_action': 'External evidence only.',
        'status': 'open-review-flag',
    }
    plan = [
        {
            'id': pid,
            'golden': [f'G{i}'],
            'role': 'source-title' if i == 1 else 'root-main-text',
            'format': 'h1' if i == 1 else 'verse',
            'source': s,
            'source_sha256': digest(s),
        }
        for i, (pid, s) in enumerate(zip(ids, src, strict=True), 1)
    ]
    source = '---\nschema: paired-text/2\ntext-id: WORK\nedition: fixed\nlanguage: bo\n---\n\n' + ''.join(
        f"<!-- pair: {p['id']} | golden: {p['golden'][0]} | role: {p['role']} "
        f"| format: {p['format']} -->\n{p['source']}\n\n"
        for p in plan
    )
    target = (
        '---\nschema: paired-text/2\ntext-id: WORK\nsource-edition: fixed\ntranslation-edition: '
        'working\nlanguage: en\n---\n\n'
    ) + ''.join(f'<!-- pair: {pid} -->\n{e}\n\n' for pid, e in zip(ids, eng, strict=True))
    coverage = [
        {
            'pair': p['id'],
            'golden': p['golden'],
            'format': p['format'],
            'source_sha256': digest(p['source']),
            'english_sha256': digest(e),
            'notes': ['N-1'] if i < 2 else [],
        }
        for i, (p, e) in enumerate(zip(plan, eng, strict=True))
    ]
    from kanava.glossary_tables import COLUMNS

    values = {
        'source.md': source,
        'translation.md': target,
        'plan.json': plan,
        'notes.json': [note],
        'notes.md': '# Notes',
        'golden.jsonl': '\n'.join(
            json.dumps({'id': f'G{i}', 'text': s}, ensure_ascii=False) for i, s in enumerate(src, 1)
        ),
        'coverage.json': coverage,
        'layers.json': {'unresolved_supplements': []},
        'supplements.md': '',
        'glossary.csv': ','.join(COLUMNS) + '\nབོད་,Tibetan,,,,,,Established\n',
        'standard.md': '# Standard\nPreserve uncertainty.\n',
        'context.md': 'P1/P2/P3 test context',
        'review.md': 'External reviewer evidence.',
    }
    manifest = {
        'schema': 'kanava-completed/1',
        'profile': 'paired-text/2',
        'title': 'Imported test work',
        'source_revision': 'pinned-test-commit',
        'source': 'source.md',
        'translation': 'translation.md',
        'plan': 'plan.json',
        'golden': 'golden.jsonl',
        'coverage': 'coverage.json',
        'notes': 'notes.json',
        'note_document': 'notes.md',
        'historical_notes': [],
        'source_layers': 'layers.json',
        'supplements': 'supplements.md',
        'evidence': ['review.md'],
        'pair_ids': ids,
        'policy': {
            'name': 'Shared policy',
            'revision': 'fixed-policy',
            'glossary': 'glossary.csv',
            'standard': 'standard.md',
            'context': ['context.md'],
        },
    }
    return {'manifest': manifest, 'files': [file(p, v) for p, v in values.items()]}


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app, headers={'X-Kanava-Client': 'kanava-test'}) as client:
        yield client


def imported(client, count=5):
    response = client.post(
        '/api/completed-packages/import',
        json={'operation_id': identity('import_'), 'package': build_package(count)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def drain(s, limit=50):
    """Run every queued job. The worker CLI refuses any model call."""
    pipeline = Pipeline(s, NoModelCli())
    for _ in range(limit):
        if not pipeline.run_next():
            return pipeline
    raise AssertionError('The queue did not drain.')


def start(client, edition_id):
    response = client.post(
        f'/api/editions/{edition_id}/imported-acceptance', json={'operation_id': identity('accept_')}
    )
    assert response.status_code == 200, response.text
    return response.json()


def english(s, edition_id, count):
    with s.workspace.repo.connection() as db:
        return [s.workspace.draft(db, edition_id, sid) for sid in range(1, count + 1)]


def test_imported_english_is_committed_unchanged_with_truthful_provenance(client):
    s = client.app.state.services
    result = imported(client, 5)
    eid, pid = result['edition_id'], result['project_id']
    before = english(s, eid, 5)
    versions_path = f'/api/editions/{eid}/segments/1/versions'
    initial = client.get(versions_path).raise_for_status().json()['items'][0]
    assert initial['author'] == 'imported'
    with s.workspace.repo.transaction() as db:
        # Simulate the cached author from before the application could name the import.
        db.execute("UPDATE memory_versions SET author='unknown' WHERE record_id=?", (initial['record_id'],))
        db.execute("DELETE FROM metadata WHERE key='memory_versions_authors_v2'")
    exported = client.get(f"/api/completed-packages/{result['package_id']}/export")
    assert exported.status_code == 200, exported.text
    export = exported.json()
    assert export['files']
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert status['imported'] and status['pending'] == 5 and status['accepted'] == 0
    assert status['package']['source_revision'] == 'pinned-test-commit'
    # What a window opened before word links were removed still reads: no links, and nothing failed.
    assert (status['word_matching'], status['failed'], status['failures']) == (False, 0, [])

    job = start(client, eid)
    drain(s)  # No model call of any kind: the worker CLI would refuse one.

    with s.workspace.repo.connection() as db:
        kinds = [row[0] for row in db.execute('SELECT kind FROM jobs WHERE project_id=?', (pid,))]
        assert kinds == ['alignment']  # No AI review queued, although auto-review is on by default.
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM records WHERE kind='execution'").fetchone()[0] == 0
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['accepted'], status['accepted_unchanged'], status['pending']) == (5, 5, 0)
    assert status['words'] == 5 and status['phonetics'] == 5 and status['ready_possible']
    assert status['job']['job_id'] == job['job_id'] and status['job']['state'] == 'completed'
    assert status['job']['current_stage'] == 'imported_accepted' and status['job']['completed_segments'] == 5
    # Processing names the run for what it does, not for the kind it is queued under.
    summary = client.get(f"/api/jobs/{job['job_id']}/summary").raise_for_status().json()
    assert summary['imported'] is True and summary['job']['kind'] == 'alignment'

    r = s.workspace.repo
    with r.connection() as db:
        for sid, imported_draft in enumerate(before, 1):
            head = s.workspace.head(db, eid, sid)
            # Not a character of the English changed, nor its marks.
            assert head['target_text'] == imported_draft['text']
            assert digest(head['target_text']) == result['mappings'][sid - 1]['payload_sha256']
            assert s.editor.retained_marks(db, head) == imported_draft['marks']
            # Kanava accepts the imported English in its own name, with no word links.
            assert head['origin'] == 'agent' and head['request_id'] is None and head['attempt_id'] is None
            assert head['alignment'] == []
            change = r.document(db, head['change_record_ref'])
            assert change['actor'] == KANAVA_AUTOMATION
            lineage = r.document(db, change['lineage_ref'])
            assert lineage['kind'] == 'imported_english_acceptance' and lineage['actor'] == KANAVA_AUTOMATION
            assert lineage['english'] == 'imported package text, unchanged'
            assert lineage['source_revision'] == 'pinned-test-commit'
            assert (
                lineage['source_pair_id'] == f'WORK-{sid}' and lineage['package_id'] == result['package_id']
            )
            assert not {'alignment', 'word_matching'} & set(lineage)
            assert lineage['human_ready'] is False and lineage['ai_review'] == 'not performed'
            # The import baseline stays reachable through draft ancestry.
            previous = r.document(db, lineage['previous_draft_ref'])
            assert (
                previous['client_id'] == 'completed-package-import'
                and previous['text'] == imported_draft['text']
            )
            assert r.document(db, lineage['baseline_ref'])['source_pair_id'] == f'WORK-{sid}'
    history = client.get(f'/api/editions/{eid}/segments/1/history').json()
    assert history[0]['imported']['source_pair_id'] == 'WORK-1' and history[0]['by'] == KANAVA_AUTOMATION
    versions = client.get(versions_path).raise_for_status().json()['items']
    assert len(versions) > 1 and versions[0]['saved_by'] == KANAVA_AUTOMATION
    assert all(item['author'] == 'imported' for item in versions)
    assert versions[-1] == {**initial, 'current': False}
    page = client.get(f'/api/editions/{eid}/segments/1/history-page').json()
    assert page['items'][0]['imported']['source_revision'] == 'pinned-test-commit'
    # The original package export is unchanged, file for file.
    again = client.get(f"/api/completed-packages/{result['package_id']}/export")
    assert again.status_code == 200, again.text
    assert again.json() == export

    workflow = workflow_status(s, pid)
    edition = workflow['editions'][0]
    assert edition['translated'] == 5 and edition['structurally_valid'] == 5 and edition['reviewed'] == 0
    assert edition['uncommitted_drafts'] == 0 and edition['phonetics'] == 5
    assert {b['code'] for b in workflow['blockers']} == {'AI_REVIEW_MISSING_OR_STALE'}

    # Ready is now possible, and stays a human decision.
    token = AUDIT_ACTOR.set('agent')
    try:
        with pytest.raises(KanavaError) as refused:
            s.editor.ready(
                eid, 1, ReadyInput(ready=True, revision=1, acknowledge_findings=True), 'agent-ready'
            )
        assert refused.value.code == 'HUMAN_REVIEW_REQUIRED'
    finally:
        AUDIT_ACTOR.reset(token)
    token = AUDIT_ACTOR.set('local-user')
    try:
        assert s.editor.ready(
            eid, 1, ReadyInput(ready=True, revision=1, acknowledge_findings=True), 'human-ready'
        )['ready']
    finally:
        AUDIT_ACTOR.reset(token)


def edit(s, edition_id, segment_id, text):
    state = s.editor.state(edition_id, segment_id)
    return s.editor.save(
        edition_id,
        segment_id,
        DraftSave(
            client_id='editor',
            operation_id=identity(),
            text=text,
            expected_sequence=state['draft']['sequence'],
            expected_parent_revision=0,
        ),
    )


def test_english_changed_after_import_is_left_for_the_editor(client):
    s = client.app.state.services
    result = imported(client, 3)
    eid = result['edition_id']
    edited = edit(s, eid, 2, 'Dharma, revised.')
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['pending'], status['changed']) == (2, 1)
    assert status['changed_passages'] == [{'segment_id': 2, 'pair_id': 'WORK-2'}]
    start(client, eid)
    drain(s)
    with s.workspace.repo.connection() as db:
        assert s.workspace.head(db, eid, 2) is None
        assert s.workspace.draft(db, eid, 2)['text'] == edited['text']
        assert s.workspace.head(db, eid, 1) and s.workspace.head(db, eid, 3)
    # One draft remains, so the run does not claim the edition accepted.
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['accepted'], status['changed'], status['job']['current_stage']) == (
        2,
        1,
        'imported_drafts_remain',
    )


def test_translation_never_retranslates_or_overwrites_imported_english(client):
    s = client.app.state.services
    result = imported(client, 3)
    eid, pid, source_id = result['edition_id'], result['project_id'], result['source_edition_id']
    before = english(s, eid, 3)
    response = client.post(
        f'/api/projects/{pid}/process',
        headers={'X-Operation-Id': identity()},
        json={'source_edition_id': source_id, 'edition_ids': [eid]},
    )
    assert response.status_code == 409 and response.json()['code'] == 'IMPORTED_ENGLISH'
    # A run queued or retried some other way (Processing history, Auto-translate) still keeps it.
    with s.workspace.repo.transaction() as db:
        job_id = s.projects.enqueue_processing_in(db, pid, source_id, [eid], automatic=False)

    drain(s)
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT state FROM jobs WHERE id=?', (job_id,)).fetchone()[0] == 'completed'
        run = json.loads(
            db.execute(
                "SELECT e.data FROM jobs j JOIN entities e ON e.id=j.run_id WHERE j.id=?", (job_id,)
            ).fetchone()[0]
        )
        assert run['current_stage'] == 'imported_english_kept'
        assert not db.execute('SELECT 1 FROM proposal_state').fetchone()
        assert not db.execute('SELECT 1 FROM heads').fetchone()
    assert english(s, eid, 3) == before


def test_start_rules_and_cli_adapter(client, tmp_path, monkeypatch, capsys):
    from kanava import agent_cli

    s = client.app.state.services
    result = imported(client, 2)
    eid = result['edition_id']
    with s.workspace.repo.connection() as db:
        db.execute('BEGIN')
        assert s.imported_acceptance.imported(db, [eid, 'edition_other']) == [eid]
    other = client.post(
        '/api/editions/edition_missing/imported-acceptance', json={'operation_id': identity()}
    )
    assert other.status_code == 404
    monkeypatch.delenv('KANAVA_TOKEN_FILE', raising=False)
    monkeypatch.delenv('KANAVA_TOKEN', raising=False)
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kw: TestClient(client.app, base_url='http://testserver')
    )
    assert agent_cli.main(['--no-profile', 'imported-status', eid]) == 0
    assert json.loads(capsys.readouterr().out)['pending'] == 2
    assert agent_cli.main(['--no-profile', 'imported-accept', eid, '--operation-id', 'cli-accept']) == 0
    started = json.loads(capsys.readouterr().out)
    assert started['state'] == 'queued'
    # The same operation replays; a second concurrent run is refused.
    assert agent_cli.main(['--no-profile', 'imported-accept', eid, '--operation-id', 'cli-accept']) == 0
    assert json.loads(capsys.readouterr().out)['job_id'] == started['job_id']
    with pytest.raises(KanavaError) as running:
        s.imported_acceptance.start(eid, ImportedAcceptanceStart(operation_id='second'))
    assert running.value.code == 'ALREADY_RUNNING'
    with s.workspace.repo.connection() as db:
        payload = json.loads(
            db.execute('SELECT payload FROM jobs WHERE id=?', (started['job_id'],)).fetchone()[0]
        )
    assert set(payload['imported_acceptance']) == {'package_id', 'operation_id', 'started_by'}
    assert payload['edition_ids'] == [eid]
    # The batch settings of the run that asked a model for word links are gone with it.
    arguments = ['--no-profile', 'imported-accept', eid, '--operation-id', 'x', '--batch-size', '2']
    assert agent_cli.main(arguments) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'ARGUMENT_ERROR'
    refused = client.post(
        f'/api/editions/{eid}/imported-acceptance', json={'operation_id': identity(), 'batch_size': 2}
    )
    assert refused.status_code == 422


def test_a_paused_run_resumes_where_it_stopped(client, monkeypatch):
    s = client.app.state.services
    result = imported(client, 4)
    eid = result['edition_id']
    job = start(client, eid)
    pipeline = Pipeline(s, NoModelCli())
    accept, accepted = s.imported_acceptance._accept, []

    def pause_after_first(context, segment_id):
        accept(context, segment_id)
        accepted.append(segment_id)
        if len(accepted) == 1:
            pipeline.control(job['job_id'], 'pause')

    monkeypatch.setattr(s.imported_acceptance, '_accept', pause_after_first)
    pipeline.run_next()
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT state FROM jobs WHERE id=?', (job['job_id'],)).fetchone()[0] == 'paused'
        assert db.execute('SELECT count(*) FROM heads WHERE edition_id=?', (eid,)).fetchone()[0] == 1
    pipeline.control(job['job_id'], 'resume')
    while pipeline.run_next():
        pass
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert status['accepted'] == 4 and status['job']['state'] == 'completed'
    # The passage accepted before the pause was not accepted twice.
    assert [s.editor.state(eid, sid)['head']['revision'] for sid in range(1, 5)] == [1] * 4


def test_a_draft_changed_during_a_run_is_left_for_the_editor(client, monkeypatch):
    s = client.app.state.services
    result = imported(client, 6)
    eid = result['edition_id']
    start(client, eid)
    accept = s.imported_acceptance._accept

    def edit_meanwhile(context, segment_id):
        if segment_id == 1:  # An editor changes a waiting passage while the run is under way.
            edit(s, eid, 5, 'Edited meanwhile.')
        accept(context, segment_id)

    monkeypatch.setattr(s.imported_acceptance, '_accept', edit_meanwhile)
    drain(s)
    status = client.get(f'/api/editions/{eid}/imported-acceptance').json()
    assert (status['accepted'], status['changed']) == (5, 1)
    assert status['job']['current_stage'] == 'imported_drafts_remain'
    with s.workspace.repo.connection() as db:
        assert s.workspace.head(db, eid, 5) is None
        assert s.workspace.draft(db, eid, 5)['text'] == 'Edited meanwhile.'


def test_a_shared_editor_sees_the_status_but_only_the_owner_starts_a_run(hosted):
    from kanava.hosted import COOKIE

    app, owner, _first, second = hosted
    user = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}
    login(owner)
    imported = owner.post(
        '/api/completed-packages/import',
        headers=user,
        json={'operation_id': identity('import_'), 'package': build_package(2)},
    )
    assert imported.status_code == 200, imported.text
    project, edition = imported.json()['project_id'], imported.json()['edition_id']
    assert (
        owner.put(f'/api/projects/{project}/access', headers=user, json={'username': 'second'}).status_code
        == 200
    )
    editor = TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(second, 'session')})
    shared = editor.get(f'/api/editions/{edition}/imported-acceptance')
    assert shared.status_code == 200 and shared.json()['pending'] == 2 and shared.json()['can_start'] is False
    refused = editor.post(
        f'/api/editions/{edition}/imported-acceptance', headers=user, json={'operation_id': identity()}
    )
    assert refused.status_code == 403 and refused.json()['code'] == 'PROJECT_OWNER_REQUIRED'
    assert owner.get(f'/api/editions/{edition}/imported-acceptance').json()['can_start'] is True


def test_a_mixed_translation_request_records_the_imported_english_it_kept(client):
    s = client.app.state.services
    result = imported(client, 2)
    eid, pid, source_id, version = (
        result['edition_id'],
        result['project_id'],
        result['source_edition_id'],
        result['text_version_id'],
    )
    added = client.post(
        f'/api/projects/{pid}/editions',
        headers={'X-Operation-Id': identity()},
        json={'name': 'Readable', 'source_edition_id': source_id, 'text_version_id': version},
    )
    assert added.status_code == 200, added.text
    other = added.json()['edition']['translation_edition_id']
    response = client.post(
        f'/api/projects/{pid}/process',
        headers={'X-Operation-Id': identity()},
        json={'source_edition_id': source_id, 'edition_ids': [eid, other]},
    )
    assert response.status_code == 200 and response.json()['imported_editions_kept'] == [eid]
    with s.workspace.repo.connection() as db:
        events = [
            json.loads(s.workspace.repo.content(db, row[0]))
            for row in db.execute(
                "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='pipeline.imported_english_kept'",
                (pid,),
            )
        ]
    assert [event['edition_ids'] for event in events] == [[eid]] and events[0]['job_id'] == response.json()[
        'job_id'
    ]


def test_the_evidence_script_counts_only_imported_notes(client):
    """An editor's native note is not an imported note: the proof's count, actors and baseline ignore it."""
    from scripts.prove_imported_acceptance import notes

    result = imported(client, 3)
    pid, eid = result['project_id'], result['edition_id']
    before = notes(client, pid)
    assert [(n[1], n[2]) for n in before] == [('completed-package-import', 'N-1')]
    segment = client.get(f'/api/editions/{eid}/segments/3').json()['segment']
    saved = client.put(
        f'/api/projects/{pid}/annotations/native-note',
        json={
            'operation_id': identity(),
            'expected_revision': 0,
            'annotation': {
                'type': 'editorial',
                'body': 'An editor note.',
                'text_version_id': segment['text_version_id'],
                'segment_id': 3,
                'start': 0,
                'end': 1,
                'anchor_text': segment['source_text'][:1],
            },
        },
    )
    assert saved.status_code == 200, saved.text
    assert len(client.get(f'/api/projects/{pid}/annotations').json()) == 2
    assert notes(client, pid) == before
