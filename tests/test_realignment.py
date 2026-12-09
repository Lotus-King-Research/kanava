import pytest
from test_research_memory import library as library

from kanava.cli import Result
from kanava.contracts import (
    AlignmentDecision,
    AlignmentRepairInput,
    AlignmentResponse,
    DraftCommit,
    DraftSave,
    ExecutionRecord,
    MemoryReuse,
    Proposal,
    ProposalDecision,
)
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.pipeline import Pipeline
from kanava.storage import identity, now


def save(s, eid, text='Changed text.', **kwargs):
    state = s.editor.state(eid, 1)
    return s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id=identity(),
            text=text,
            expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
            expected_parent_revision=state['head']['revision'],
            **kwargs,
        ),
    )


def request(s, eid):
    state = s.editor.state(eid, 1)
    return s.realignment.prepare(
        eid,
        1,
        AlignmentRepairInput(
            operation_id=identity(),
            expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
            expected_parent_revision=state['head']['revision'],
            expected_source_snapshot_id=state['source_tokens']['token_snapshot_id'],
        ),
    )


def candidate(s, rid, **overrides):
    model_request = s.realignment.model_request(rid)
    with s.workspace.repo.connection() as db:
        context = s.workspace.repo.document(db, model_request.context_ref)
    binding = context['binding']
    response = AlignmentResponse(
        request_id=rid,
        translation_edition_id=binding['translation_edition_id'],
        text_version_id=binding['text_version_id'],
        segment_id=binding['segment_id'],
        source_token_snapshot_id=binding['base']['source_snapshot_id'],
        target_text_sha256=binding['base']['text_sha256'],
        alignment=[
            {
                'source_token_ids': [
                    t['token_id'] for t in context['source_tokens']['tokens'] if t['kind'] != 'whitespace'
                ],
                'target_token_ids': [
                    t['token_id'] for t in context['target_tokens'] if t['kind'] != 'whitespace'
                ],
                'kind': 'lexical',
                'reason': None,
                'transliteration_tag': None,
                'transliteration_profile_ref': None,
            }
        ],
        reason='Structural test fixture mapping; not a semantic judgment.',
        uncertainty=['Fixture uncertainty'],
    )
    return model_request, response.model_copy(update=overrides)


def execution(s, model_request, response):
    with s.workspace.repo.transaction() as db:
        r = s.workspace.repo
        response_ref = r.artifact(db, response)
        value = ExecutionRecord(
            attempt_id=identity('attempt_'),
            request_id=model_request.request_id,
            operation='alignment',
            transport='fixture',
            execution_profile_ref=model_request.execution_profile_ref,
            prompt_ref=model_request.context_ref,
            response_schema_ref=model_request.response_schema_ref,
            stdout_ref=response_ref,
            stderr_ref=r.artifact(db, b''),
            response_ref=response_ref,
            command=[],
            requested_model='fixture',
            requested_reasoning='fixture',
            effective_model=None,
            effective_reasoning=None,
            context_verified=True,
            context_evidence='Structural test fixture, not live AI.',
            exit_code=0,
            status='completed',
            started_at=now(),
            completed_at=now(),
        )
        r.record(db, value.attempt_id, 'execution', value)
        return value


class MappingCli:
    def __init__(self, s):
        self.s, self.calls, self.during = s, [], None

    def preflight(self, profile):
        return {'fixture': True}

    def recover_interrupted(self):
        return True

    def execute(self, rid, operation, prompt, model, profile, **kwargs):
        assert operation == 'alignment'
        self.calls.append(prompt)
        req, response = candidate(self.s, rid)
        if self.during:
            self.during()
        return Result(execution(self.s, req, response), response, None)


def complete(s, item):
    req, response = candidate(s, item['request_id'])
    result = s.realignment.commit(req.request_id, response, execution(s, req, response))
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='completed' WHERE id=?", (item['job_id'],))
    return result


def decide(s, rid, decision='accept', operation=None):
    return s.realignment.decide(
        rid, AlignmentDecision(operation_id=operation or identity(), client_id='test', decision=decision)
    )


