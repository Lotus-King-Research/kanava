"""Offline conformance to the exact vendored engine's upstream test corpus.

This does not claim equivalence with every document named 'KVP', nor correctness
of arbitrary model word segmentation. Those are separate authorities.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def test_pinned_upstream_kvp_corpus(tmp_path):
    root = Path(__file__).resolve().parents[1]
    corpus = root / 'fixtures/kvp-upstream'
    manifest = json.loads((corpus / 'manifest.json').read_text())
    assert manifest['commit'] == '0c7872d1f467f4306f4a9ee3416f2d0e85ad8e06'
    for record in manifest['files']:
        data = (corpus / Path(record['path']).name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == record['sha256']
    assert hashlib.sha256((corpus / 'LICENSE').read_bytes()).hexdigest() == manifest['license_sha256']
    result = subprocess.run(
        [
            sys.executable,
            '-m',
            'pytest',
            str(corpus),
            '-p',
            'no:cacheprovider',
            '--basetemp',
            str(tmp_path / 'upstream'),
            '-q',
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=45,
        env={
            **os.environ,
            'PYTHONPATH': str(root / 'kanava/vendor'),
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
