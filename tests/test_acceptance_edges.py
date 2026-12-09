from kanava.api import Services
from kanava.contracts import DraftSave
from scripts.acceptance_fixtures import context_overflow


def test_oversized_context_stays_exact_blocked_and_editable_across_restart(tmp_path):
    services = Services(tmp_path)
    project = context_overflow(services)
    eid = project['editions'][0]['translation_edition_id']
    version = project['source_edition']['active_text_version_id']
    draft = services.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='overflow-edit',
            client_id='fixture',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Draft remains editable during a context failure.',
            source_token_snapshot_id=None,
            alignment=None,
        ),
    )
    assert draft['text'] == 'Draft remains editable during a context failure.'
    reopened = Services(tmp_path)
    detail = reopened.pipeline.detail(project['job_id'])
    assert detail['job']['state'] == 'blocked'
    assert detail['run']['error']['code'] == 'CONTEXT_TOO_LARGE'
    with reopened.workspace.repo.connection() as db:
        r = reopened.workspace.repo
        source = reopened.workspace.version(db, version)
        assert source.source_sha256 == project['source_sha256']
        assert len(source.source_text) == project['source_scalars']
        assert source.source_text.startswith('\ufeff\r\n') and source.source_text.endswith('\r\n')
        execution = r.load(db, project['attempt_id'], kind='execution')
        assert execution['status'] == 'failed' and execution['command'] == []
        assert (
            r.document(db, execution['prompt_ref'])['context']['source']['source_text'] == source.source_text
        )
        assert reopened.workspace.draft(db, eid, 1)['text'] == draft['text']
        assert db.execute('SELECT count(*) FROM heads').fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM ready WHERE ready=1').fetchone()[0] == 0
    reopened.pipeline.control(project['job_id'], 'resume')
    assert reopened.pipeline.detail(project['job_id'])['job']['state'] == 'queued'
