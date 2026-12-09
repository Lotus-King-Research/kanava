"""Execute the public-release workflow gate against controlled HTTP outcomes."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/deploy.yml'
REVISION = 'a' * 40
ORIGIN = 'https://kanava.example.test'


@pytest.mark.parametrize(
    ('served', 'status', 'exit_code', 'main', 'successful'),
    [
        (REVISION, '200', '0', REVISION, True),
        ('b' * 40, '200', '0', REVISION, False),
        ('', '200', '0', REVISION, False),
        (REVISION, '302', '0', REVISION, False),
        ('', '503', '22', REVISION, False),
        ('', '000', '7', REVISION, False),
        ('', '200', '0', 'b' * 40, True),
    ],
)
def test_public_release_gate(tmp_path, served, status, exit_code, main, successful):
    script = textwrap.dedent(WORKFLOW.read_text().rsplit('        run: |\n', 1)[1])
    commands = tmp_path / 'bin'
    commands.mkdir()
    mock = f'''#!{sys.executable}
import os, sys
from pathlib import Path
command = Path(sys.argv[0]).name
if command == 'gh':
    print(os.environ['RELEASE_TEST_MAIN'])
elif command == 'curl':
    assert sys.argv[-1] == os.environ['KANAVA_DEPLOY_ORIGIN'] + '/login'
    Path(os.environ['RELEASE_TEST_CALLED']).touch()
    headers = Path(sys.argv[sys.argv.index('--dump-header') + 1])
    headers.write_bytes(('HTTP/2 ' + os.environ['RELEASE_TEST_STATUS'] + '\\r\\n'
        + 'X-Kanava-Revision: ' + os.environ['RELEASE_TEST_SERVED'] + '\\r\\n\\r\\n').encode())
    print(os.environ['RELEASE_TEST_STATUS'], end='')
    sys.exit(int(os.environ['RELEASE_TEST_EXIT']))
'''
    for name in ['gh', 'curl', 'sleep']:
        executable = commands / name
        executable.write_text('#!/bin/sh\nexit 0\n' if name == 'sleep' else mock)
        executable.chmod(0o755)
    # Negative cases launch 36 curl fixtures; allow interpreter startup on a busy workstation.
    result = subprocess.run(
        ['bash', '-c', script],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
        env={
            **os.environ,
            'PATH': str(commands) + os.pathsep + os.environ['PATH'],
            'GITHUB_SHA': REVISION,
            'GITHUB_REPOSITORY': 'example/kanava-fork',
            'KANAVA_DEPLOY_ORIGIN': ORIGIN,
            'RELEASE_TEST_MAIN': main,
            'RELEASE_TEST_SERVED': served,
            'RELEASE_TEST_STATUS': status,
            'RELEASE_TEST_EXIT': exit_code,
            'RELEASE_TEST_CALLED': str(tmp_path / 'called'),
        },
    )
    assert (result.returncode == 0) == successful, result.stderr
    if main != REVISION:
        assert 'Superseded' in result.stdout and not (tmp_path / 'called').exists()
    elif successful:
        assert f'HTTPS serves {REVISION}.' in result.stdout
    else:
        assert 'did not serve the expected release' in result.stderr