def test_automatic_queue_coalesces_saved_edits_and_captures_full_exact_context(library):
    s, _, eid, _ = library
    first = save(s, eid)
    old = s.realignment.list(eid, 1)[0]
    second = save(s, eid, 'Second exact edit.')
    items = s.realignment.list(eid, 1)
    assert [i['state'] for i in items] == ['queued', 'superseded']
    assert items[0]['automatic'] and items[0]['base']['sequence'] == second['sequence']
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT state FROM jobs WHERE id=?', (old['job_id'],)).fetchone()[0] == 'cancelled'
        assert not db.execute(
            "SELECT 1 FROM records WHERE kind='model_request' AND id=?", (items[0]['request_id'],)
        ).fetchone()
    req, _ = candidate(s, items[0]['request_id'])
    save(s, eid, 'Third exact edit.')
    with s.workspace.repo.connection() as db:
        context = s.workspace.repo.document(db, req.context_ref)
        assert context['whole_source']['source_text'] == 'བོད་ ཡིག།\n\nཆོས།'
        assert context['target_text'] == second['text']
        assert context['binding']['base']['sequence'] == 2
        assert context['source_tokens']['token_snapshot_id'] == first['source_token_snapshot_id']
        assert context['phonetic_profile_ref'] == s.workspace.phonetic_ref


def test_pipeline_proposes_without_mutation_acceptance_preserves_text_marks_and_lineage(library):
    s, _, eid, pair = library
    draft = save(s, eid, marks=[{'start': 0, 'end': 7, 'kind': 'italic'}])
    item = request(s, eid)
    cli = MappingCli(s)
    assert Pipeline(s, cli).run_next()
    assert len(cli.calls) == 1
    state = s.editor.state(eid, 1)
    assert state['draft'] == draft and state['head'] == pair and not state['ready']
    assert s.realignment.list(eid, 1)[0]['state'] == 'pending'
    result = decide(s, item['request_id'], operation='accept')
    assert decide(s, item['request_id'], operation='accept') == result
    assert result['draft']['text'] == draft['text'] and result['draft']['marks'] == draft['marks']
    assert result['draft']['alignment_valid'] and s.editor.state(eid, 1)['head'] == pair
    # A subsequent human mapping save keeps the model result in the immutable ancestry.
    manual = save(s, eid, alignment=result['draft']['alignment'], marks=result['draft']['marks'])
    committed = s.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='checkpoint',
            expected_sequence=manual['sequence'],
            expected_parent_revision=1,
            reason='Human review of mapping',
        ),
    )['revision']
    assert committed['origin'] == 'human' and committed['request_id'] is None
    with s.workspace.repo.connection() as db:
        r = s.workspace.repo
        change = r.document(db, committed['change_record_ref'])
        human = r.document(db, change['lineage_ref'])
        accepted_draft = r.document(db, human['previous_draft_ref'])
        acceptance = r.document(db, r.document(db, accepted_draft['provenance_ref'])['input_provenance_ref'])
        retained_result = r.document(db, acceptance['result_ref'])
        assert r.document(db, retained_result['execution_ref'])['request_id'] == item['request_id']
    assert not s.editor.state(eid, 1)['ready']


def test_late_response_is_retained_conflicted_and_decline_never_changes_words(library):
    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    cli = MappingCli(s)
    cli.during = lambda: save(s, eid, 'Intervening words.')
    assert Pipeline(s, cli).run_next()
    proposal = next(i for i in s.realignment.list(eid, 1) if i['request_id'] == item['request_id'])
    assert proposal['state'] == 'conflicted' and proposal['result']['response']['alignment']
    before = s.editor.state(eid, 1)
    with pytest.raises(KanavaError, match='changed'):
        decide(s, item['request_id'])
    assert s.editor.state(eid, 1) == before
    assert decide(s, item['request_id'], 'decline')['draft'] is None
    assert s.editor.state(eid, 1) == before


