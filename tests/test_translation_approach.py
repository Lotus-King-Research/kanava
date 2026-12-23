"""Word, Balanced and Expressive: one text each in the software, chosen per project and sent by every
automatic step that writes, checks or edits the English (kanava.approach)."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_external_reviews import review_work
from test_project_pipeline import EditorialCli, run_all
from test_project_ready import SignoffFixture

from kanava import approach, external_reviews, final_edit, note_tasks, review_prompt, signoff, translation
from kanava.api import Services, create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import ReviewResponse
from kanava.integrity import digest, json_bytes
from kanava.note_contracts import ThreadPost
from kanava.pipeline import Pipeline
from kanava.review_contracts import ReviewRunStart
from kanava.review_prompt import compact_review_prompt
from kanava.storage import identity
from scripts.annotation_fixture import NoteCli
from scripts.serve_test import seed

external_review_work = review_work

STEPS = {
    'translation': translation.TRANSLATION_INSTRUCTIONS,
    'correction': translation.TRANSLATION_INSTRUCTIONS + translation.FIX_INSTRUCTIONS,
    'review': review_prompt.INSTRUCTIONS,
    'final edit': final_edit.INSTRUCTIONS,
    'sign-off preparation': signoff.EDITOR_INSTRUCTIONS,
    'note reply': note_tasks.INSTRUCTIONS,
    'external review': external_reviews.REVIEW_INSTRUCTIONS,
}


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app, headers={'X-Kanava-Client': 'approach-test'}) as http:
        yield http, app.state.services


def create(http, **options):
    response = http.post(
        '/api/projects',
        headers={'X-Operation-Id': str(uuid4())},
        json={'title': 'Approach', 'text': 'བོད་ ཡིག།\n\nབོད་ ཡིག།', **options},
    )
    assert response.status_code == 200, response.text
    return response.json()


def manage(http, project, **changes):
    response = http.patch(
        f"/api/projects/{project['project_id']}/management",
        json={
            'operation_id': str(uuid4()),
            'expected_version': project.get('entity_version', 1),
            'title': project['title'],
            **changes,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_each_approach_is_one_text_that_no_step_carries_on_its_own():
    assert set(approach.TEXTS) == set(approach.APPROACHES) == {'word', 'balanced', 'expressive'}
    for name, base in STEPS.items():
        assert 'translation approach set out below' in base, name
        assert 'rephrase naturally' not in base, name
        assert not any(text in base for text in approach.TEXTS.values()), name
    # Balanced is what the instructions and the shared standard said before projects chose an approach.
    assert 'the translation may rephrase naturally.' in approach.TEXTS['balanced']
    assert 'systematically recognizable' in approach.TEXTS['balanced']
    assert 'systematically recognizable' in approach.TEXTS['word']
    assert 'recognizable' not in approach.TEXTS['expressive']
    assert approach.instructions() == approach.instructions('balanced') == '\n' + approach.TEXTS['balanced']
    mixed = approach.instructions('word', 'expressive', 'word')
    assert mixed.count('Translation approach:') == 2 and 'each policy names its own' in mixed


def test_balanced_is_left_out_so_earlier_projects_and_snapshots_read_as_before(client):
    http, services = client
    created = create(http, auto_process=False)
    project, edition_id = created['project'], created['editions'][0]['translation_edition_id']
    repo, policies, source = services.workspace.repo, services.policies, 'བོད་ ཡིག།'
    assert 'approach' not in project

    def snapshot():
        with repo.connection() as db:
            return policies.effective(db, services.workspace.edition(db, edition_id))

    def stored():
        with repo.connection() as db:
            row = db.execute('SELECT data FROM entities WHERE id=?', (project['project_id'],)).fetchone()
            return json.loads(row[0])

    before = snapshot()
    assert 'approach' not in before and 'approach' not in stored()

    project = manage(http, project, approach='word')
    assert project['approach'] == stored()['approach'] == 'word'
    word = snapshot()
    assert word == {**before, 'approach': 'word'}
    # Another approach puts nothing out of date, and a review someone asks for runs under it.
    assert policies.currency(word, source) == policies.currency(before, source)
    assert policies.fingerprint(word, source) != policies.fingerprint(before, source)
    status = http.get(f"/api/projects/{project['project_id']}/translation-workflow").json()
    assert status['approach'] == 'word'

    # A window opened before the setting existed sends none: the project keeps its approach.
    project = manage(http, project, description='Kept as it was.')
    assert project['approach'] == 'word'

    project = manage(http, project, approach='balanced')
    assert 'approach' not in project and 'approach' not in stored()
    assert digest(json_bytes(snapshot())) == digest(json_bytes(before))


def test_translation_review_and_final_edit_send_the_project_approach(client):
    http, services = client
    cli = EditorialCli(services)
    cli.group_size = 2
    services.pipeline.cli = cli
    create(
        http,
        text='\n\n'.join(['བོད་ ཡིག།'] * 4),
        approach='expressive',
        fully_automatic=True,
    )
    run_all(services.pipeline)
    sent = approach.instructions('expressive')
    seen = set()
    for operation, prompt in cli.calls:
        if operation == 'review':
            prompt = compact_review_prompt(services.workspace, prompt)
        if operation in {'translation', 'review', 'final_edit'}:
            assert sent in prompt['instructions'], operation
            assert approach.TEXTS['balanced'] not in prompt['instructions'], operation
            seen.add(operation)
    assert seen == {'translation', 'review', 'final_edit'}
    # Translation groups go to the model together with the instructions each passage's request carries.
    assert any('items' in prompt['context'] for operation, prompt in cli.calls if operation == 'translation')


def test_a_correction_keeps_to_the_approach(client):
    http, services = client
    services.pipeline.cli = EditorialCli(services)
    created = create(http, approach='word')
    run_all(services.pipeline)
    edition_id = created['editions'][0]['translation_edition_id']
    head = http.get(f'/api/editions/{edition_id}/segments/1').json()['head']
    repair = {
        'pair_revision_id': head['pair_revision_id'],
        'review_event_id': 'review_fixture',
        'outcome': 'changes_requested',
        'findings': [],
        'editorial_notes': [],
        'round': 1,
        'round_limit': 3,
    }
    request = services.translations.prepare([edition_id], 1, identity('request_'), repair=repair)
    with services.workspace.repo.connection() as db:
        instructions = services.workspace.repo.document(db, request.prompt_snapshot_ref)['instructions']
    assert instructions == (
        translation.TRANSLATION_INSTRUCTIONS + translation.FIX_INSTRUCTIONS + approach.instructions('word')
    )


def test_signoff_preparation_judges_findings_by_the_approach(tmp_path):
    app = create_app(tmp_path, allowed_hosts=['testserver'], enable_workers=False)
    services = app.state.services
    fixture = SignoffFixture(services)
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    services.pipeline.cli = fixture
    with TestClient(app, headers={'X-Kanava-Client': 'approach-test'}) as http:
        create(http, approach='word', prepare_signoff=True)
        while services.pipeline.run_next():
            pass
    (prepared,) = [
        prompt for _, prompt in fixture.calls if prompt['context'].get('stage') == 'signoff_preparation'
    ]
    assert prepared['instructions'].startswith(signoff.EDITOR_INSTRUCTIONS + approach.instructions('word'))


def test_a_translator_reply_to_a_note_keeps_to_the_approach(tmp_path):
    services = Services(tmp_path)
    seeded = seed(services)
    with services.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    project_id = seeded['project']['project_id']
    edition_id = seeded['editions'][0]['translation_edition_id']
    services.management.update_project(
        project_id,
        ProjectManage(
            operation_id=identity(),
            expected_version=1,
            title=seeded['project']['title'],
            approach='expressive',
        ),
    )
    services.note_threads.post(
        project_id,
        ThreadPost(
            operation_id=identity(),
            note_id=identity('note_'),
            edition_id=edition_id,
            body='Please make this read more naturally.',
            segment_id=1,
            assigned_to='translator',
        ),
    )
    cli = NoteCli(services)
    assert Pipeline(services, cli).run_next()
    (prompt,) = cli.calls
    assert prompt['instructions'].startswith(note_tasks.INSTRUCTIONS + approach.instructions('expressive'))


def test_an_external_review_run_is_told_the_project_approach(external_review_work):
    services, created, edition_id, _, _ = external_review_work
    project = created['project']
    services.management.update_project(
        project['project_id'],
        ProjectManage(operation_id=identity(), expected_version=1, title=project['title'], approach='word'),
    )
    run_id = services.external_reviews.start(
        project['project_id'],
        ReviewRunStart(
            operation_id=identity(),
            translation_edition_id=edition_id,
            expected_text_version_id=created['source_edition']['active_text_version_id'],
            label='Review under Word',
            lead_reviewer_id='fixture-lead',
            checker_ids=['fixture-checker'],
            adjudicator_ids=['fixture-owner'],
            edit_authority='draft_corrections',
            expected_segment_count=4,
        ),
    )['run_id']
    repo = services.workspace.repo
    with repo.connection() as db:
        run = services.external_reviews.load_run(db, run_id)
        told = repo.document(db, run['instructions_ref'])['instructions']
    assert told == external_reviews.REVIEW_INSTRUCTIONS + approach.instructions('word')
