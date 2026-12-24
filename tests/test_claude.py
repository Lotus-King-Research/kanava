import json
import os

import pytest

from kanava import claude
from kanava.cli import Cli
from kanava.contracts import ExecutionProfile, TokenizationResponse
from kanava.errors import KanavaError


def test_blocked_profiles_cannot_launch_even_with_cached_preflight(work):
    cli = Cli(work[0])
    for transport, model in [('cli', 'gpt-6.2-astra'), ('cli', 'gpt-6-luna'), ('claude', 'claude-fable-5')]:
        profile = ExecutionProfile(transport=transport, model=model)
        with pytest.raises(KanavaError, match='disabled'):
            cli.preflight(profile)
        with pytest.raises(KanavaError, match='disabled'):
            cli.execute(
                'blocked', 'tokenization', {}, TokenizationResponse, profile, preflight={'cached': True}
            )


def test_claude_subscription_catalog_and_verified_execution(
    work, tmp_path, monkeypatch, failed_attempt_cleanup
):
    cli = Cli(work[0])
    repo = cli.r
    failed = failed_attempt_cleanup(repo)
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path))
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    binary = tmp_path / 'claude'
    binary.write_text("""#!/usr/bin/env python3
import json,sys,os
args=sys.argv
if 'auth' in args:
    print(json.dumps(dict(loggedIn=True,authMethod='claude.ai')))
    sys.exit()
assert args[args.index('--effort')+1]=='max'
assert args[args.index('--tools')+1]==''
assert '--strict-mcp-config' in args and '--safe-mode' in args
assert 'ANTHROPIC_API_KEY' not in os.environ
assert json.load(sys.stdin)['task']['source']=='test'
model=args[args.index('--model')+1]
print(json.dumps(dict(type='system',subtype='init',model=model)))
print(json.dumps(dict(type='assistant',message=dict(model=model,content=[]))))
print(json.dumps(dict(type='result',subtype='success',result=json.dumps(dict(tokens=['ok'])),
                      modelUsage={os.getenv('TEST_MODEL',model):{}},usage=dict(input_tokens=3,output_tokens=1))))
""")
    binary.chmod(0o755)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'unused-test-value')
    cache = tmp_path / 'cache/model-catalog'
    cache.mkdir(parents=True)
    entries = [
        {'id': m, 'runtime': {'max_input_tokens': 200000, 'effort_levels': ['high', 'max']}}
        for m in ('claude-opus-5-5', 'claude-fable-5')
    ]
    (cache / 'catalog.json').write_text(json.dumps({'catalog': {'config': {'models': entries}}}))
    assert [c.key for c in claude.choices(repo)] == [
        'claude/claude-opus-5-5/high',
        'claude/claude-opus-5-5/max',
    ]
    profile = ExecutionProfile(transport='claude', executable='claude', model='claude-opus-5-5')
    result = cli.execute('ok', 'tokenization', {'source': 'test'}, TokenizationResponse, profile)
    assert result.error is None and result.value.tokens == ['ok']
    assert result.execution.context_verified and result.execution.effective_model == profile.model
    assert result.execution.token_usage.input_tokens == 3
    monkeypatch.setenv('TEST_MODEL', 'claude-fable-5')
    rejected = cli.execute('wrong', 'tokenization', {'source': 'test'}, TokenizationResponse, profile)
    assert rejected.error['code'] == 'CONTEXT_UNVERIFIED' and rejected.value is None
    assert failed == [result.execution.attempt_id, rejected.execution.attempt_id]
    monkeypatch.setattr(claude, 'connected', lambda _: False)
    with pytest.raises(KanavaError, match='Connect Claude in Settings'):
        cli.preflight(profile)