@pytest.mark.parametrize('mutation', ['identity', 'mapping', 'execution'])
def test_invalid_response_has_no_proposal_or_partial_mutation(library, mutation):
    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    req, response = candidate(s, item['request_id'])
    if mutation == 'identity':
        response.target_text_sha256 = '0' * 64
    if mutation == 'mapping':
        response.alignment[0].source_token_ids.append(999)
    retained = execution(s, req, response)
    if mutation == 'execution':
        response.reason = 'Changed after retained execution'
    before = s.editor.state(eid, 1)
    with pytest.raises(KanavaError):
        s.realignment.commit(req.request_id, response, retained)
    assert s.realignment.list(eid, 1)[0]['result'] is None
    assert s.editor.state(eid, 1) == before


def test_mapping_change_after_proposal_invalidates_acceptance_even_with_same_words(library):
    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    complete(s, item)
    save(s, eid, alignment=[])
    assert s.realignment.list(eid, 1)[0]['state'] == 'conflicted'
    with pytest.raises(KanavaError, match='changed'):
        decide(s, item['request_id'])


def test_acceptance_rollback_preserves_undecided_proposal(library, monkeypatch):
    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    complete(s, item)
    before = s.editor.state(eid, 1)
    monkeypatch.setattr(
        s.editor, 'write_draft_in', lambda *args: (_ for _ in ()).throw(RuntimeError('fixture write failure'))
    )
    with pytest.raises(RuntimeError):
        decide(s, item['request_id'])
    assert s.editor.state(eid, 1) == before
    assert s.realignment.list(eid, 1)[0]['state'] == 'pending'


@pytest.mark.parametrize('origin', ['memory', 'suggestion'])
def test_human_mapping_keeps_original_translation_origin(library, origin):
    s, _, eid, pair = library
    if origin == 'memory':
        record = s.memory.search('Tibetan')['entries'][0]
        draft = s.memory.reuse(
            eid,
            1,
            MemoryReuse(
                operation_id='reuse',
                record_id=record['record_id'],
                client_id='test',
                expected_sequence=0,
                expected_parent_revision=1,
            ),
        )
    else:
        proposal = Proposal(
            proposal_id='proposal_origin',
            request_id=pair['request_id'],
            attempt_id=pair['attempt_id'],
            project_id=pair['project_id'],
            translation_edition_id=eid,
            text_version_id=pair['text_version_id'],
            segment_id=1,
            base_revision=1,
            base_draft_sequence=0,
            base_text_sha256=digest(pair['target_text']),
            start=0,
            end=7,
            old_text='Tibetan',
            new_text='Written',
            reason='Attributed fixture suggestion',
            policy_snapshot_ref=pair['policy_snapshot_ref'],
            source_token_snapshot_id=pair['source_token_snapshot_id'],
            created_at=now(),
        )
        s.editor.add_proposal(proposal)
        draft = s.editor.decide(
            ProposalDecision(
                operation_id='suggestion',
                client_id='test',
                proposal_ids=[proposal.proposal_id],
                decision='accept',
            )
        )['draft']
    mapped = save(s, eid, draft['text'], alignment=s.editor._head_alignment(pair))
    pair = s.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='commit',
            expected_sequence=mapped['sequence'],
            expected_parent_revision=1,
            reason='Mapping review',
        ),
    )['revision']
    with s.workspace.repo.connection() as db:
        r = s.workspace.repo
        cause = r.document(db, r.document(db, pair['change_record_ref'])['lineage_ref'])
        retained_draft = r.document(db, cause['previous_draft_ref'])
        retained_origin = r.document(db, retained_draft['provenance_ref'])
        assert retained_origin['kind'] == ('memory_reuse' if origin == 'memory' else 'suggestion_acceptance')
        if origin == 'memory':
            assert retained_origin['memory_record_ref'] == record['record_ref']
        else:
            assert retained_origin['proposal_ids'] == [proposal.proposal_id]
    assert pair['request_id'] is None and pair['origin'] == 'human'


