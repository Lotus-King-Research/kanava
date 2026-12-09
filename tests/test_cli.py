import json
import os
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from kanava import cli as cli_module
from kanava.cli import TEXT_ONLY_INSTRUCTIONS, Cli
from kanava.contracts import ExecutionProfile, TokenizationResponse
from kanava.errors import KanavaError


@pytest.fixture
def cli_process(tmp_path):
    script = tmp_path / 'fake-codex'
    script.write_text('''#!/usr/bin/env python3
import json,sys,time
from pathlib import Path
args=sys.argv
prompt=json.load(sys.stdin)
if prompt.get('sleep'): time.sleep(10)
response={'tokens':['བོད་','ཡིག','།']}
if prompt.get('invalid'): response={'tokens':['x'],'unexpected':True}
text=json.dumps(response,ensure_ascii=False)
Path(args[args.index('--output-last-message')+1]).write_text(text)
print(json.dumps({'type':'thread.started','thread_id':'fixture-thread'}))
print(json.dumps({'type':'turn.started'}))
for event in prompt.get('events',[]): print(json.dumps(event))
if prompt.get('tool'): print(json.dumps({'type':'item.completed','item':{'type':'command_execution','command':'unwanted'}}))
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':text}}))
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':100,'cached_input_tokens':25,'output_tokens':20,'reasoning_output_tokens':10}}))
''')  # noqa: E501
    script.chmod(0o755)
    return {
        'schema_version': 1,
        'executable': str(script),
        'cli_version': 'fixture',
        'authentication': 'ChatGPT',
        'requested_model': 'gpt-6.2-sol',
        'requested_reasoning': 'max',
        'context_window': 272000,
        'effective_context_window': 258400,
        'model_metadata': {'schema_version': 1, 'slug': 'gpt-6.2-sol'},
    }


@pytest.fixture
def timed_cli(work, cli_process, monkeypatch):
    cli = Cli(work[0])
    scheduled = deque()
    elapsed = 0.0
    epoch = 1_800_000_000

    def advance(seconds):
        nonlocal elapsed
        elapsed = round(elapsed + seconds, 3)
        while scheduled and scheduled[0][0] <= elapsed:
            at, deliver = scheduled.popleft()
            deliver(at)

    clock = SimpleNamespace(monotonic=lambda: elapsed, time=lambda: epoch + elapsed, sleep=advance)
    monkeypatch.setattr(cli_module, 'time', clock)

    def run(events, *, finish=None, timeout=1, operation='translation', prepare=None):
        process = SimpleNamespace(returncode=None)
        process.poll = lambda: process.returncode

        def launch(args, *, stdin, stdout, stderr, env, start_new_session):
            root = Path(args[-1]).parent
            trace = Path(env['CODEX_ROLLOUT_TRACE_ROOT']) / 'trace-test'
            trace.mkdir(parents=True)
            if prepare:
                prepare(trace, stderr)

            def emit(at, payload):
                with (trace / 'trace.jsonl').open('a') as stream:
                    stream.write(
                        json.dumps(
                            {
                                'schema_version': 1,
                                'wall_time_unix_ms': round((epoch + at) * 1000),
                                'payload': payload,
                            }
                        )
                        + '\n'
                    )

            def complete(at):
                command = json.loads((root / 'command.json').read_text())['command']
                subprocess.run(command, stdin=stdin, stdout=stdout, stderr=stderr, env=env, check=True)
                (root / 'process.json').write_text(
                    json.dumps(
                        {
                            'state': 'finished',
                            'exit_code': 0,
                            'completed_at': epoch + at,
                            'completed_monotonic': at,
                        }
                    )
                )
                process.returncode = 0

            scheduled.extend((at, partial(emit, payload=payload)) for at, payload in events)
            if finish is not None:
                scheduled.append((finish, complete))
            advance(0)
            return process

        def stop(child):
            if child.returncode is None:
                child.returncode = -15

        monkeypatch.setattr(
            cli_module,
            'subprocess',
            SimpleNamespace(Popen=launch, SubprocessError=subprocess.SubprocessError),
        )
        monkeypatch.setattr(cli, 'stop', stop)
        profile = ExecutionProfile().model_copy(update={'timeout_seconds': timeout})
        result = cli.execute('req', operation, {}, TokenizationResponse, profile, preflight=cli_process)
        with cli.r.connection() as db:
            ref = db.execute(
                "SELECT artifact_ref FROM events WHERE entity_id='req' AND kind='execution.finished'"
            ).fetchone()[0]
            return result, cli.r.document(db, ref)['cli_diagnostics']

    return SimpleNamespace(cli=cli, clock=clock, advance=advance, run=run)


