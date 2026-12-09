import json
from pathlib import Path

import pytest

from kanava.antigravity_inputs import PART_LIMIT, prepare, verify
from kanava.errors import KanavaError
from kanava.integrity import json_bytes


def delivered(files, log):
    events, records = [], []
    for index, (path, part) in enumerate(files.items(), 1):
        info = {'name': 'read_file', 'parameters': {'Path': path}}
        events.append(
            {
                'event': 'step_update',
                'step_update': {
                    'conversation_id': 'review-context',
                    'step_index': index,
                    'step_type': 'tool',
                    'state': 'DONE',
                    'tool_info': info,
                },
            }
        )
        records.append(
            {
                'step_index': index,
                'type': 'GENERIC',
                'status': 'DONE',
                'source': 'MODEL',
                'content': 'Created At: test\nShowing lines 1-1 of 1\n1: '
                + part['data'].decode('utf-8')
                + '\n(no newline at end of file)',
            }
        )
    log.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records))
    return events


def test_complete_unicode_request_round_trips_and_every_fragment_is_delivered(tmp_path):
    payload = json_bytes({'source': 'རིག་པ་' * 12000, 'notes': 'line one\nline two', 'items': list(range(20))})
    manifest, files = prepare(tmp_path, payload)
    assert len(files) > 2
    assert b''.join(p['data'] for p in files.values()) == payload
    assert all(0 < len(p['data']) <= PART_LIMIT for p in files.values())
    assert all(Path(path).read_bytes() == p['data'] for path, p in files.items())
    assert all(Path(path).stat().st_mode & 0o222 == 0 for path in files)
    public = json.loads(manifest)
    assert [x['part'] for x in public['available_files']] == list(range(1, len(files) + 1))
    assert all(x['path'] in files for x in public['available_files'])
    log = tmp_path / 'transcript.jsonl'
    events = delivered(files, log)
    remaining, evidence = verify(events, files, log, 'review-context')
    assert remaining == [] and evidence['mode'] == 'files'
    assert evidence['bytes'] == len(payload) and evidence['sha256'] == public['input_sha256']


@pytest.mark.parametrize('failure', ['omitted', 'changed', 'partial', 'outside', 'subagent'])
def test_missing_altered_partial_or_unapproved_input_never_verifies(tmp_path, failure):
    _, files = prepare(tmp_path, json_bytes({'source': 'བོད་' * 12000}))
    log = tmp_path / 'transcript.jsonl'
    events = delivered(files, log)
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    if failure == 'omitted':
        rows.pop()
    elif failure == 'changed':
        rows[0]['content'] += 'altered'
    elif failure == 'partial':
        rows[0]['content'] = rows[0]['content'].replace('Showing lines 1-1 of 1', 'Partial read: bytes 0-100')
    elif failure == 'outside':
        events[0]['step_update']['tool_info']['parameters']['Path'] = str(tmp_path.parent / 'other.txt')
    else:
        events[0]['step_update']['subagent_info'] = {'agent': 'other'}
    log.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    with pytest.raises(KanavaError) as exc:
        verify(events, files, log, 'review-context')
    assert exc.value.code == 'CONTEXT_UNVERIFIED'