def test_superseded_queue_never_calls_model(library):
    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    save(s, eid, 'Newer text.')
    # Even a user retry of an old queued request cannot align it as current.
    s.pipeline.control(item['job_id'], 'retry')
    cli = MappingCli(s)
    assert Pipeline(s, cli).run_next()
    assert cli.calls == []
    assert (
        next(i for i in s.realignment.list(eid, 1) if i['request_id'] == item['request_id'])['state']
        == 'superseded'
    )


def test_cancelled_run_never_publishes_mapping(library):
    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    cli = MappingCli(s)
    cli.during = lambda: s.pipeline.control(item['job_id'], 'cancel')
    assert Pipeline(s, cli).run_next()
    assert s.realignment.list(eid, 1)[0]['result'] is None
    assert s.realignment.list(eid, 1)[0]['state'] == 'cancelled'
    cli.during = None
    s.pipeline.control(item['job_id'], 'resume')
    assert Pipeline(s, cli).run_next()
    # A completed response interrupted before proposal persistence is reused exactly.
    assert len(cli.calls) == 1 and s.realignment.list(eid, 1)[0]['state'] == 'pending'


def test_policy_update_and_word_correction_require_fresh_proposals(library):
    from kanava.contracts import Guidelines, PolicyInput, SourceTokenCorrection

    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    complete(s, item)
    s.policies.save(
        'guidelines',
        PolicyInput(
            name='Updated style', scope='global', guidelines=Guidelines(style='New editorial guidance.')
        ),
        'policy-change',
    )
    with pytest.raises(KanavaError, match='glossary changed'):
        decide(s, item['request_id'])
    fresh = request(s, eid)
    complete(s, fresh)
    state = s.editor.state(eid, 1)
    s.editor.correct_source_tokens(
        eid,
        1,
        SourceTokenCorrection(
            operation_id='words',
            client_id='test',
            expected_sequence=state['draft']['sequence'],
            expected_parent_revision=1,
            expected_source_snapshot_id=state['source_tokens']['token_snapshot_id'],
            expected_preference_version=state['source_token_preference_version'],
            boundaries=[4, 5],
            reason='Fixture word correction',
        ),
    )
    with pytest.raises(KanavaError, match='word grouping'):
        decide(s, fresh['request_id'])
    assert s.realignment.list(eid, 1)[0]['automatic']


def test_formatting_during_automatic_alignment_keeps_repair_queued(library):
    s, _, eid, _ = library
    save(s, eid)
    save(s, eid, marks=[{'start': 0, 'end': 7, 'kind': 'italic'}])
    assert [p['state'] for p in s.realignment.list(eid, 1)] == ['queued', 'superseded']


def test_portable_restore_keeps_mapping_proposal_and_causal_graph(library, tmp_path):
    from test_backups import completed, upload

    from kanava.api import Services

    s, _, eid, _ = library
    save(s, eid)
    item = request(s, eid)
    complete(s, item)
    before = s.realignment.list(eid, 1)[0]
    archive = completed(s.backups, s.backups.enqueue('mapping-backup'))
    target = tmp_path.parent / (tmp_path.name + '-mapping-restored')
    completed(
        s.backups,
        s.backups.enqueue(
            'mapping-restore', upload_id=upload(s.backups, archive['archive_path']), destination=str(target)
        ),
    )
    restored = Services(target)
    assert restored.realignment.list(eid, 1)[0] == before
    assert decide(restored, item['request_id'])['draft']['alignment_valid']


