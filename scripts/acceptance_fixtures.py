"""Explicitly synthetic context-overflow fixtures; never invoke a model executable."""

from kanava.cli import Cli
from kanava.contracts import ProjectCreate, SegmentProposal
from kanava.pipeline import Pipeline
from kanava.storage import identity


class BoundedFixtureCli(Cli):
    def preflight(self, profile):
        return {
            'executable': '/kanava-fixture-no-executable',
            'cli_version': 'synthetic-budget-only',
            'context_window': 8192,
            'effective_context_window': 8192,
            'model_metadata': {'fixture': 'Synthetic bounded context, no live model'},
        }

    @staticmethod
    def budget(prompt, schema, preflight, profile):
        result = Cli.budget(prompt, schema, preflight, profile)
        raise AssertionError(f'This overflow fixture must reject before execution: {result}')


def context_overflow(services):
    block = 'ཨཱཿ ཧཱུྃ༔ སྒྲུབ་པ། ' * 100
    source = '\ufeff\r\n' + '\r\n\r\n'.join([block] * 30) + '\r\n'
    project = services.projects.create(
        ProjectCreate(
            title=identity('Context overflow fixture '),
            author='Synthetic context budget acceptance',
            text=source,
        ),
        identity('context-fixture_'),
    )
    version = project['source_edition']['active_text_version_id']
    r = services.workspace.repo
    with r.transaction() as db:
        provenance = r.artifact(
            db, {'schema_version': 1, 'actor': 'Synthetic segmentation fixture; no linguistic approval'}
        )
    services.projects.segment(
        version,
        [
            SegmentProposal(
                text=block,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ]
        * 30,
        provenance,
    )
    # Other browser fixtures share this temporary database but have no workers.
    # Hold their queued jobs only for this synchronous, explicitly selected check.
    with r.transaction() as db:
        held = [
            row[0]
            for row in db.execute("SELECT id FROM jobs WHERE state='queued' AND id!=?", (project['job_id'],))
        ]
        db.executemany("UPDATE jobs SET state='paused' WHERE id=?", [(job,) for job in held])
    pipeline = Pipeline(services, BoundedFixtureCli(services.workspace))
    try:
        assert pipeline.run_next()
        detail = pipeline.detail(project['job_id'])
        assert detail['job']['state'] == 'blocked'
        assert detail['run']['error']['code'] == 'CONTEXT_TOO_LARGE'
    finally:
        with r.transaction() as db:
            db.executemany(
                "UPDATE jobs SET state='queued' WHERE id=? AND state='paused'", [(job,) for job in held]
            )
    with r.connection() as db:
        steps = detail['steps']
        executions = [
            r.load(db, row[0], kind='execution')
            for row in db.execute("SELECT id FROM records WHERE kind='execution'")
        ]
        attempts = [
            item for item in executions if item['request_id'] in {step['request_id'] for step in steps}
        ]
        assert len(attempts) == 1 and attempts[0]['command'] == []
        retained = services.workspace.version(db, version)
        assert retained.source_text == source
    return {
        **project,
        'source_sha256': retained.source_sha256,
        'source_scalars': len(source),
        'attempt_id': attempts[0]['attempt_id'],
        'subprocesses_started': 0,
    }


def typography_fixture(services):
    passages = ['ཨཱཿ ཧཱུྃ༔ སྒྲུབ་པའི་སྐབས།', 'བོད་ཡིག་གི་བརྡ་སྤྲོད།\nདགེ་བཤེས་རྣམས།', 'ཨོཾ་ཨཱཿཧཱུྃ། སྐྱབས་སུ་མཆིའོ།']
    p = services.projects.create(
        ProjectCreate(
            title=identity('Typography boundary fixture '),
            author='Synthetic mixed-stack typography corpus',
            text='\r\n\r\n'.join(passages),
        ),
        identity('type-fixture_'),
    )
    with services.workspace.repo.transaction() as db:
        ref = services.workspace.repo.artifact(
            db, {'schema_version': 1, 'actor': 'Synthetic display fixture; not a reviewed translation'}
        )
    services.projects.segment(
        p['source_edition']['active_text_version_id'],
        [
            SegmentProposal(
                text=text,
                type='verse' if i == 1 else 'prose',
                formatting='h2' if i == 0 else 'body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for i, text in enumerate(passages)
        ],
        ref,
    )
    return {**p, 'passages': passages}