INFERENCE_STARTED = {'type': 'inference_started'}
CAPACITY_FAILURE = {'type': 'inference_failed', 'error': 'Selected model is at capacity.'}


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_cli_schema_and_logs_retained_in_one_shot(work, cli_process, failed_attempt_cleanup, cleanup_fails):
    w, *_ = work
    failed = failed_attempt_cleanup(w.repo) if cleanup_fails else []
    result = Cli(w).execute(
        'req',
        'tokenization',
        {'source': 'བོད་ ཡིག།'},
        TokenizationResponse,
        ExecutionProfile(),
        preflight=cli_process,
    )
    scratch = w.repo.directory / "runtime" / result.execution.attempt_id
    assert scratch.exists() == cleanup_fails
    assert failed == ([result.execution.attempt_id] if cleanup_fails else [])
    assert result.value.tokens == ['བོད་', 'ཡིག', '།']
    assert result.execution.context_verified and result.execution.status == 'completed'
    assert result.execution.token_usage.cached_input_tokens == 25
    assert result.execution.token_usage.reasoning_output_tokens == 10
    assert result.execution.effective_model is None  # Never claim effective settings absent from CLI output.
    with w.repo.connection() as db:
        assert w.repo.document(db, result.execution.response_ref)['tokens'][0] == 'བོད་'
        assert b'turn.completed' in w.repo.content(db, result.execution.stdout_ref)
        prompt = w.repo.document(db, result.execution.prompt_ref)
        assert prompt['source'] == 'བོད་ ཡིག།'
        audit = db.execute(
            "SELECT artifact_ref FROM events WHERE kind='execution.context_checked'"
        ).fetchone()
        instructions_ref = w.repo.document(db, audit[0])['instructions_ref']
        assert w.repo.content(db, instructions_ref).decode() == TEXT_ONLY_INSTRUCTIONS
    command = result.execution.command
    assert command[command.index('--model') + 1] == 'gpt-6.2-sol'
    assert 'model_reasoning_effort="max"' in command
    assert result.execution.requested_model == 'gpt-6.2-sol'
    assert result.execution.requested_reasoning == 'max'
    assert '--ignore-user-config' in command
    assert 'project_doc_max_bytes=0' in command
    assert any(arg.startswith('model_instructions_file=') for arg in command)
    assert {command[i + 1] for i, arg in enumerate(command[:-1]) if arg == '--disable'} >= {
        'multi_agent',
        'multi_agent_v2',
        'apps',
        'enable_mcp_apps',
        'code_mode',
    }
    assert '--sandbox' in result.execution.command
    assert 'read-only' in result.execution.command
    assert not any('dangerously' in arg for arg in result.execution.command)


@pytest.mark.parametrize('version,supported', [('0.162.0', False), ('0.166.0', True)])
def test_cli_preflight_requires_sol_6_2_support(work, tmp_path, monkeypatch, version, supported):
    executable = tmp_path / 'codex'
    executable.write_text(
        f'#!/bin/sh\nif [ "$1" = --version ]; then echo "codex-cli {version}"; '
        'else echo "Logged in using ChatGPT"; fi\n'
    )
    executable.chmod(0o755)
    (tmp_path / 'models_cache.json').write_text(
        json.dumps(
            {
                'models': [
                    {
                        'slug': 'gpt-6.2-sol',
                        'supported_reasoning_levels': [{'effort': 'max'}],
                        'context_window': 1000000,
                        'effective_context_window_percent': 95,
                    }
                ]
            }
        )
    )
    cli = Cli(work[0])
    monkeypatch.setattr(cli, 'credential_file', lambda: tmp_path / 'auth.json')
    profile = ExecutionProfile(executable=str(executable))

    if supported:
        assert cli.preflight(profile)['requested_reasoning'] == 'max'
    else:
        with pytest.raises(KanavaError, match='requires Codex CLI 0.166.0') as error:
            cli.preflight(profile)
        assert error.value.code == 'MODEL_UNAVAILABLE'


def test_cli_refreshes_cached_preflight_after_managed_update(work, cli_process, tmp_path, monkeypatch):
    current = tmp_path / 'codex'
    release = Path(cli_process['executable']).resolve()
    current.symlink_to(release)
    monkeypatch.setenv('KANAVA_CODEX_UPDATER', '/path/to/updater')
    monkeypatch.setenv('PATH', str(tmp_path), prepend=os.pathsep)
    cli = Cli(work[0])
    monkeypatch.setattr(
        cli, 'preflight', lambda profile: {**cli_process, 'executable': cli.executable(profile)}
    )
    stale = {**cli_process, 'executable': str(tmp_path / 'old-release')}

    result = cli.execute('req', 'tokenization', {}, TokenizationResponse, ExecutionProfile(), preflight=stale)

    assert result.execution.status == 'completed'
    assert result.execution.command[0] == str(release)


@pytest.mark.parametrize(
    'prompt,code', [({'invalid': True}, 'SCHEMA_INVALID'), ({'tool': True}, 'CONTEXT_UNVERIFIED')]
)
def test_cli_never_accepts_malformed_or_tool_using_result(work, cli_process, prompt, code):
    w, *_ = work
    result = Cli(w).execute(
        'req', 'tokenization', prompt, TokenizationResponse, ExecutionProfile(), preflight=cli_process
    )
    assert result.value is None and result.error['code'] == code and not result.execution.context_verified
    assert result.execution.token_usage.input_tokens == 100
    with w.repo.connection() as db:
        assert w.repo.content(db, result.execution.stdout_ref)
        assert w.repo.content(db, result.execution.response_ref)