def test_alignment_model_receives_full_glossary_and_guidelines_once(library):
    from kanava.contracts import PolicyInput

    services, project, eid, _ = library
    guide = 'Preserve every qualification and uncertainty.\n' * 10
    services.policies.save(
        'alignment-standard',
        PolicyInput(
            name='Canonical standard',
            scope='project',
            scope_id=project['project']['project_id'],
            guidelines={'translation': guide},
            entries=[
                {'entry_id': 'here', 'headword': 'བོད་', 'preferred': 'Tibetan'},
                {
                    'entry_id': 'elsewhere',
                    'headword': 'རིག་པ་',
                    'preferred': 'awareness',
                    'grammatical_forms': 'exact original value',
                },
            ],
        ),
        'alignment-standard',
    )
    save(services, eid)
    item = request(services, eid)
    cli = MappingCli(services)
    assert Pipeline(services, cli).run_next()
    supplied = cli.calls[0]['context']
    compact = supplied['policy']
    glossary = compact['glossary']
    entries = [
        {
            key: value
            for key, value in {
                **glossary['common_fields'],
                **dict(zip(glossary['columns'], row, strict=True)),
            }.items()
            if value is not None
        }
        for row in glossary['rows']
    ]
    with services.workspace.repo.connection() as db:
        req = services.workspace.repo.load(db, item['request_id'])
        retained = services.workspace.repo.document(db, req['context_ref'])
        assert entries == retained['policy']['entries']
        assert retained['policy']['collections'][0]['guidelines']['translation'] == guide
        restored = {
            **supplied,
            'source_tokens': {
                **supplied['source_tokens'],
                'tokens': [
                    dict(zip(supplied['source_tokens']['tokens']['columns'], row, strict=True))
                    for row in supplied['source_tokens']['tokens']['rows']
                ],
            },
            'target_tokens': [
                dict(zip(supplied['target_tokens']['columns'], row, strict=True))
                for row in supplied['target_tokens']['rows']
            ],
        }
        assert {key: value for key, value in restored.items() if key != 'policy'} == {
            key: value for key, value in retained.items() if key != 'policy'
        }
        assert services.realignment.TOKEN_TABLE_NOTE in cli.calls[0]['instructions']
        assert compact['policy_snapshot_ref'] == item['policy_ref']
    assert compact['guidelines'][0]['sections']['translation'] == guide
    assert all(
        'guidelines' not in collection and 'entries' not in collection
        for collection in compact['collections']
    )
    assert {entry['entry_id'] for entry in entries} == {'here', 'elsewhere'}


def test_alignment_token_tables_are_lossless_and_fit_a_long_passage_budget():
    import copy

    from kanava.cli import Cli
    from kanava.contracts import ExecutionProfile
    from kanava.integrity import json_bytes
    from kanava.realignment import Realignment

    # Conservative byte budgeting counts repeated field names; table columns
    # preserve even whitespace and repeated occurrences without that duplication.
    tokens = [
        {
            'token_id': i + 1,
            'start': i * 3,
            'end': i * 3 + 3,
            'text': 'བོད' if i % 2 else ' \u00a0 ',
            'kind': 'lexical' if i % 2 else 'whitespace',
        }
        for i in range(400)
    ]
    context = {
        'source_tokens': {'tokens': tokens, 'token_snapshot_id': 'exact-source-snapshot'},
        'target_tokens': copy.deepcopy(tokens),
        'whole_source': {'source_text': 'whole source ' * 3300},
        'policy': {'guidelines': ['full guide ' * 10500], 'glossary': {'all_fields': 'retained'}},
    }
    before = copy.deepcopy(context)
    projected = Realignment.model_context(context)
    for table in [projected['source_tokens']['tokens'], projected['target_tokens']]:
        assert [dict(zip(table['columns'], row, strict=True)) for row in table['rows']] == tokens
    assert projected['policy'] == context['policy'] and projected['whole_source'] == context['whole_source']
    assert context == before
    raw_prompt = {'context': context, 'instructions': 'Fixed instructions.'}
    compact_prompt = {
        'context': projected,
        'instructions': 'Fixed instructions.\n' + Realignment.TOKEN_TABLE_NOTE,
    }
    schema = json_bytes(AlignmentResponse.model_json_schema())
    preflight = {'effective_context_window': 258400}
    profile = ExecutionProfile()
    with pytest.raises(KanavaError) as rejected:
        Cli.budget(json_bytes(raw_prompt), schema, preflight, profile)
    assert rejected.value.code == 'CONTEXT_TOO_LARGE'
    budget = Cli.budget(json_bytes(compact_prompt), schema, preflight, profile)
    assert budget['input_upper_bound'] + budget['output_reserve_tokens'] <= 258400
