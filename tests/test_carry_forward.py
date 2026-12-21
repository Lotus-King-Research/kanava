"""Translation memory across a source checkpoint (#47): carry only what lineage proves unchanged."""

import json

import pytest
from conftest import retain_execution
from fastapi.testclient import TestClient

from kanava import agent_cli
from kanava.api import Services, create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import (
    AlignmentGroup,
    Diagnostic,
    Draft,
    DraftCommit,
    DraftSave,
    EditionCreate,
    ExecutionProfile,
    ExecutionRecord,
    GlossaryEntry,
    Mark,
    MemoryCarryForward,
    MemoryReuse,
    ModelRequest,
    PairRevision,
    PolicyInput,
    ProjectCreate,
    ReadyInput,
    ReviewResponse,
    SegmentProposal,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    SourcePassageEdit,
    TranslationResponse,
)
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.storage import identity, now

PASSAGES = [
    ('བོད་ ཡིག།', ['བོད་', 'ཡིག', '།']),
    ('ཆོས་ ཉིད།', ['ཆོས་', 'ཉིད', '།']),
    ('སེམས་ ཉིད།', ['སེམས་', 'ཉིད', '།']),
    ('རང་ བཞིན།', ['རང་', 'བཞིན', '།']),
    ('ཡེ་ ཤེས།', ['ཡེ་', 'ཤེས', '།']),
]


def english(purpose, segment_id):
    return f"{'Close' if purpose == 'close' else 'Readable'} English {segment_id}."


def translate(s, editions, segment_id):
    request = s.translations.prepare(
        [e['translation_edition_id'] for e in editions], segment_id, identity('request_')
    )
    texts = {e['translation_edition_id']: english(e['purpose'], segment_id) for e in editions}
    response = TranslationResponse.model_validate(
        {
            'request_id': request.request_id,
            'text_version_id': request.text_version_id,
            'target_segment_id': segment_id,
            'source_token_snapshot_id': request.source_token_snapshot_id,
            'outputs': [
                {
                    'translation_edition_id': t.translation_edition_id,
                    'target_language': t.target_language,
                    'target_text': texts[t.translation_edition_id],
                    'translation_issues': [],
                    'alignment': [
                        {
                            'source_token_ids': [1, 3],
                            'target_spans': [{'start': 0, 'end': len(texts[t.translation_edition_id])}],
                            'kind': 'lexical',
                            'reason': None,
                            'transliteration_tag': None,
                            'transliteration_profile_ref': None,
                        },
                        {
                            'source_token_ids': [4],
                            'target_spans': [],
                            'kind': 'punctuation',
                            'transliteration_tag': None,
                            'transliteration_profile_ref': None,
                            'reason': 'Tibetan terminal shad represented by target punctuation.',
                        },
                    ],
                }
                for t in request.edition_targets
            ],
        }
    )
    return s.translations.commit(
        request.request_id, retain_execution(s.workspace, request, response), response
    )


def ai_review(s, edition_id, segment_id):
    """A verified AI review of the exact accepted revision, retained like a native review execution."""
    r = s.workspace.repo
    value = ReviewResponse(outcome='pass', findings=[])
    with r.transaction() as db:
        pair = PairRevision.model_validate(s.workspace.head(db, edition_id, segment_id))
        edition = s.workspace.edition(db, edition_id)
        request = ModelRequest(
            request_id=identity('review_request_'),
            operation='review',
            project_id=pair.project_id,
            text_version_id=pair.text_version_id,
            segment_id=segment_id,
            context_ref=r.artifact(
                db,
                {
                    'pair': pair.model_dump(),
                    'policy': s.policies.effective(db, edition),
                    'editorial_notes': [],
                    'target_base': {'draft_sequence': 0},
                },
            ),
            instructions_ref=r.artifact(db, {'fixture': 'Deterministic review fixture; no model call.'}),
            execution_profile_ref=r.artifact(db, ExecutionProfile()),
            response_schema_ref=r.artifact(db, ReviewResponse.model_json_schema()),
            created_at=now(),
        )
        r.record(db, request.request_id, 'model_request', request)
        ref = r.artifact(db, value)
        execution = ExecutionRecord(
            attempt_id=identity('attempt_'),
            request_id=request.request_id,
            operation='review',
            transport='fixture',
            execution_profile_ref=request.execution_profile_ref,
            prompt_ref=request.context_ref,
            response_schema_ref=request.response_schema_ref,
            stdout_ref=ref,
            stderr_ref=r.artifact(db, b''),
            response_ref=ref,
            command=[],
            requested_model='fixture',
            requested_reasoning='fixture',
            effective_model=None,
            effective_reasoning=None,
            context_verified=True,
            context_evidence='Deterministic test fixture.',
            exit_code=0,
            status='completed',
            started_at=now(),
            completed_at=now(),
        )
        execution_ref = r.record(db, execution.attempt_id, 'execution', execution)
    return s.editor.review(pair.pair_revision_id, value, 'ai', execution_ref)


