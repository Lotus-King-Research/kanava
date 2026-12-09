"""Isolated 100,001-entry policy acceptance server. Never opens a user library."""

from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from kanava.api import create_app
from kanava.contracts import GlossaryEntry, PolicyInput
from scripts.serve_test import seed

if __name__ == '__main__':
    with TemporaryDirectory(prefix='kanava-policy-scale-') as directory:
        app = create_app(
            Path(directory) / 'library', enable_workers=False, allowed_origins=['http://127.0.0.1:8755']
        )
        services = app.state.services
        project = seed(services, 'Large policy acceptance fixture', 'policy-scale-fixture')
        project_id = project['project']['project_id']
        entries = [
            GlossaryEntry(
                entry_id=f'scale-{i:06d}',
                headword=f'ཚིག་{i:06d}',
                preferred=f'Rendering {i:06d}',
                language='en',
                aliases=[f'scale-{i:06d}'],
                definition=f'Explicitly synthetic glossary entry {i:06d}.',
            )
            for i in range(100001)
        ]
        services.policies.save(
            'scale-policy',
            PolicyInput(
                name='100,001-entry glossary fixture', scope='project', scope_id=project_id, entries=entries
            ),
            'scale-policy-create',
        )

        @app.post('/__test/fixture')
        def fixture():
            return {'project': project, 'policy_id': 'scale-policy', 'entries': 100001}

        uvicorn.run(app, host='127.0.0.1', port=8755, log_level='warning')