def test_cli_cancellation_retains_attributed_attempt(work, cli_process):
    cancel = threading.Event()
    cancel.set()
    result = Cli(work[0]).execute(
        'req',
        'tokenization',
        {'sleep': True},
        TokenizationResponse,
        ExecutionProfile(),
        cancel=cancel,
        preflight=cli_process,
    )
    assert result.execution.status == 'cancelled'
    assert result.error['code'] == 'EXECUTION_CANCELLED'


@pytest.mark.parametrize(
    'provider_error,code',
    [
        ('Selected model is at capacity. Please try a different model.', 'MODEL_AT_CAPACITY'),
        ('stream disconnected before completion: private provider payload', 'INFERENCE_RETRYING'),
    ],
)
def test_provider_failure_is_visible_while_cli_still_retries(
    tmp_path, cli_process, monkeypatch, provider_error, code
):
    from fastapi.testclient import TestClient

    from kanava.api import create_app

    Path(cli_process['executable']).write_text(f'''#!/usr/bin/env python3
import json,os,sys,time
from pathlib import Path
json.load(sys.stdin)
trace=Path(os.environ['CODEX_ROLLOUT_TRACE_ROOT'])/'trace-test'
trace.mkdir(parents=True)
event={{'schema_version':1,'wall_time_unix_ms':int(time.time()*1000),'thread_id':'fixture-thread',
        'payload':{{'type':'inference_failed','error':{provider_error!r},
                    'request_payload':'private provider payload'}}}}
(trace/'trace.jsonl').write_text(json.dumps(event)+'\\n')
time.sleep(30)
''')
    app = create_app(tmp_path / 'library', enable_workers=False)
    pipeline = app.state.services.pipeline
    monkeypatch.setattr(pipeline.cli, 'preflight', lambda profile: cli_process)
    observe = pipeline.cli._observe_inference_failures
    observed_again = threading.Event()

    def track_observations(request_id, operation, attempt_id, trace_dir, observed):
        repeat = bool(observed)
        events = observe(request_id, operation, attempt_id, trace_dir, observed)
        if repeat and events:
            observed_again.set()
        return events

    monkeypatch.setattr(pipeline.cli, '_observe_inference_failures', track_observations)
    with (
        TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'agent-cli'}) as client,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        response = client.post(
            '/api/projects', headers={'X-Operation-Id': 'capacity-fixture'}, json={'text': 'བོད་ ཡིག།'}
        )
        assert response.status_code == 200, response.text
        project = response.json()
        jid = project['job_id']
        future = pool.submit(pipeline.run_next)
        try:
            path = f'/api/jobs/{jid}/failures-page'
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                page = client.get(path).json()
                if page['items']:
                    break
                threading.Event().wait(0.05)
            else:
                pytest.fail('Provider failure did not become visible while the CLI was waiting.')
            (failure,) = page['items']
            assert failure['phase'] == 'inference' and failure['error']['code'] == code
            assert failure['request_id'] and failure['attempt_id']
            assert 'private provider payload' not in json.dumps(failure)
            assert not future.done()
            assert client.get(f'/api/jobs/{jid}/summary').json()['job']['state'] == 'running'
            other = client.post(
                '/api/projects',
                headers={'X-Operation-Id': 'other-capacity-fixture'},
                json={'text': 'བོད་ ཡིག།'},
            ).json()
            assert client.get(f"/api/jobs/{other['job_id']}/failures-page").json()['items'] == []
            assert observed_again.wait(8)
            assert client.get(path, params={'after': page['next_after']}).json()['items'] == []
        finally:
            client.post(f'/api/jobs/{jid}/control', json={'action': 'cancel'})
            future.result(timeout=10)