@pytest.fixture
def book(tmp_path):
    s = Services(tmp_path)
    project = s.projects.create(
        ProjectCreate(
            title='Carry forward', text='\n\n'.join(t for t, _ in PASSAGES), include_word_translation=True
        ),
        'import',
    )
    version = project['source_edition']['active_text_version_id']
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {'actor': 'test fixture'})
        db.execute("UPDATE jobs SET state='cancelled'")
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text=t,
                type='verse',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for t, _ in PASSAGES
        ],
        ref,
    )
    for segment_id, (_, chunks) in enumerate(PASSAGES, 1):
        s.projects.tokenize(version, segment_id, chunks, ref)
        translate(s, project['editions'], segment_id)
    editions = {e['purpose']: e['translation_edition_id'] for e in project['editions']}
    return s, project, editions


def correct(s, project, segment_id, text, operation_id='finish-correction'):
    source = project['source_edition']
    draft = s.source_editing.open(
        source['source_edition_id'],
        SourceDraftOpen(
            operation_id=identity('open_'), base_text_version_id=source['active_text_version_id']
        ),
    )
    draft = s.source_editing.save(
        draft['source_draft_id'],
        SourceDraftSave(
            operation_id=identity('save_'),
            expected_revision=draft['entity_version'],
            client_id='test',
            reason='Correct a transcription error',
            passages=[SourcePassageEdit(segment_id=segment_id, text=text)],
        ),
    )
    action = SourceDraftAction(operation_id=operation_id, expected_revision=draft['entity_version'])
    return s.source_editing.finish(draft['source_draft_id'], action), draft, action


def child_of(result, parent_id):
    return next(
        e['translation_edition_id'] for e in result['editions'] if e['parent_edition_id'] == parent_id
    )


def counts(s):
    with s.workspace.repo.connection() as db:
        return {
            table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in ('revisions', 'drafts', 'token_index')
        }


