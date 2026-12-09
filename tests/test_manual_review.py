import json

import pytest
from conftest import response_for, retain_execution
from test_pipeline import FixtureCli
from test_realignment import candidate, complete, decide
from test_research_memory import library as library

from kanava.completion_contracts import ProjectManage
from kanava.contracts import DraftCommit, DraftSave
from kanava.pipeline import Pipeline
from kanava.storage import identity


def checkpoint(s, eid, text='Edited words.', segment_id=1):
    state = s.editor.state(eid, segment_id)
    draft = s.editor.save(
        eid,
        segment_id,
        DraftSave(
            client_id='test',
            operation_id=identity(),
            text=text,
            expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
            expected_parent_revision=state['head']['revision'],
            alignment=state['head']['alignment'],
        ),
    )
    return s.editor.commit(
        eid,
        segment_id,
        DraftCommit(
            operation_id=identity(),
            expected_sequence=draft['sequence'],
            expected_parent_revision=state['head']['revision'],
            reason='Human checkpoint',
        ),
    )


def review_jobs(s):
    with s.workspace.repo.connection() as db:
        return [dict(row) for row in db.execute("SELECT * FROM jobs WHERE kind='review' ORDER BY rowid")]


@pytest.mark.parametrize('second_action', ['complete', 'pause', 'invalid', 'pause_retry'])
def test_queued_compatible_reviews_share_source_without_changing_job_controls(library, second_action):
    s, project, eid, _ = library
    s.management.update_project(
        project['project']['project_id'],
        ProjectManage(
            operation_id=identity(),
            expected_version=1,
            title='Batch review',
            processing={'mode': 'batch', 'batch_size': 2},
        ),
    )
    s.projects.ensure_words(project['source_edition']['active_text_version_id'], 2)
    request = s.translations.prepare([eid], 2, identity())
    response = response_for(request)
    response.outputs[0].alignment[0].source_token_ids = [1]
    response.outputs[0].alignment[1].source_token_ids = [2]
    s.translations.commit(request.request_id, retain_execution(s.workspace, request, response), response)
    first, second = checkpoint(s, eid), checkpoint(s, eid, 'Second words.', segment_id=2)
    first_job, second_job = [job['id'] for job in review_jobs(s)]
    fixture = FixtureCli(s)
    worker = Pipeline(s, fixture)
    if second_action == 'pause':
        fixture.during_call = lambda _: worker.control(second_job, 'pause')
    if second_action == 'pause_retry':
        fixture.during_call = lambda _: (
            worker.control(second_job, 'pause') if len(fixture.calls) == 2 else None
        )
    if second_action in {'invalid', 'pause_retry'}:

        def break_companion(operation, value):
            if hasattr(value, 'items'):
                value.items[1]['findings'][0]['source_token_ids'] = [999]
            return value

        fixture.transform_result = break_companion
    assert worker.run_next()
    assert worker.detail(first_job)['job']['state'] == 'completed'
    assert len(fixture.calls) == (2 if second_action in {'invalid', 'pause_retry'} else 1)
    context = fixture.calls[0][1]['context']
    assert {'whole_source', 'policy'} <= context['shared'].keys()
    assert [item['context']['pair'] for item in context['items']] == [first['revision'], second['revision']]
    assert [
        ({**context['shared'], **item['context']})['target_base']['draft_sequence']
        for item in context['items']
    ] == [first['draft']['sequence'], second['draft']['sequence']]
    assert len(s.editor.state(eid, 1)['reviews']) == 1
    if second_action in {'pause', 'pause_retry'}:
        assert worker.detail(second_job)['job']['state'] == 'paused'
        assert not s.editor.state(eid, 2)['reviews']
        fixture.during_call = None
        worker.control(second_job, 'resume')
    if second_action == 'invalid':
        assert worker.detail(second_job)['job']['state'] == 'queued'
        assert len(s.editor.state(eid, 2)['reviews']) == 1
        assert (
            fixture.calls[-1][1]['context']['pair']['pair_revision_id']
            == second['revision']['pair_revision_id']
        )
        assert (
            fixture.calls[-1][1]['previous_attempt_diagnostics']['error']['code']
            == 'ALIGNMENT_REFERENCE_INVALID'
        )
        assert len(s.editor.state(eid, 1)['reviews']) == 1
    assert worker.run_next()
    assert worker.detail(second_job)['job']['state'] == 'completed'
    assert len(fixture.calls) == {'complete': 1, 'pause': 2, 'invalid': 2, 'pause_retry': 3}[second_action]
    assert len(s.editor.state(eid, 2)['reviews']) == 1
    assert not s.editor.state(eid, 2)['ready']