def test_cli_timeout_distinguishes_slot_wait_from_provider_execution(timed_cli):
    def prepare(trace, stderr):
        event = {
            'schema_version': 1,
            'thread_id': 'fixture-thread',
            'wall_time_unix_ms': 123,
            'payload': {'type': 'inference_started', 'request_payload': 'private trace payload'},
        }
        failed = {
            **event,
            'wall_time_unix_ms': 234,
            'payload': {
                'type': 'inference_failed',
                'error': 'stream disconnected before completion: idle timeout waiting for websocket',
                'upstream_request_id': 'req-provider',
                'partial_response_payload': 'private trace payload',
            },
        }
        (trace / 'trace.jsonl').write_text(json.dumps(event) + '\n' + json.dumps(failed) + '\n{"unfinished":')
        line = (
            b'timestamp DEBUG codex_core::stream_events_utils: Output item item_type="reasoning" '
            b'item_id="rs_one"\n'
        )
        stderr.write(line * 2)
        stderr.flush()

    class Slot:
        acquired = False

        def acquire(self, timeout):
            timed_cli.advance(0.15)
            self.acquired = True
            return True

        def release(self):
            self.acquired = False

    cli = timed_cli.cli
    cli.slots = Slot()
    result, diagnostics = timed_cli.run([], prepare=prepare)
    assert result.error['code'] == 'EXECUTION_TIMEOUT'
    assert not cli.slots.acquired
    assert diagnostics['capacity_wait_ms'] == 150
    assert diagnostics['process_ms'] >= 1000
    assert diagnostics['trace_available'] and diagnostics['thread_id'] == 'fixture-thread'
    assert diagnostics['inference_events'] == [
        {'kind': 'inference_started', 'at_unix_ms': 123},
        {
            'kind': 'inference_failed',
            'at_unix_ms': 234,
            'upstream_request_id': 'req-provider',
            'partial_response': True,
            'failure': 'websocket_idle_timeout',
        },
    ]
    assert diagnostics['completed_output_items'] == {'reasoning': 1}
    assert 'private trace payload' not in json.dumps(diagnostics)
    assert not (cli.r.directory / 'runtime' / result.execution.attempt_id).exists()
    assert result.execution.token_usage is None


@pytest.mark.parametrize('delay,expected', [(2.5, 'completed'), (7, 'failed')])
def test_cli_allows_one_bounded_transport_recovery(timed_cli, delay, expected):
    events = [
        (0, INFERENCE_STARTED),
        (0.1, {'type': 'inference_failed', 'error': 'idle timeout waiting for websocket'}),
        (0.2, INFERENCE_STARTED),
    ]
    result, diagnostics = timed_cli.run(events, finish=delay, timeout=2)
    assert result.execution.status == expected
    assert (result.error or {}).get('code') == ('EXECUTION_TIMEOUT' if expected == 'failed' else None)
    assert diagnostics['recovery_seconds'] == 2


def test_capacity_retries_do_not_extend_the_transport_recovery_deadline(tmp_path):
    from kanava.cli_diagnostics import trace_metadata, transport_recovery_started

    trace = tmp_path / 'trace-capacity'
    trace.mkdir()
    events = [
        {'type': 'inference_started'},
        {'type': 'inference_failed', 'error': 'Selected model is at capacity. Please try a different model.'},
        {'type': 'inference_started'},
    ]
    (trace / 'trace.jsonl').write_text(
        ''.join(
            json.dumps({'schema_version': 1, 'wall_time_unix_ms': index, 'payload': event}) + '\n'
            for index, event in enumerate(events)
        )
    )
    assert trace_metadata(tmp_path)['inference_events'][1]['failure'] == 'model_capacity'
    assert not transport_recovery_started(tmp_path)


@pytest.mark.parametrize(
    'generation,observer_delay,status',
    [
        (0.6, 0, 'completed'),
        (1.2, 0, 'failed'),
        (0.6, 3, 'completed'),
        (1.6, 3, 'failed'),
    ],
)
def test_capacity_wait_does_not_consume_the_generation_budget(
    timed_cli, monkeypatch, generation, observer_delay, status
):
    def sleep(seconds):
        # A descheduled observer can wake up after the guardian has already exited.
        delay = observer_delay if timed_cli.clock.monotonic() == 1 else seconds
        timed_cli.advance(delay)

    if observer_delay:
        monkeypatch.setattr(timed_cli.clock, 'sleep', sleep)
    events = [(0, INFERENCE_STARTED), (0, CAPACITY_FAILURE), (0.6, INFERENCE_STARTED)]
    result, diagnostics = timed_cli.run(events, finish=0.6 + generation)

    assert result.execution.status == status
    assert (result.error or {}).get('code') == ('EXECUTION_TIMEOUT' if status == 'failed' else None)
    assert diagnostics['model_capacity_wait_ms'] == 600
    assert diagnostics['recovery_seconds'] == 0
    assert diagnostics['process_ms'] > 1000


@pytest.mark.parametrize('observation_delay', [0.4, 1.1])
def test_generation_deadline_refreshes_capacity_events_before_timing_out(
    timed_cli, monkeypatch, observation_delay
):
    cli = timed_cli.cli
    observe = cli._observe_inference_failures
    observations = 0

    def delayed_first_observation(*args):
        nonlocal observations
        observations += 1
        events = observe(*args)
        if observations == 1:
            timed_cli.advance(
                observation_delay
            )  # The trace can change while the initial observation is blocked.
        return events

    monkeypatch.setattr(cli, '_observe_inference_failures', delayed_first_observation)
    events = [(0.1, INFERENCE_STARTED), (0.2, CAPACITY_FAILURE), (0.7, INFERENCE_STARTED)]
    result, _ = timed_cli.run(events, finish=1.3)
    assert observations >= 2 and result.execution.status == 'completed'