def test_localized_correction_carries_unchanged_english_and_queues_only_changed_context(book, person_actor):
    s, project, editions = book
    close, readable = editions['close'], editions['readable']
    s.editor.ready(close, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready-close-1')
    with s.workspace.repo.connection() as db:
        head = s.workspace.head(db, close, 5)
    s.editor.save(
        close,
        5,
        DraftSave(
            operation_id='marks',
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=1,
            text=head['target_text'],
            source_token_snapshot_id=head['source_token_snapshot_id'],
            alignment=[AlignmentGroup.model_validate(g) for g in head['alignment']],
            marks=[Mark(start=0, end=5, kind='italic')],
        ),
    )
    s.editor.commit(
        close,
        5,
        DraftCommit(
            operation_id='marks-commit', expected_sequence=1, expected_parent_revision=1, reason='Emphasis'
        ),
    )

    result, _, action = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    summary = {item['parent_edition_id']: item for item in result['carry_forward']}
    assert {k: summary[close][k] for k in ('carried', 'translate', 'kept', 'revisions')} == {
        'carried': 2,
        'translate': 3,
        'kept': 0,
        'revisions': 2,
    }
    child_close, child_readable = child_of(result, close), child_of(result, readable)
    reasons = {
        e['segment_id']: (e['outcome'], e['reason']) for e in s.carry_forward.report(child_close)['entries']
    }
    assert reasons == {
        1: ('carried', 'unchanged'),
        2: ('translate', 'context_changed'),
        3: ('translate', 'source_edited'),
        4: ('translate', 'context_changed'),
        5: ('carried', 'unchanged'),
    }
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT state FROM jobs WHERE id=?', (result['job_id'],)).fetchone()[0] == 'queued'
        for child, parent in ((child_close, close), (child_readable, readable)):
            for segment_id in (1, 5):
                old, new = s.workspace.head(db, parent, segment_id), s.workspace.head(db, child, segment_id)
                assert (
                    new['origin'] == 'memory_reuse'
                    and new['revision'] == 1
                    and new['translation_edition_id'] == child
                )
                assert (new['target_text'], new['alignment'], new['translation_issues']) == (
                    old['target_text'],
                    old['alignment'],
                    old['translation_issues'],
                )
                assert (
                    new['source_token_snapshot_id'] != old['source_token_snapshot_id']
                )  # Rebound to the new passage.
                assert not s.pipeline.needs_translation(db, child, segment_id)
            assert all(
                s.workspace.head(db, child, sid) is None and s.pipeline.needs_translation(db, child, sid)
                for sid in (2, 3, 4)
            )
        # The readable child carries readable English only: identical Tibetan never crosses edition purposes.
        assert s.workspace.head(db, child_readable, 1)['target_text'] == 'Readable English 1.'
        # Human Ready never travels; the earlier approval is retained as history in the provenance only.
        assert (
            db.execute(
                'SELECT count(*) FROM ready WHERE edition_id IN (?,?)', (child_close, child_readable)
            ).fetchone()[0]
            == 0
        )
    state = s.editor.state(child_close, 1)
    assert state['ready'] is False and state['memory']['outcome'] == 'carried'
    carried = state['memory']['carried']['revision']
    assert (
        carried['current']
        and carried['origin']['revision'] == 1
        and carried['origin']['human_ready_revision'] == 1
    )
    assert (
        carried['origin']['translation_edition_id'] == close
        and carried['binding']['translation_edition_id'] == child_close
    )
    assert (
        'adjoining_passages' in carried['checks']
        and 'governing_policy' in carried['checks']
        and carried['policy_current']
    )
    assert 'mapping_revalidated' in carried['checks']
    marked = s.editor.state(child_close, 5)
    assert marked['marks'] == [{'start': 0, 'end': 5, 'kind': 'italic', 'href': None}]
    assert marked['memory']['carried']['revision']['origin']['revision'] == 2
    # Changed and context passages offer the earlier English explicitly, never silently.
    edited, neighbour = s.editor.state(child_close, 3)['memory'], s.editor.state(child_close, 2)['memory']
    assert (
        edited['reason'] == 'source_edited' and edited['suggestions'][0]['target_text'] == 'Close English 3.'
    )
    assert not edited['suggestions'][0]['same_source'] and neighbour['suggestions'][0]['same_source']
    assert neighbour['suggestions'][0]['compatible_policy'] is True

    # A retried finish and a resumed carry return the same work without duplicating revisions.
    before = counts(s)
    assert s.source_editing.finish(_draft_id(s, project), action) == result
    resumed = s.carry_forward.run(child_close, MemoryCarryForward(operation_id='resume-carry'))
    assert (resumed['carried'], resumed['revisions']) == (2, 2) and counts(s) == before


def _draft_id(s, project):
    return s.source_editing.list(project['project']['project_id'])[0]['source_draft_id']


def test_identical_tibetan_under_changed_policy_or_purpose_is_offered_not_carried(book):
    s, project, editions = book
    readable = editions['readable']
    # The parent's instructions changed after passage 5 was translated: the checkpoint keeps it exactly as
    # outdated as it already was, never making it current under the new binding.
    s.policies.save(
        'readable-glossary',
        PolicyInput(
            name='Readable terms',
            scope='edition',
            scope_id=readable,
            entries=[{'entry_id': 'wisdom', 'headword': 'ཤེས', 'preferred': 'gnosis', 'language': 'en'}],
        ),
        'readable-glossary',
    )
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, readable)
    summary = next(item for item in result['carry_forward'] if item['translation_edition_id'] == child)
    assert (summary['carried'], summary['policy_outdated']) == (2, 1)
    stale, current = s.editor.state(child, 5), s.editor.state(child, 1)
    assert stale['head']['origin'] == 'memory_reuse' and stale['policy']['outdated'] is True
    assert stale['memory']['carried']['revision']['policy_current'] is False
    assert (
        current['policy']['outdated'] is False
        and current['memory']['carried']['revision']['policy_current'] is True
    )

    # A destination whose instructions differ from both the English's and the parent's never receives it
    # silently.
    with s.workspace.repo.connection() as db:
        version = s.workspace.edition(db, child).text_version_id
    source_id = result['source_edition']['source_edition_id']
    other = s.projects.add_edition(
        project['project']['project_id'],
        EditionCreate(
            name='Readable translation',
            language='en',
            purpose='readable',
            source_edition_id=source_id,
            text_version_id=version,
            parent_edition_id=readable,
        ),
        'other-policy',
    )['edition']
    s.policies.save(
        'other-glossary',
        PolicyInput(
            name='Other terms',
            scope='edition',
            scope_id=other['translation_edition_id'],
            entries=[{'entry_id': 'script', 'headword': 'ཡིག', 'preferred': 'letters', 'language': 'en'}],
        ),
        'other-glossary',
    )
    assert (
        s.carry_forward.run(
            other['translation_edition_id'], MemoryCarryForward(operation_id='other-policy-carry')
        )['carried']
        == 1
    )
    memory = s.editor.state(other['translation_edition_id'], 1)['memory']
    assert (memory['outcome'], memory['reason']) == ('translate', 'policy_changed')
    assert memory['suggestions'][0]['compatible_policy'] is False and memory['suggestions'][0]['same_source']
    with s.workspace.repo.connection() as db:
        assert s.workspace.head(db, other['translation_edition_id'], 1) is None

    # Another edition purpose on the same corrected source never inherits this English.
    purpose = s.projects.add_edition(
        project['project']['project_id'],
        EditionCreate(
            name='Readable translation',
            language='en',
            purpose='close',
            source_edition_id=source_id,
            text_version_id=version,
            parent_edition_id=readable,
        ),
        'other-purpose',
    )['edition']
    assert (
        s.carry_forward.run(
            purpose['translation_edition_id'], MemoryCarryForward(operation_id='other-purpose-carry')
        )['carried']
        == 0
    )
    report = s.carry_forward.report(purpose['translation_edition_id'], outcome='translate')
    assert {e['segment_id']: e['reason'] for e in report['entries'] if e['segment_id'] in (1, 5)} == {
        1: 'purpose_changed',
        5: 'purpose_changed',
    }