def test_manual_checkpoint_automatically_reviews_exact_revision_without_changing_text(library):
    s, _, eid, _ = library
    accepted = checkpoint(s, eid)
    jobs = review_jobs(s)
    assert len(jobs) == 1 and jobs[0]['state'] == 'queued'
    payload = json.loads(jobs[0]['payload'])
    assert payload['pair_revision_id'] == accepted['revision']['pair_revision_id']
    assert payload['draft_sequence'] == accepted['draft']['sequence']
    fixture = FixtureCli(s)
    assert Pipeline(s, fixture).run_next()
    assert [c[0] for c in fixture.calls] == ['review']
    state = s.editor.state(eid, 1)
    assert (
        state['head'] == accepted['revision'] and state['draft'] == accepted['draft'] and not state['ready']
    )
    assert state['reviews'][0]['reviewer_kind'] == 'ai' and state['reviews'][0]['execution_ref']
    assert state['proposals'][0]['state'] == 'pending'
    context = fixture.calls[0][1]['context']
    assert context['whole_source']['source_text'] == 'བོད་ ཡིག།\n\nཆོས།'
    assert context['pair'] == accepted['revision']
    assert context['target_base']['draft_sequence'] == accepted['draft']['sequence']
    assert review_jobs(s)[0]['state'] == 'completed'


def test_intervening_same_text_draft_cannot_rebase_review_suggestions(library):
    s, _, eid, _ = library
    accepted = checkpoint(s, eid)
    fixture = FixtureCli(s)

    def edit(_):
        s.editor.save(
            eid,
            1,
            DraftSave(
                client_id='second-window',
                operation_id='during-review',
                text=accepted['draft']['text'],
                expected_sequence=accepted['draft']['sequence'],
                expected_parent_revision=2,
                alignment=accepted['draft']['alignment'],
                marks=[{'start': 0, 'end': 6, 'kind': 'italic'}],
            ),
        )

    fixture.during_call = edit
    assert Pipeline(s, fixture).run_next()
    state = s.editor.state(eid, 1)
    assert state['proposals'][0]['state'] == 'conflicted'
    assert state['proposals'][0]['base_draft_sequence'] == accepted['draft']['sequence']
    assert state['draft']['marks'][0]['kind'] == 'italic'
    assert state['head']['revision'] == 2 and not state['ready']


def test_reviews_remain_bound_to_each_historical_manual_revision(library):
    s, _, eid, _ = library
    old = checkpoint(s, eid)
    current = checkpoint(s, eid, 'Different words.')
    fixture = FixtureCli(s)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    state = s.editor.state(eid, 1)
    assert state['head'] == current['revision'] and state['reviews'] == []
    history = s.editor.history(eid, 1)
    assert (
        history[1]['pair_revision_id'] == old['revision']['pair_revision_id']
        and len(history[1]['reviews']) == 1
    )
    assert state['proposals'][0]['state'] == 'conflicted'
    assert worker.run_next()
    assert len(s.editor.state(eid, 1)['reviews']) == 1
    assert [p['context']['pair']['revision'] for _, p in fixture.calls] == [2, 3]


def test_review_queue_failure_rolls_back_checkpoint(library, monkeypatch):
    s, _, eid, pair = library
    monkeypatch.setattr(
        s.editor, 'on_committed', lambda *args: (_ for _ in ()).throw(RuntimeError('queue fixture failure'))
    )
    with pytest.raises(RuntimeError):
        checkpoint(s, eid)
    state = s.editor.state(eid, 1)
    assert state['head'] == pair and state['draft']['base_revision'] == 1
    assert review_jobs(s) == []