@pytest.fixture
def file_cli(tmp_path, monkeypatch):
    import os
    import sys
    import textwrap

    script = tmp_path / 'agy'
    script.write_text(
        '#!'
        + sys.executable
        + '\n'
        + textwrap.dedent('''\
        import json, os, sys
        from pathlib import Path
        args = sys.argv
        marker = Path(os.environ['KANAVA_TEST_FILE_REVIEW'])
        state = json.loads(marker.read_text())
        if '-p' in args:
            print(json.dumps({'status':'SUCCESS','num_turns':0,'command':{'name':'usage','data':{'groups':[
                {'name':'Gemini Models','buckets':[{'window':'5h','remaining_fraction':state.get('remaining_fraction',.5),
                 'reset_time':'2099-01-01T00:00:00+00:00'}]}]}}}))
            raise SystemExit(0)
        wire = json.loads(args[args.index('--print')+1]) if '--print' in args else json.loads(
            json.loads(sys.stdin.readline())['message']['content'])
        schema = json.loads(Path(args[args.index('--json-schema')+1]).read_text())
        settings = json.loads(args[args.index('--settings')+1])
        print(json.dumps({'event':'init','init':{'model':args[args.index('--model')+1],
            'agent':args[args.index('--agent')+1],'permission_mode':settings['toolPermission'],'json_schema':schema}}))
        cid = '8a19bf01-b621-4954-b769-420b541db31b'
        log = Path.home()/'.gemini'/'antigravity-cli'/'brain'/cid/'.system_generated'/'logs'/'transcript_full.jsonl'
        log.parent.mkdir(parents=True,exist_ok=True)
        state['calls'] += 1
        state.setdefault('file_calls', []).append(bool(wire.get('available_files')))
        if state.get('initial_failure') and state['calls']==1:
            marker.write_text(json.dumps(state))
            print(json.dumps({'event':'result','result':{'status':'ERROR','error':'Temporary transport failure'}}))
            raise SystemExit(1)
        if state.get('truncate_once') and state['calls']==state.get('truncate_call',1) and not wire.get('available_files'):
            log.write_text(json.dumps({'type':'PLANNER_RESPONSE','status':'DONE',
                'content':'Cannot review <truncated 12345 bytes>','thinking':'private'})+'\\n')
            marker.write_text(json.dumps(state))
            print(json.dumps({'event':'result','result':{'status':'SUCCESS','conversation_id':cid}}))
            raise SystemExit(0)
        chunks, rows = [], []
        for index, item in enumerate(wire['available_files'],1):
            path = item['path']; data=Path(path).read_bytes(); chunks.append(data)
            claimed = path if state.get('mode')!='outside' else str(Path(path).parent.parent/'other.txt')
            print(json.dumps({'event':'step_update','step_update':{'conversation_id':cid,'step_index':index,
                'step_type':'tool','state':'DONE','tool_info':{'name':'read_file','parameters':{'Path':claimed},
                'output':str(len(data))+' bytes'}}}))
            body='Created At: test\\nShowing lines 1-1 of 1\\n1: '+data.decode()+'\\n(no newline at end of file)'
            if state.get('mode')=='altered' and index==1:body+='different'
            rows.append({'step_index':index,'type':'GENERIC','status':'DONE','source':'MODEL','content':body})
        if state.get('mode')=='missing':rows.pop()
        rows.append({'step_index':999,'type':'PLANNER_RESPONSE','thinking':'private reasoning'})
        log.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\\n' for x in rows))
        prompt=json.loads(b''.join(chunks)); items=prompt['context']['items']
        response={'items':[{'request_id':x['request_id'],'outcome':'pass','findings':[]} for x in items]}
        if state.get('mode')=='null_finding':response['items'][0]['findings']=[None]
        if 'result_json' in schema.get('properties',{}):
            assert wire['review_response_schema']['properties']['items']['type']=='array'
            response={'result_json':json.dumps(response)}
            if state.get('mode')=='malformed_inner':response['result_json']='not JSON'
        state['paths']=[x['path'] for x in wire['available_files']]; marker.write_text(json.dumps(state))
        if state.get('missing_second') and state['calls']==2:
            print(json.dumps({'event':'result','result':{'status':'SUCCESS','conversation_id':cid}}))
            raise SystemExit(0)
        print(json.dumps({'event':'result','result':{'status':'SUCCESS','conversation_id':cid,'structured_output':response}}))
        ''')  # noqa: E501
    )
    script.chmod(0o700)
    state = tmp_path / 'file-review-state.json'
    state.write_text(json.dumps({'calls': 0, 'mode': 'valid'}))
    monkeypatch.setenv('PATH', f'{tmp_path}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('HOME', str(tmp_path / 'provider-home'))
    monkeypatch.setenv('KANAVA_AI_REVIEW_TRANSPORT', 'antigravity')
    monkeypatch.setenv('KANAVA_TEST_FILE_REVIEW', str(state))
    return state


@pytest.mark.parametrize(
    'mode', ['valid', 'missing', 'altered', 'outside', 'null_finding', 'malformed_inner']
)
def test_native_execution_verifies_all_file_parts_before_accepting_a_review(tmp_path, file_cli, mode):
    from kanava.antigravity_review import AntigravityReview
    from kanava.api import Services
    from kanava.batch_processing import BatchResponse, ReviewItem
    from kanava.contracts import ExecutionProfile, GeminiReviewProfile

    state = json.loads(file_cli.read_text())
    state['mode'] = mode
    file_cli.write_text(json.dumps(state))
    services = Services(tmp_path / 'library')
    prompt = {
        'context': {'items': [{'request_id': f'item-{n}'} for n in range(20)], 'whole_source': 'བོད་' * 20000}
    }
    result = AntigravityReview(services.workspace).execute(
        'file-request',
        prompt,
        BatchResponse[ReviewItem],
        GeminiReviewProfile.from_execution(ExecutionProfile()),
    )
    if mode != 'valid':
        assert result.error['code'] == (
            'SCHEMA_INVALID' if mode in {'null_finding', 'malformed_inner'} else 'CONTEXT_UNVERIFIED'
        )
        if mode == 'null_finding':
            assert result.error['diagnostics'][0]['path'] == 'items.0.findings.0'
        assert not result.execution.context_verified and result.value is None
        return
    assert result.execution.status == 'completed' and result.execution.context_verified
    assert len(result.value.items) == 20
    args = result.execution.command
    assert '--print' in args and '--input-format' not in args
    settings = json.loads(args[args.index('--settings') + 1])
    assert settings['toolPermission'] == 'request-review'
    assert (
        'write_file(*)' in settings['permissions']['deny'] and 'command(*)' in settings['permissions']['deny']
    )
    paths = json.loads(file_cli.read_text())['paths']
    assert settings['permissions']['allow'] == [f'read_file({path})' for path in paths]
    assert all(not Path(path).exists() for path in paths)
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.document(db, result.execution.prompt_ref) == prompt
        row = db.execute(
            "SELECT artifact_ref FROM events WHERE entity_id='file-request' AND kind='execution.finished'"
        ).fetchone()
        assert services.workspace.repo.document(db, row[0])['input_delivery']['bytes'] == len(
            json_bytes(prompt)
        )


@pytest.mark.parametrize('missing_second,initial_failure', [(False, False), (True, False), (False, True)])
def test_inline_truncation_automatically_retries_with_complete_input_files(
    tmp_path, file_cli, missing_second, initial_failure
):
    from test_pipeline import FixtureCli

    from kanava.api import Services
    from kanava.contracts import ProjectCreate

    state = json.loads(file_cli.read_text())
    state['truncate_once'] = True
    state['missing_second'] = missing_second
    state['initial_failure'] = initial_failure
    state['truncate_call'] = 2 if initial_failure else 1
    file_cli.write_text(json.dumps(state))
    services = Services(tmp_path / 'library')
    worker = services.pipeline
    native = worker.cli.execute
    fixture = FixtureCli(services)
    original = fixture.execute
    fixture.execute = lambda request, operation, *args, **kw: (native if operation == 'review' else original)(
        request, operation, *args, **kw
    )
    worker.cli = fixture
    project = services.projects.create(
        ProjectCreate(text='བོད་ ཡིག།\n\nབོད་ ཡིག།', processing={'mode': 'batch', 'batch_size': 2}),
        'file-fallback',
    )
    assert worker.run_next()
    detail = worker.detail(project['job_id'])
    assert detail['job']['state'] == 'completed'
    review = next(x for x in detail['steps'] if x['operation'] == 'review')
    attempts = 3 if missing_second or initial_failure else 2
    assert len(review['attempt_ids']) == attempts
    state = json.loads(file_cli.read_text())
    assert state['calls'] == attempts
    assert state['file_calls'] == (
        [False, False, True] if initial_failure else [False] + [True] * (attempts - 1)
    )


def test_resumed_request_keeps_files_after_an_intermediate_missing_verdict(tmp_path, file_cli):
    from kanava.antigravity_review import AntigravityReview
    from kanava.api import Services
    from kanava.batch_processing import BatchResponse, ReviewItem
    from kanava.contracts import ExecutionProfile, GeminiReviewProfile

    state = json.loads(file_cli.read_text())
    state.update(truncate_once=True, missing_second=True)
    file_cli.write_text(json.dumps(state))
    directory = tmp_path / 'library'
    services = Services(directory)
    reviewer = AntigravityReview(services.workspace)
    prompt = {'context': {'items': [{'request_id': 'pending-review'}]}}
    profile = GeminiReviewProfile.from_execution(ExecutionProfile())
    first = reviewer.execute('resumed-request', prompt, BatchResponse[ReviewItem], profile)
    assert first.error['code'] == 'REVIEW_INPUT_TRUNCATED'
    second = reviewer.execute(
        'resumed-request',
        {**prompt, 'previous_attempt_diagnostics': {'error': first.error}},
        BatchResponse[ReviewItem],
        profile,
    )
    assert second.error['code'] == 'REVIEW_OUTPUT_MISSING'
    # A restarted worker reconstructs diagnostics from the latest durable failure.
    resumed = AntigravityReview(Services(directory).workspace)
    third = resumed.execute(
        'resumed-request',
        {**prompt, 'previous_attempt_diagnostics': {'error': second.error}},
        BatchResponse[ReviewItem],
        profile,
    )
    assert third.execution.status == 'completed'
    assert json.loads(file_cli.read_text())['file_calls'] == [False, True, True]


def test_quota_reclassification_preserves_observed_cutoff_after_usage_refresh(tmp_path, file_cli):
    from kanava.antigravity_review import AntigravityReview, connection, usage_status
    from kanava.api import Services
    from kanava.batch_processing import BatchResponse, ReviewItem
    from kanava.contracts import ExecutionProfile, GeminiReviewProfile

    state = json.loads(file_cli.read_text())
    state.update(truncate_once=True, remaining_fraction=0)
    file_cli.write_text(json.dumps(state))
    services = Services(tmp_path / 'library')
    reviewer = AntigravityReview(services.workspace)
    prompt = {'context': {'items': [{'request_id': 'quota-cutoff-review'}]}}
    profile = GeminiReviewProfile.from_execution(ExecutionProfile())
    first = reviewer.execute('quota-cutoff', prompt, BatchResponse[ReviewItem], profile)
    assert first.error['code'] == 'RATE_LIMITED'
    state = json.loads(file_cli.read_text())
    state['remaining_fraction'] = 0.5
    file_cli.write_text(json.dumps(state))
    executable, env = connection(services.workspace.repo)
    selector = f'{profile.model}-{profile.reasoning}'
    assert not usage_status(services.workspace, executable, env, selector)['exhausted']
    second = reviewer.execute(
        'quota-cutoff',
        {**prompt, 'previous_attempt_diagnostics': {'error': first.error}},
        BatchResponse[ReviewItem],
        profile,
    )
    assert second.execution.status == 'completed'
    assert json.loads(file_cli.read_text())['file_calls'] == [False, True]