def test_destination_work_is_protected_and_resume_never_duplicates(book):
    s, project, editions = book
    close = editions['close']
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    with s.workspace.repo.connection() as db:
        version = s.workspace.edition(db, child_of(result, close)).text_version_id
    later = s.projects.add_edition(
        project['project']['project_id'],
        EditionCreate(
            name='Word translation',
            language='en',
            purpose='close',
            source_edition_id=result['source_edition']['source_edition_id'],
            text_version_id=version,
            parent_edition_id=close,
        ),
        'later-edition',
    )['edition']
    eid = later['translation_edition_id']
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='destination-edit',
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=0,
            text='My own wording.',
        ),
    )
    with s.workspace.repo.connection() as db:  # The editor's own draft record, before any carry-forward run.
        protected = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=1', (eid,)
        ).fetchone()[0]
    first = s.carry_forward.run(eid, MemoryCarryForward(operation_id='carry-later'))
    assert (first['carried'], first['kept']) == (1, 1)
    with s.workspace.repo.connection() as db:
        assert (
            s.workspace.draft(db, eid, 1)['text'] == 'My own wording.'
            and s.workspace.head(db, eid, 1) is None
        )
        assert s.workspace.head(db, eid, 5)['origin'] == 'memory_reuse'
    memory = s.editor.state(eid, 1)['memory']
    assert (memory['outcome'], memory['reason']) == ('kept', 'destination_edited')
    assert memory['suggestions'][0]['target_text'] == 'Close English 1.'
    before = counts(s)
    assert s.carry_forward.run(eid, MemoryCarryForward(operation_id='carry-later')) == first
    again = s.carry_forward.run(eid, MemoryCarryForward(operation_id='carry-later-again'))
    assert (again['carried'], again['revisions']) == (1, 1) and counts(s) == before
    with (
        s.workspace.repo.connection() as db
    ):  # The editor's draft record from before the first run, never replaced.
        assert (
            db.execute('SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=1', (eid,)).fetchone()[
                0
            ]
            == protected
        )
    # A corrected passage worked on in the new edition since is kept, not carried: carry-forward never writes
    # over it. Native translation still serves it like any passage holding only a draft, offering its wording
    # as a proposal.
    s.editor.save(
        eid,
        3,
        DraftSave(
            operation_id='destination-edit-3',
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Corrected line, my wording.',
        ),
    )
    resumed = s.carry_forward.run(eid, MemoryCarryForward(operation_id='carry-after-edit'))
    assert (resumed['translate'], resumed['kept']) == (again['translate'] - 1, again['kept'] + 1)
    entry = next(e for e in s.carry_forward.report(eid)['entries'] if e['segment_id'] == 3)
    assert (entry['outcome'], entry['reason']) == ('kept', 'destination_edited')
    with s.workspace.repo.connection() as db:
        assert (
            s.workspace.draft(db, eid, 3)['text'] == 'Corrected line, my wording.'
            and s.workspace.head(db, eid, 3) is None
        )
        assert s.pipeline.needs_translation(db, eid, 3) and s.pipeline.needs_translation(db, eid, 1)
    with pytest.raises(KanavaError) as error:
        s.carry_forward.run(editions['readable'], MemoryCarryForward(operation_id='no-parent'))
    assert error.value.code == 'CARRY_UNAVAILABLE'


