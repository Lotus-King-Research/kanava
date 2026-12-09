"""Explicit synthetic acceptance corpus; never imported into a user's library."""

from kanava.contracts import ProjectCreate, SegmentProposal


def seed_scale(services):
    phrase = 'ཆོས་ཀྱི་དབྱིངས། '
    passages = []
    for number in range(1, 20001):
        text = f'{number:05d} ' + phrase * 5
        text += ' ' * max(0, 100 - len(text))
        passages.append(text)
    project = services.projects.create(
        ProjectCreate(
            title='Long reading acceptance fixture',
            author='Synthetic performance corpus',
            text='\n\n'.join(passages),
        ),
        'long-reader-fixture',
    )
    version = project['source_edition']['active_text_version_id']
    with services.workspace.repo.connection() as db:
        exists = db.execute('SELECT 1 FROM manifests WHERE text_version_id=?', (version,)).fetchone()
    if not exists:
        with services.workspace.repo.transaction() as db:
            provenance = services.workspace.repo.artifact(
                db, {'schema_version': 1, 'actor': 'synthetic scale fixture; no model output'}
            )
        services.projects.segment(
            version,
            [
                SegmentProposal(
                    text=text,
                    type='verse' if i % 5 == 0 else 'prose',
                    formatting='h2' if i % 1000 == 0 else 'body',
                    list_item_id=None,
                    boundary_uncertain=False,
                    boundary_reason=None,
                )
                for i, text in enumerate(passages)
            ],
            provenance,
        )
    for number in range(99):
        services.projects.create(
            ProjectCreate(title=f'Scale library {number:03d}', text='བོད།'), f'scale-project-{number}'
        )
    with services.workspace.repo.connection() as db:
        count = db.execute("SELECT count(*) FROM entities WHERE kind='project'").fetchone()[0]
    return {
        **project,
        'scale': {
            'segments': len(passages),
            'source_scalars': len('\n\n'.join(passages)),
            'library_projects': count,
        },
    }