def test_manual_review_block_resume_does_not_duplicate_revision_or_findings(library):
    s, _, eid, _ = library
    accepted = checkpoint(s, eid)
    fixture = FixtureCli(s)
    fixture.fail_operation = 'review'
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    job = review_jobs(s)[0]
    assert job['state'] == 'blocked'
    assert s.editor.state(eid, 1)['head'] == accepted['revision']
    fixture.fail_operation = None
    worker.control(job['id'], 'resume')
    assert worker.run_next()
    assert len(s.editor.state(eid, 1)['reviews']) == 1
    assert len(s.editor.history(eid, 1)) == 2
    assert not s.editor.state(eid, 1)['ready']


def test_initial_tokens_schedule_repair_for_previously_unbound_draft(library):
    s, project, eid, _ = library
    version = project['source_edition']['active_text_version_id']
    draft = s.editor.save(
        eid,
        2,
        DraftSave(
            operation_id='early',
            client_id='test',
            text='A manual translation.',
            expected_sequence=0,
            expected_parent_revision=0,
        ),
    )
    assert draft['source_token_snapshot_id'] is None and s.realignment.list(eid, 2) == []
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {'actor': 'initial token fixture'})
    snapshot = s.projects.tokenize(version, 2, ['ཆོས', '།'], ref, operation_id='initial-tokens')
    item = s.realignment.list(eid, 2)[0]
    assert item['automatic'] and item['base']['source_snapshot_id'] == snapshot.token_snapshot_id
    assert s.editor.state(eid, 2)['draft'] == draft
    req, _ = candidate(s, item['request_id'])
    with s.workspace.repo.connection() as db:
        context = s.workspace.repo.document(db, req.context_ref)
        assert context['target_text'] == draft['text']
    complete(s, item)
    accepted = decide(s, item['request_id'])['draft']
    assert accepted['source_token_snapshot_id'] == snapshot.token_snapshot_id and accepted['alignment_valid']
    assert accepted['text'] == draft['text']
    s.projects.tokenize(version, 2, ['ཆོས', '།'], ref, operation_id='initial-tokens')
    assert len(s.realignment.list(eid, 2)) == 1


def test_processing_same_pair_again_retains_existing_review(library):
    s, _, eid, _ = library
    accepted = checkpoint(s, eid)
    fixture = FixtureCli(s)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    # Requeueing processing of an already reviewed immutable pair must not charge another model review.
    with s.workspace.repo.transaction() as db:
        job = review_jobs(s)[0]
        db.execute("UPDATE jobs SET state='queued' WHERE id=?", (job['id'],))
        run, version = s.workspace.repo.entity(db, job['run_id'], kind='pipeline_run')
        run['state'] = 'queued'
        s.workspace.repo.put_entity(db, job['run_id'], 'pipeline_run', run, version, run['project_id'])
    assert worker.run_next()
    assert len(fixture.calls) == 1
    assert worker.detail(job['id'])['run']['current_stage'] == 'ai_review_retained'
    assert len(s.editor.state(eid, 1)['reviews']) == 1
    assert s.editor.state(eid, 1)['head'] == accepted['revision']


def test_identical_checkpoint_reuses_attributed_review_without_preflight(library, monkeypatch):
    s, _, eid, _ = library
    first = checkpoint(s, eid)
    fixture = FixtureCli(s)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    original = s.editor.state(eid, 1)['reviews'][0]

    second = checkpoint(s, eid)
    monkeypatch.setattr(
        fixture, 'preflight', lambda *_: pytest.fail('Identical review should reuse retained evidence')
    )
    assert worker.run_next()
    assert len(fixture.calls) == 1
    state = s.editor.state(eid, 1)
    assert state['head'] == second['revision'] and not state['ready']
    retained = state['reviews'][0]
    assert retained['pair_revision_id'] != first['revision']['pair_revision_id']
    assert retained['reused_from_review_id'] == original['review_event_id']
    assert retained['execution_ref'] == original['execution_ref']
    assert retained['findings'] == original['findings']