def test_carried_review_is_current_only_under_an_equivalent_binding(book):
    s, project, editions = book
    readable = editions['readable']
    for segment_id in (1, 5):
        ai_review(s, readable, segment_id)
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, readable)
    with s.workspace.repo.transaction() as db:
        edition = s.workspace.edition(db, child)
        policy = s.policies.effective(db, edition)
        pair = PairRevision.model_validate(s.workspace.head(db, child, 1))
        review, latest = s.pipeline.existing_review(db, pair, policy, [])
        assert review is not None and latest is None and review['pair_revision_id'] != pair.pair_revision_id
        retained = s.pipeline.retain_review(db, pair, s.workspace.repo.artifact(db, policy), [])
        assert (
            retained['pair_revision_id'] == pair.pair_revision_id
            and retained['reused_from_review_id'] == review['review_event_id']
        )
        assert (
            s.pipeline.existing_review(db, pair, policy, [])[1]['review_event_id']
            == retained['review_event_id']
        )
    from kanava import translation_workflow

    status = next(
        e
        for e in translation_workflow.status(s, project['project']['project_id'])['editions']
        if e['translation_edition_id'] == child
    )
    assert (
        status['reviewed'] == 2
    )  # Passages 1 and 5 keep a current review; corrected passages await native work.
    # Reworded guidelines for the new binding leave the carried review current; only a review someone asks
    # for is matched on the exact instructions.
    reworded = PolicyInput(
        name='New style',
        scope='edition',
        scope_id=child,
        guidelines={'style': 'Prefer plain modern English.'},
    )
    s.policies.save('child-guideline', reworded, 'child-guideline')
    with s.workspace.repo.connection() as db:
        policy = s.policies.effective(db, s.workspace.edition(db, child))
        pair = PairRevision.model_validate(s.workspace.head(db, child, 5))
        source = s.workspace.segment(db, pair.text_version_id, 5).source_text
        assert s.pipeline.existing_review(db, pair, policy, [])[0] is not None
        assert s.pipeline.existing_review(db, pair, policy, [], exact=True)[0] is None
    # A change to the passage's own glossary terms makes the carried review stale instead of being inherited.
    s.policies.save(
        'child-guideline',
        reworded.model_copy(
            update={
                'expected_revision': 1,
                'entries': [GlossaryEntry(entry_id='term', headword=source[:3], preferred='term')],
            }
        ),
        'child-term',
    )
    with s.workspace.repo.connection() as db:
        policy = s.policies.effective(db, s.workspace.edition(db, child))
        assert s.pipeline.existing_review(db, pair, policy, [])[0] is None