@pytest.mark.parametrize('generation,status', [(0.4, 'completed'), (4, 'failed')])
def test_late_capacity_admission_preserves_a_bounded_generation_window(
    timed_cli, monkeypatch, generation, status
):
    cli = timed_cli.cli
    observe = cli._observe_inference_failures
    delayed = False

    def slow_observation(*args):
        nonlocal delayed
        events = observe(*args)
        if not delayed and events and events[-1].get('failure') == 'model_capacity':
            # Admission can happen between reading the old failure and the boundary recheck.
            delayed = True
            timed_cli.advance(2.2)
        return events

    monkeypatch.setattr(cli, '_observe_inference_failures', slow_observation)
    events = [(0.05, INFERENCE_STARTED), (0.15, CAPACITY_FAILURE), (3.15, INFERENCE_STARTED)]
    result, diagnostics = timed_cli.run(events, finish=3.15 + generation, timeout=3)
    assert delayed and result.execution.status == status
    assert diagnostics['model_capacity_wait_ms'] == 3100
    if status == 'failed':
        assert result.error['code'] == 'EXECUTION_TIMEOUT'
        assert result.error['message'] == 'The CLI exceeded its configured time limit.'


def test_capacity_wait_itself_has_a_bounded_limit(timed_cli):
    events = [(0.1, INFERENCE_STARTED), (0.2, CAPACITY_FAILURE)]
    result, diagnostics = timed_cli.run(events)
    assert result.error['code'] == 'EXECUTION_TIMEOUT' and 'capacity waiting' in result.error['message']
    assert diagnostics['model_capacity_wait_ms'] == 1000
    assert diagnostics['process_ms'] == 1100
    assert diagnostics['recovery_seconds'] == 0


def test_capacity_accounting_keeps_earlier_waits_beyond_diagnostic_tail(tmp_path):
    from kanava.cli_diagnostics import model_capacity_wait_seconds, trace_metadata

    trace = tmp_path / 'trace-capacity'
    trace.mkdir()
    events = []
    for attempt in range(10):
        events.extend(
            [
                {
                    'schema_version': 1,
                    'wall_time_unix_ms': attempt * 3000,
                    'payload': {'type': 'inference_started'},
                },
                {
                    'schema_version': 1,
                    'wall_time_unix_ms': attempt * 3000 + 1000,
                    'payload': {'type': 'inference_failed', 'error': 'Selected model is at capacity.'},
                },
            ]
        )
    (trace / 'trace.jsonl').write_text(''.join(json.dumps(event) + '\n' for event in events))
    assert len(trace_metadata(tmp_path)['inference_events']) == 12
    full = trace_metadata(tmp_path, event_limit=None)['inference_events']
    assert len(full) == 20 and model_capacity_wait_seconds(full, 30) == 30