def imported_drafts(s, project):
    (
        """An edition whose five passages hold imported working drafts without a mapping, as a completed """
        "work's import leaves them."
    )
    version = project['source_edition']['active_text_version_id']
    imported = s.projects.add_edition(
        project['project']['project_id'],
        EditionCreate(
            name='Imported English',
            language='en',
            purpose='custom',
            source_edition_id=project['source_edition']['source_edition_id'],
            text_version_id=version,
        ),
        'imported',
    )['edition']
    eid = imported['translation_edition_id']
    with s.workspace.repo.transaction() as db:
        policy_ref = s.policies.pin(db, s.workspace.edition(db, eid))
        for segment_id in range(1, 6):
            text = f'Reviewed English {segment_id}.'
            s.editor.write_draft_in(
                db,
                Draft(
                    project_id=imported['project_id'],
                    translation_edition_id=eid,
                    text_version_id=version,
                    segment_id=segment_id,
                    client_id='completed-package-import',
                    sequence=1,
                    base_revision=0,
                    text=text,
                    text_sha256=digest(text),
                    source_token_snapshot_id=None,
                    alignment=None,
                    alignment_valid=False,
                    diagnostics=[
                        Diagnostic(
                            code='ALIGNMENT_INCOMPLETE',
                            path='alignment',
                            message='Imported working baseline.',
                        )
                    ],
                    marks=[Mark(start=0, end=8, kind='bold')],
                    origin='agent',
                    provenance_ref=policy_ref,
                    policy_snapshot_ref=policy_ref,
                    updated_at=now(),
                ),
            )
    return eid


def test_imported_working_drafts_carry_as_drafts_and_skip_native_translation(book):
    s, project, _ = book
    eid = imported_drafts(s, project)
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, eid)
    summary = next(item for item in result['carry_forward'] if item['translation_edition_id'] == child)
    assert (summary['carried'], summary['drafts'], summary['revisions'], summary['translate']) == (2, 2, 0, 3)
    with s.workspace.repo.connection() as db:
        draft = s.workspace.draft(db, child, 5)
        assert (draft['text'], draft['origin'], draft['marks'], draft['alignment']) == (
            'Reviewed English 5.',
            'memory_reuse',
            [{'start': 0, 'end': 8, 'kind': 'bold', 'href': None}],
            None,
        )
        assert s.workspace.head(db, child, 5) is None and not s.pipeline.needs_translation(db, child, 5)
        assert s.pipeline.needs_translation(db, child, 3) and s.workspace.draft(db, child, 3) is None
    memory = s.editor.state(child, 5)['memory']
    assert memory['carried']['draft']['current'] and memory['carried']['draft']['origin']['kind'] == 'draft'
    # The imported draft had no mapping, so none was checked again: its provenance does not claim one.
    assert (
        'mapping_revalidated' not in memory['carried']['draft']['checks']
        and 'exact_tibetan' in memory['carried']['draft']['checks']
    )
    assert s.editor.state(child, 3)['memory']['suggestions'][0]['target_text'] == 'Reviewed English 3.'


@pytest.mark.parametrize(
    'processing', [{'mode': 'segment', 'batch_size': 1}, {'mode': 'batch', 'batch_size': 5}]
)
def test_translation_workers_keep_carried_drafts_and_fill_a_cleared_one(book, processing):
    (
        """Single and batch workers both follow the predicate: a carried draft stays; once cleared, its """
        "passage is translated again."
    )
    from test_pipeline import FixtureCli

    s, project, _ = book
    eid, pid = imported_drafts(s, project), project['project']['project_id']
    with s.workspace.repo.connection() as db:
        _, version = s.workspace.repo.entity(db, pid, kind='project')
    s.management.update_project(
        pid,
        ProjectManage(
            operation_id='processing', expected_version=version, title='Carry forward', processing=processing
        ),
    )
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, eid)
    s.editor.save(
        child,
        1,
        DraftSave(
            operation_id='clear-carried',
            client_id='test',
            expected_sequence=1,
            expected_parent_revision=0,
            text='',
        ),
    )
    s.pipeline.cli = FixtureCli(s)
    while s.pipeline.run_next():
        pass
    with s.workspace.repo.connection() as db:
        assert (
            s.workspace.head(db, child, 5) is None
            and s.workspace.draft(db, child, 5)['text'] == 'Reviewed English 5.'
        )
        assert (
            db.execute(
                'SELECT count(*) FROM proposal_state WHERE edition_id=? AND segment_id=5', (child,)
            ).fetchone()[0]
            == 0
        )
        assert all(s.workspace.head(db, child, sid) is not None for sid in (2, 3, 4))
        # The cleared passage is translated like any passage holding a draft: the wording arrives as a
        # proposal to take.
        assert (
            db.execute(
                "SELECT count(*) FROM proposal_state WHERE edition_id=? AND segment_id=1 AND state='pending'",
                (child,),
            ).fetchone()[0]
            == 1
        )


def test_suggestions_offer_only_what_was_not_carried_and_a_retry_returns_its_answer(book):
    s, project, editions = book
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, editions['close'])
    memory = s.editor.state(child, 1)['memory']
    origin = memory['carried']['revision']['origin']['record_id']
    assert origin not in [suggestion['record_id'] for suggestion in memory['suggestions']]
    with pytest.raises(KanavaError) as error:
        s.carry_forward.use(
            child,
            1,
            MemoryReuse(
                operation_id='use-carried',
                client_id='test',
                record_id=origin,
                expected_sequence=0,
                expected_parent_revision=1,
            ),
        )
    assert error.value.code == 'MEMORY_SUGGESTION_MISSING'
    offered = s.editor.state(child, 3)['memory']['suggestions'][0]['record_id']
    request = MemoryReuse(
        operation_id='use-offered',
        client_id='test',
        record_id=offered,
        expected_sequence=0,
        expected_parent_revision=0,
    )
    applied = s.carry_forward.use(child, 3, request)
    # A later report no longer offers that wording; the retried operation still returns the draft it saved.
    r = s.workspace.repo
    with r.transaction() as db:
        value, version = r.setting(db, child, 'carry_forward', None)
        report = r.document(db, value['report_ref'])
        for entry in report['entries']:
            if entry['segment_id'] == 3:
                entry['candidates'] = []
        r.save_setting(db, child, 'carry_forward', {**value, 'report_ref': r.artifact(db, report)}, version)
    assert s.carry_forward.use(child, 3, request) == applied
    with pytest.raises(KanavaError) as error:
        s.carry_forward.use(
            child,
            3,
            MemoryReuse(
                operation_id='use-again',
                client_id='test',
                record_id=offered,
                expected_sequence=1,
                expected_parent_revision=0,
            ),
        )
    assert error.value.code == 'MEMORY_SUGGESTION_MISSING'