def test_capacity_admission_after_large_trace_prefix_is_observed(tmp_path):
    from kanava.cli_diagnostics import model_capacity_wait_seconds, trace_metadata

    folder = tmp_path / 'trace-capacity'
    folder.mkdir()
    events = [
        {'schema_version': 1, 'wall_time_unix_ms': 0, 'payload': {'type': 'inference_started'}},
        {
            'schema_version': 1,
            'wall_time_unix_ms': 1000,
            'payload': {'type': 'inference_failed', 'error': 'Selected model is at capacity.'},
        },
        {'schema_version': 1, 'payload': {'type': 'other', 'unused': 'x' * (300 * 1024)}},
        {'schema_version': 1, 'wall_time_unix_ms': 2000, 'payload': {'type': 'inference_started'}},
    ]
    (folder / 'trace.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in events))
    full = trace_metadata(tmp_path, event_limit=None)['inference_events']
    assert full[-1]['kind'] == 'inference_started'
    assert model_capacity_wait_seconds(full, 100) == 2
    assert trace_metadata(tmp_path)['inference_events'][-1] == full[-1]


@pytest.mark.parametrize('operation', ['tokenization', 'translation'])
def test_slow_trace_observation_honors_the_recovery_deadline(timed_cli, monkeypatch, operation):
    cli = timed_cli.cli
    observe = cli._observe_inference_failures

    def delayed_observation(*args):
        events = observe(*args)
        timed_cli.advance(3)  # The subprocess can finish while observation is blocked.
        return events

    monkeypatch.setattr(cli, '_observe_inference_failures', delayed_observation)
    events = [
        (0.1, INFERENCE_STARTED),
        (0.2, {'type': 'inference_failed', 'error': 'idle timeout waiting for websocket'}),
        (0.3, INFERENCE_STARTED),
    ]
    result, _ = timed_cli.run(events, finish=1.2, operation=operation)
    assert result.error and result.error['code'] == 'EXECUTION_TIMEOUT'


def test_oversized_context_fails_before_model_invocation():
    with pytest.raises(KanavaError) as exc:
        Cli.budget(b'a' * 260000, b'{}', {'effective_context_window': 258400}, ExecutionProfile())
    assert exc.value.code == 'CONTEXT_TOO_LARGE'


def test_whole_source_uses_the_advertised_larger_window_when_needed(work, cli_process):
    cli = Cli(work[0])
    preflight = {
        **cli_process,
        'context_window': 500000,
        'effective_context_window': 475000,
        'model_metadata': {
            **cli_process['model_metadata'],
            'max_context_window': 872000,
            'effective_context_window_percent': 95,
        },
    }
    profile = ExecutionProfile()
    assert Cli.budget(b'{}', b'{}', preflight, profile)['context_window'] == 500000
    source = 'བོད་' * 52000
    result = cli.execute(
        'req', 'translation', {'source': source}, TokenizationResponse, profile, preflight=preflight
    )
    assert result.execution.context_verified
    assert 'model_context_window=872000' in result.execution.command
    assert 'model_auto_compact_token_limit=784800' in result.execution.command
    with cli.r.connection() as db:
        assert cli.r.document(db, result.execution.prompt_ref) == {'source': source}

    with pytest.raises(KanavaError) as exc:
        Cli.budget(b'a' * 750000, b'{}', preflight, profile)
    assert exc.value.code == 'CONTEXT_TOO_LARGE'


def test_compaction_and_missing_usage_are_never_verified():
    events = [
        {'type': 'thread.started'},
        {'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 2}},
        {'type': 'item.completed', 'item': {'type': 'compaction'}},
    ]
    with pytest.raises(KanavaError):
        Cli.inspect_events(
            '\n'.join(json.dumps(e) for e in events).encode(),
            {'input_upper_bound': 100, 'effective_context_window': 200},
        )


def test_service_death_terminates_child_and_recovers_durable_attempt(tmp_path, cli_process):
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    from kanava.domain import Workspace
    from kanava.storage import Repository

    library = tmp_path / 'crash-library'
    marker = tmp_path / 'child.pid'
    executable = Path(cli_process['executable'])
    executable.write_text(
        '#!/usr/bin/env python3\nimport os,time\nfrom pathlib import Path\nPath('
        + repr(str(marker))
        + ').write_text(str(os.getpid()))\ntime.sleep(60)\n'
    )
    script = '''import json,sys
from kanava.cli import Cli
from kanava.contracts import ExecutionProfile,TokenizationResponse
from kanava.domain import Workspace
from kanava.storage import Repository
Cli(Workspace(Repository(sys.argv[1]))).execute('crash-request','tokenization',{'source':'བོད་'},TokenizationResponse,ExecutionProfile(),preflight=json.loads(sys.argv[2]))
'''
    parent = subprocess.Popen(
        [sys.executable, '-c', script, str(library), json.dumps(cli_process)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 10
        while not marker.is_file() and parent.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.is_file(), (
            parent.stderr.read().decode() if parent.poll() is not None else 'Child did not start'
        )
        child_pid = int(marker.read_text())
        assert os.kill(child_pid, 0) is None
        parent.kill()
        parent.wait(timeout=3)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            alive = subprocess.run(
                ['ps', '-p', str(child_pid), '-o', 'stat='], capture_output=True, text=True
            )
            if alive.returncode != 0 or alive.stdout.strip().startswith('Z'):
                break
            time.sleep(0.05)
        else:
            raise AssertionError('The model process survived the death of its owner')
        workspace = Workspace(Repository(library))
        cli = Cli(workspace)
        deadline = time.monotonic() + 5
        while not cli.recover_interrupted() and time.monotonic() < deadline:
            time.sleep(0.05)
        with workspace.repo.connection() as db:
            rows = db.execute("SELECT id FROM records WHERE kind='execution'").fetchall()
            assert len(rows) == 1
            attempt = workspace.repo.load(db, rows[0][0])
            assert attempt['status'] == 'interrupted' and not attempt['context_verified']
            assert workspace.repo.document(db, attempt['prompt_ref'])['source'] == 'བོད་'
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=3)


def test_usage_limits_are_distinct_recoverable_failures():
    code, _ = Cli.exit_failure(1, b'{"type":"error","message":"You have hit your usage limit"}', b'')
    assert code == 'RATE_LIMITED'


BUDGET = {'input_upper_bound': 45618, 'effective_context_window': 258400}


def reconnect_events():
    # Transport notices copied from a retained live CLI run; thread/message replaced by fixtures.
    return [
        json.loads(line) for line in Path('tests/fixtures/cli-reconnected.jsonl').read_text().splitlines()
    ]


def inspect(events, budget=None):
    return Cli.inspect_events('\n'.join(json.dumps(event) for event in events).encode(), budget or BUDGET)


def test_reconnected_same_turn_is_verified_with_retained_transport_evidence(work, cli_process):
    events = reconnect_events()
    result = inspect(events)
    assert len(result['transport_notices']) == 8
    assert result['usage']['input_tokens'] == 25054
    result = Cli(work[0]).execute(
        'reconnect',
        'tokenization',
        {'events': events[2:-2]},
        TokenizationResponse,
        ExecutionProfile(),
        preflight=cli_process,
    )
    assert result.execution.status == 'completed' and result.execution.context_verified
    assert result.value.tokens == ['བོད་', 'ཡིག', '།']
    assert '8 retained transport notices' in result.execution.context_evidence
    with work[0].repo.connection() as db:
        assert b'Falling back from WebSockets' in work[0].repo.content(db, result.execution.stdout_ref)


def test_request_timeout_recovery_is_verified_only_after_same_turn_completes(work, cli_process):
    notices = [
        {'type': 'error', 'message': f'Reconnecting... {attempt}/5 (request timed out)'}
        for attempt in range(2, 6)
    ]
    notices.append(
        {
            'type': 'item.completed',
            'item': {
                'type': 'error',
                'message': 'Falling back from WebSockets to HTTPS transport. request timed out',
            },
        }
    )
    base = reconnect_events()
    evidence = inspect(base[:2] + notices + base[-2:])
    assert len(evidence['transport_notices']) == 5
    result = Cli(work[0]).execute(
        'timeout-reconnect',
        'tokenization',
        {'events': notices},
        TokenizationResponse,
        ExecutionProfile(),
        preflight=cli_process,
    )
    assert result.execution.status == 'completed' and result.execution.context_verified
    assert result.value.tokens == ['བོད་', 'ཡིག', '།']
    assert '5 retained transport notices' in result.execution.context_evidence
    with pytest.raises(KanavaError):
        inspect(
            base[:2]
            + notices
            + [{'type': 'turn.failed', 'error': {'message': 'request timed out'}}]
            + base[-2:]
        )
    with pytest.raises(KanavaError):
        inspect(base[:2] + notices + base[-2:-1])


@pytest.mark.parametrize(
    'event,code',
    [
        ({'type': 'turn.failed', 'error': {'message': 'You have hit your usage limit'}}, 'RATE_LIMITED'),
        (
            {'type': 'turn.failed', 'error': {'message': 'stream disconnected before completion'}},
            'NETWORK_UNAVAILABLE',
        ),
        ({'type': 'error', 'message': 'Unknown internal error'}, 'EXECUTION_FAILED'),
        ({'type': 'error', 'message': 'Reconnecting... invented notice'}, 'EXECUTION_FAILED'),
        (
            {'type': 'error', 'message': 'Reconnecting... 2/5 (request timed out: unknown error)'},
            'EXECUTION_FAILED',
        ),
        (
            {
                'type': 'item.completed',
                'item': {
                    'type': 'error',
                    'message': (
                        'Falling back from WebSockets to HTTPS transport. request timed out: unknown error'
                    ),
                },
            },
            'CONTEXT_UNVERIFIED',
        ),
        (
            {'type': 'item.completed', 'item': {'type': 'error', 'message': 'Unknown fallback'}},
            'CONTEXT_UNVERIFIED',
        ),
        ({'type': 'item.completed', 'item': {'type': 'command_execution'}}, 'CONTEXT_UNVERIFIED'),
        ({'type': 'item.completed', 'item': {'type': 'compaction'}}, 'CONTEXT_UNVERIFIED'),
        (
            {'type': 'item.completed', 'item': {'type': 'collab_tool_call', 'tool': 'spawn_agent'}},
            'CONTEXT_UNVERIFIED',
        ),
    ],
)
def test_transport_recovery_does_not_allow_other_errors_or_tools(work, cli_process, event, code):
    result = Cli(work[0]).execute(
        'invalid-reconnect',
        'tokenization',
        {'events': [*reconnect_events()[2:-2], event]},
        TokenizationResponse,
        ExecutionProfile(),
        preflight=cli_process,
    )
    assert result.execution.exit_code == 0  # A successful process exit is insufficient.
    assert result.execution.status == 'failed' and not result.execution.context_verified
    assert result.value is None and result.error['code'] == code
    with work[0].repo.connection() as db:
        assert work[0].repo.content(db, result.execution.stdout_ref)
        assert work[0].repo.content(db, result.execution.response_ref)


@pytest.mark.parametrize(
    'mutation',
    [
        lambda e: e[:2] + [e[0]] + e[2:],
        lambda e: e[:2] + [e[1]] + e[2:],
        lambda e: e[:1] + e[2:],
        lambda e: e + [e[-2]],
        lambda e: e + [e[-1]],
        lambda e: e[:-1],
        lambda e: e[:-1] + [{'type': 'turn.completed', 'usage': None}],
        lambda e: e[:-1] + [{'type': 'turn.completed', 'usage': {'input_tokens': True, 'output_tokens': 2}}],
        lambda e: (
            e[:-1] + [{'type': 'turn.completed', 'usage': {'input_tokens': 999999, 'output_tokens': 2}}]
        ),
        lambda e: e[:2] + [None] + e[2:],
        lambda e: e[:2] + [{'type': 'item.completed', 'item': None}] + e[2:],
        lambda e: e[:2] + [{'type': 'item.completed', 'item': {'type': []}}] + e[2:],
        lambda e: (
            e[:2] + [{'type': 'item.completed', 'item': {'type': 'agent_message', 'text': None}}] + e[2:]
        ),
    ],
)
def test_reconnect_still_requires_a_complete_single_turn_and_valid_protocol(mutation):
    with pytest.raises(KanavaError):
        inspect(mutation(reconnect_events()))


def test_reconnect_context_usage_bound_and_failure_priority():
    with pytest.raises(KanavaError) as exc:
        inspect(reconnect_events(), {'input_upper_bound': 45618, 'effective_context_window': 26000})
    assert exc.value.code == 'CONTEXT_UNVERIFIED'
    code, _ = Cli.exit_failure(
        1, b'{"type":"error","message":"stream disconnected: context_length_exceeded"}', b''
    )
    assert code == 'CONTEXT_TOO_LARGE'
    assert Cli.exit_failure(1, b'null\n[]', b'')[0] == 'EXECUTION_FAILED'


@pytest.mark.parametrize(
    'inputs,same_thread,accepted',
    [
        ((30_000, 30_000), True, True),
        ((46_000, 14_000), True, False),
        ((30_000, 29_000), True, False),
        ((30_000, 30_000), False, False),
    ],
)
def test_cumulative_cli_usage_requires_complete_in_budget_requests(tmp_path, inputs, same_thread, accepted):
    events = reconnect_events()
    events[-1]['usage'] = {'input_tokens': 60_000, 'output_tokens': 20}
    raw = '\n'.join(json.dumps(event) for event in events).encode()
    trace = tmp_path / 'trace-probe'
    payloads = trace / 'payloads'
    payloads.mkdir(parents=True)
    thread_id = events[0]['thread_id'] if same_thread else 'other-thread'
    entries = []
    for index, input_tokens in enumerate(inputs):
        path = payloads / f'{index}.json'
        path.write_text(json.dumps({'token_usage': {'input_tokens': input_tokens, 'output_tokens': 10}}))
        entries.append(
            {
                'schema_version': 2,
                'thread_id': thread_id,
                'payload': {
                    'type': 'inference_completed',
                    'inference_call_id': f'call-{index}',
                    'response_payload': {'path': f'payloads/{index}.json'},
                },
            }
        )
    entries.append({'schema_version': 2, 'payload': {'type': 'recording_completed'}})
    trace_log = trace / 'trace.jsonl'
    trace_log.write_text('\n'.join(json.dumps(entry) for entry in entries))

    if accepted:
        result = Cli.inspect_events(raw, BUDGET, tmp_path)
        assert result['inference_usage'] == [{'input_tokens': 30_000, 'output_tokens': 10}] * 2
        trace_log.write_text('\n'.join(json.dumps(entry) for entry in entries[:-1]))
    with pytest.raises(KanavaError, match='usage exceeds'):
        Cli.inspect_events(raw, BUDGET, tmp_path)


def test_interrupted_legacy_execution_recovers_original_model_provenance(work):
    w, *_ = work
    legacy = {**ExecutionProfile().model_dump(), 'model': 'gpt-6-astra'}
    with w.repo.transaction() as db:
        profile_ref = w.repo.artifact(db, legacy)
        empty = w.repo.artifact(db, {})
        w.audit(
            db,
            'legacy-request',
            'execution.started',
            {
                'attempt_id': 'legacy-attempt',
                'profile_ref': profile_ref,
                'prompt_ref': empty,
                'response_schema_ref': empty,
                'operation': 'tokenization',
            },
        )
    assert Cli(w).recover_interrupted()
    with w.repo.connection() as db:
        recovered = w.repo.load(db, 'legacy-attempt')
        assert recovered['status'] == 'interrupted'
        assert recovered['requested_model'] == legacy['model']
        assert recovered['execution_profile_ref'] == profile_ref
        assert w.repo.document(db, profile_ref) == legacy


def test_legacy_profile_upgrade_preserves_other_execution_guards(work):
    w, *_ = work
    legacy = {
        **ExecutionProfile(timeout_seconds=60, retry_limit=0, enabled=False).model_dump(),
        'model': 'gpt-6-astra',
    }
    current = ExecutionProfile.from_retained(legacy)
    with w.repo.transaction() as db:
        legacy_ref = w.repo.artifact(db, legacy)
        current_ref = w.repo.artifact(db, current)
        changed_ref = w.repo.artifact(db, current.model_copy(update={'enabled': True}))
        assert w.execution_profile_matches(db, legacy_ref, current_ref)
        assert not w.execution_profile_matches(db, legacy_ref, changed_ref)
        assert not w.execution_profile_matches(db, current_ref, legacy_ref)
    assert legacy['model'] == 'gpt-6-astra'
    assert (current.timeout_seconds, current.retry_limit, current.enabled) == (60, 0, False)