def test_carried_currentness_follows_the_editions_instructions_now(book):
    s, project, editions = book
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    child = child_of(result, editions['readable'])
    assert s.editor.state(child, 1)['memory']['carried']['revision']['policy_current'] is True
    s.policies.save(
        'child-terms',
        PolicyInput(
            name='Child terms',
            scope='edition',
            scope_id=child,
            entries=[{'entry_id': 'script', 'headword': 'ཡིག', 'preferred': 'letters', 'language': 'en'}],
        ),
        'child-terms',
    )
    carried = s.editor.state(child, 1)['memory']['carried']['revision']
    assert (carried['policy_current'], carried['policy_current_when_carried']) == (False, True)


def test_api_and_cli_show_the_same_retained_text_mapping_and_provenance(tmp_path, monkeypatch, capsys):
    app = create_app(tmp_path / 'library', enable_workers=False)
    s = app.state.services
    project = s.projects.create(
        ProjectCreate(
            title='CLI carry', text='\n\n'.join(t for t, _ in PASSAGES), include_word_translation=True
        ),
        'cli-import',
    )
    version = project['source_edition']['active_text_version_id']
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {'actor': 'test fixture'})
        db.execute("UPDATE jobs SET state='cancelled'")
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text=t,
                type='verse',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for t, _ in PASSAGES
        ],
        ref,
    )
    for segment_id, (_, chunks) in enumerate(PASSAGES, 1):
        s.projects.tokenize(version, segment_id, chunks, ref)
        translate(s, project['editions'], segment_id)
    result, _, _ = correct(s, project, 3, 'སེམས་ ཉིད་ཀྱི།')
    readable = next(e['translation_edition_id'] for e in project['editions'] if e['purpose'] == 'readable')
    child = child_of(result, readable)
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kwargs: TestClient(app, base_url=kwargs['base_url'])
    )
    client = TestClient(app, base_url='http://127.0.0.1')

    assert agent_cli.main(['--no-profile', 'passage', child, '1']) == 0
    cli_state = json.loads(capsys.readouterr().out)
    api_state = client.get(f'/api/editions/{child}/segments/1').json()
    assert cli_state['head'] == api_state['head'] and cli_state['memory'] == api_state['memory']
    assert cli_state['head']['target_text'] == 'Readable English 1.' and cli_state['head']['alignment']
    assert cli_state['memory']['carried']['revision']['origin']['translation_edition_id'] == readable

    assert agent_cli.main(['--no-profile', 'carry-forward', child, '--outcome', 'translate']) == 0
    report = json.loads(capsys.readouterr().out)
    assert [e['segment_id'] for e in report['entries']] == [2, 3, 4] and report['counts']['carried'] == 2

    suggestion = cli_state_for(capsys, child, 3)['memory']['suggestions'][0]
    assert (
        agent_cli.main(
            [
                '--no-profile',
                'use-memory-suggestion',
                child,
                '3',
                suggestion['record_id'],
                '--operation-id',
                'use-1',
                '--expected-sequence',
                '0',
                '--expected-parent-revision',
                '0',
            ]
        )
        == 0
    )
    draft = json.loads(capsys.readouterr().out)
    assert (draft['text'], draft['origin']) == ('Readable English 3.', 'memory_reuse')
    refused = client.post(
        f'/api/editions/{child}/segments/2/memory-suggestions',
        headers={'X-Kanava-Client': 'test'},
        json=MemoryReuse(
            operation_id='wrong-passage',
            record_id=suggestion['record_id'],
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=0,
        ).model_dump(),
    )
    assert refused.status_code == 404 and refused.json()['code'] == 'MEMORY_SUGGESTION_MISSING'


def cli_state_for(capsys, edition_id, segment_id):
    assert agent_cli.main(['--no-profile', 'passage', edition_id, str(segment_id)]) == 0
    return json.loads(capsys.readouterr().out)
