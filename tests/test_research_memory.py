import pytest
from conftest import response_for, retain_execution, two_translations
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.cli import Result
from kanava.contracts import (
    DraftCommit,
    DraftSave,
    ExecutionRecord,
    MemoryReuse,
    ModelRequest,
    ProjectCreate,
    ProposalDecision,
    ReadyInput,
    ResearchInput,
    ResearchResponse,
    ReviewResponse,
    SegmentProposal,
)
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.pipeline import Pipeline
from kanava.storage import identity, now


def research_library(tmp_path, group_id=None):
    s = Services(tmp_path)
    with two_translations():
        p = s.projects.create(
            ProjectCreate(title='Research origin', text='བོད་ ཡིག།\n\nཆོས།', word_matching=True), 'import'
        )
    version = p['source_edition']['active_text_version_id']
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {'actor': 'test fixture'})
        db.execute("UPDATE jobs SET state='cancelled'")
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text=t,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
                group_id=group_id,
            )
            for t in ['བོད་ ཡིག།', 'ཆོས།']
        ],
        ref,
    )
    s.projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], ref)
    eid = p['editions'][0]['translation_edition_id']
    request = s.translations.prepare([eid], 1, 'translation1')
    response = response_for(request)
    attempt = retain_execution(s.workspace, request, response)
    pair = s.translations.commit(request.request_id, attempt, response)['revisions'][0]
    return s, p, eid, pair


@pytest.fixture
def library(tmp_path):
    return research_library(tmp_path)


@pytest.fixture
def grouped_library(tmp_path):
    """The same library with both passages in one translation group."""
    return research_library(tmp_path, group_id='1')


def save(s, eid, text, seq=0):
    return s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=identity(),
            client_id='test',
            text=text,
            expected_sequence=seq,
            expected_parent_revision=1,
        ),
    )


def research_input(s, eid, action='lookup_word', side='source', selected=None):
    with s.workspace.repo.connection() as db:
        edition = s.workspace.edition(db, eid)
        draft, head = s.workspace.draft(db, eid, 1), s.workspace.head(db, eid, 1)
        text = (
            s.workspace.segment(db, edition.text_version_id, 1).source_text
            if side == 'source'
            else draft['text']
            if draft
            else head['target_text']
        )
        selected = selected or ('བོད་' if side == 'source' else text)
        start = text.index(selected)
        return ResearchInput(
            operation_id=identity(),
            action=action,
            translation_edition_id=eid,
            segment_id=1,
            side=side,
            start=start,
            end=start + len(selected),
            selected_text=selected,
            base_text_sha256=digest(text),
            expected_revision=head['revision'] if head else 0,
            expected_draft_sequence=draft['sequence'] if draft else 0,
        )


class ResearchCli:
    def __init__(self, s):
        self.s, self.calls, self.during = s, [], None

    def preflight(self, profile):
        return {'fixture': True}

    def recover_interrupted(self):
        return True

    def execute(self, request_id, operation, prompt, model, profile, **kwargs):
        assert operation == 'research'
        self.calls.append(prompt)
        context = prompt['context']
        if self.during:
            self.during()
        proposals = []
        if context['selection']['action'] == 'suggest_translation':
            span = context['allowed_target_spans'][0]
            proposals = [
                {
                    'start': span['start'],
                    'end': span['end'],
                    'old_text': context['target_base']['text'][span['start'] : span['end']],
                    'new_text': 'Written Tibetan.',
                    'reason': 'Fixture alternative.',
                }
            ]
        response = ResearchResponse.model_validate(
            {
                'title': 'Fixture explanation',
                'sections': [
                    {
                        'heading': 'Meaning',
                        'text': 'A retained test explanation, not live model output.',
                        'reference_ids': [r['reference_id'] for r in context['supplied_references'][:1]],
                    }
                ],
                'alternatives': [],
                'uncertainty': ['Fixture uncertainty'],
                'proposals': proposals,
            }
        )
        with self.s.workspace.repo.transaction() as db:
            r = self.s.workspace.repo
            ref = r.artifact(db, response)
            execution = ExecutionRecord(
                attempt_id=identity('attempt_'),
                request_id=request_id,
                operation='research',
                transport='fixture',
                execution_profile_ref=r.artifact(db, profile),
                prompt_ref=r.artifact(db, prompt),
                response_schema_ref=r.artifact(db, model.model_json_schema()),
                stdout_ref=ref,
                stderr_ref=r.artifact(db, b''),
                response_ref=ref,
                command=[],
                requested_model='fixture',
                requested_reasoning='fixture',
                effective_model=None,
                effective_reasoning=None,
                context_verified=True,
                context_evidence='Fixture; not live.',
                exit_code=0,
                status='completed',
                started_at=now(),
                completed_at=now(),
            )
            r.record(db, execution.attempt_id, 'execution', execution)
        return Result(execution, response, None)


def test_memory_preserves_all_draft_versions_and_old_context(library):
    s, p, eid, pair = library
    first = save(s, eid, 'Historical phrase.')
    memory = s.memory.search('Historical phrase.')['entries'][0]
    save(s, eid, 'Current phrase.', 1)
    assert s.memory.search('Historical phrase.')['entries'][0]['current'] is False
    current = s.memory.search('Current phrase.')['entries'][0]
    assert current['current'] and current['kind'] == 'draft' and not current['ready']
    assert len(s.memory.search('བོད་')['entries']) == 3
    assert first['policy_snapshot_ref']
    with s.workspace.repo.connection() as db:
        retained = s.workspace.repo.load(db, memory['record_id'])
        assert (
            retained['text'] == 'Historical phrase.'
            and retained['policy_snapshot_ref'] == first['policy_snapshot_ref']
        )


def test_literal_and_approximate_memory_and_language_filter(library):
    s, _, eid, _ = library
    save(s, eid, 'A literal [word]. Tibetan manuscript.')
    assert s.memory.search('[word].')['entries'][0]['target_text'].startswith('A literal')
    assert s.memory.search('[.*]')['entries'] == []
    assert s.memory.search('manuscrapt', approximate=True)['entries'][0]['match'] == 'approximate'
    assert s.memory.search('བོད་', language='fr')['entries'] == []
    assert s.memory.search('བོད་', edition_id='no such edition')['entries'] == []


def test_memory_reuse_preserves_origin_and_requires_fresh_alignment(library):
    s, _, eid, pair = library
    entry = s.memory.search('Tibetan')['entries'][0]
    draft = s.memory.reuse(
        eid,
        1,
        MemoryReuse(
            operation_id='reuse',
            record_id=entry['record_id'],
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=1,
        ),
    )
    assert draft['origin'] == 'memory_reuse' and draft['alignment'] is None
    with pytest.raises(KanavaError, match='alignment'):
        s.editor.commit(
            eid,
            1,
            DraftCommit(
                operation_id='commit', expected_sequence=1, expected_parent_revision=1, reason='Reuse'
            ),
        )
    with s.workspace.repo.connection() as db:
        assert s.workspace.head(db, eid, 1)['pair_revision_id'] == pair['pair_revision_id']
        origin = s.workspace.repo.document(db, draft['provenance_ref'])
        assert origin['memory_record_ref'] == entry['record_ref']


def test_memory_reuse_route_protects_the_current_draft(library):
    s, _, eid, pair = library
    entry = s.memory.search('Tibetan')['entries'][0]
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        passage = f'/api/editions/{eid}/segments/1'
        body = {
            'operation_id': 'reuse-memory',
            'record_id': entry['record_id'],
            'client_id': 'test',
            'expected_sequence': 0,
            'expected_parent_revision': pair['revision'],
        }
        draft = client.post(passage + '/reuse', json=body).raise_for_status().json()
        assert (draft['text'], draft['origin'], draft['alignment']) == (
            entry['target_text'],
            'memory_reuse',
            None,
        )
        refused = client.post(passage + '/reuse', json={**body, 'operation_id': 'stale-reuse'})
        assert (refused.status_code, refused.json()['code']) == (409, 'DRAFT_CONFLICT')
        current = client.get(passage).raise_for_status().json()
        assert current['draft']['sequence'] == draft['sequence']
        assert current['head']['pair_revision_id'] == pair['pair_revision_id']


def test_find_examples_has_real_corpus_and_memory_without_cli(library):
    s, p, eid, _ = library
    result = s.research.prepare(p['project']['project_id'], research_input(s, eid, 'find_examples'))
    assert result['job_id'] is None
    detail = s.research.detail(result['result_id'])
    assert detail['result']['execution_ref'] is None
    assert {'translation_memory', 'source_corpus'} == {r['kind'] for r in detail['references']}
    corpus = next(r['content'] for r in detail['references'] if r['kind'] == 'source_corpus')
    with s.workspace.repo.connection() as db:
        source = s.workspace.version(db, corpus['text_version_id']).source_text
        assert source[corpus['source_start'] : corpus['source_end']] == corpus['matched_text']
    note = s.research.pin(result['result_id'])
    assert note['anchor_text'] == 'བོད་' and note['research_result_id'] == result['result_id']
    assert s.research.pin(result['result_id'])['annotation_id'] == note['annotation_id']


@pytest.mark.parametrize('action', ['keyword', 'lookup_word', 'explain_grammar', 'suggest_translation'])
@pytest.mark.parametrize('legacy_profile', [False, True])
def test_all_model_research_operations_capture_full_context_and_complete_queue(
    library, action, legacy_profile, monkeypatch
):
    from kanava.contracts import ExecutionProfile

    s, p, eid, _ = library
    original = s.workspace.repo.artifact

    def retained_profile(db, value, media_type=None, **options):
        if legacy_profile and isinstance(value, ExecutionProfile):
            value = {**value.model_dump(), 'model': 'gpt-6-astra'}
        return original(db, value, media_type, **options)

    with monkeypatch.context() as retained:
        retained.setattr(s.workspace.repo, 'artifact', retained_profile)
        result = s.research.prepare(p['project']['project_id'], research_input(s, eid, action))
    cli = ResearchCli(s)
    pipeline = Pipeline(s, cli)
    assert pipeline.run_next()
    assert pipeline.detail(result['job_id'])['run']['state'] == 'completed', pipeline.detail(result['job_id'])
    context = cli.calls[0]['context']
    assert context['whole_source']['source_text'] == 'བོད་ ཡིག།\n\nཆོས།'
    history = s.research.list(p['project']['project_id'])
    detail = s.research.detail(history[0]['result_id'])
    assert detail['result']['execution_ref'] and detail['selection']['selected_text'] == 'བོད་'
    assert bool(detail['proposals']) == (action == 'suggest_translation')


def test_delayed_research_stays_on_original_draft_and_pin_is_unresolved(library):
    s, p, eid, _ = library
    save(s, eid, 'First target.')
    inp = research_input(s, eid, 'suggest_translation', 'target')
    result = s.research.prepare(p['project']['project_id'], inp)
    cli = ResearchCli(s)
    cli.during = lambda: save(s, eid, 'Later target.', 1)
    pipeline = Pipeline(s, cli)
    pipeline.run_next()
    assert pipeline.detail(result['job_id'])['run']['state'] == 'completed'
    detail = s.research.detail(s.research.list(p['project']['project_id'])[0]['result_id'])
    assert (
        detail['proposals'][0]['old_text'] == 'First target.'
        and detail['proposals'][0]['state'] == 'conflicted'
    )
    with pytest.raises(KanavaError):
        s.editor.decide(
            ProposalDecision(
                operation_id=identity(),
                proposal_ids=[detail['proposals'][0]['proposal_id']],
                decision='accept',
                client_id='test',
            )
        )
    note = s.research.pin(detail['result']['research_result_id'])
    assert note['anchor_text'] == 'First target.'
    assert s.annotations.list(p['project']['project_id'])[0]['anchor_status'] == 'unresolved'
    with s.workspace.repo.connection() as db:
        assert s.workspace.draft(db, eid, 1)['text'] == 'Later target.'


def test_stale_selection_and_empty_matches_are_distinct(library):
    s, p, eid, _ = library
    req = research_input(s, eid)
    save(s, eid, 'Changed target.')
    with pytest.raises(KanavaError):
        s.research.prepare(p['project']['project_id'], req)
    assert s.memory.search('No matching text')['entries'] == []
    assert s.memory.corpus('No matching text')['entries'] == []


def test_research_rejects_fabricated_reference_and_out_of_scope_edit(library):
    s, p, eid, _ = library
    req = s.research.prepare(
        p['project']['project_id'],
        research_input(s, eid, 'suggest_translation', side='target', selected='Tibetan'),
    )
    with s.workspace.repo.connection() as db:
        model_request = s.workspace.repo.load(db, req['request_id'], ModelRequest)
        context = s.workspace.repo.document(db, model_request.context_ref)
        profile = s.workspace.repo.document(db, model_request.execution_profile_ref)
    from kanava.contracts import ExecutionProfile

    cli = ResearchCli(s)
    result = cli.execute(
        req['request_id'],
        'research',
        {'context': context},
        ResearchResponse,
        ExecutionProfile.model_validate(profile),
    )
    for variant in ['citation', 'range']:
        candidate = result.value.model_copy(deep=True)
        if variant == 'citation':
            candidate.sections[0].reference_ids = ['invented_book']
        else:
            candidate.proposals[0].end = 13
            candidate.proposals[0].old_text = 'Tibetan text.'
        with s.workspace.repo.transaction() as db:
            execution = result.execution.model_copy(
                update={
                    'attempt_id': identity('attempt_'),
                    'response_ref': s.workspace.repo.artifact(db, candidate),
                }
            )
            s.workspace.repo.record(db, execution.attempt_id, 'execution', execution)
        with pytest.raises(KanavaError):
            s.research.commit(req['request_id'], candidate, execution)
    with s.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='research_result'").fetchone()[0] == 0


def test_research_request_retries_keep_pinned_draft_and_policy(library):
    s, p, eid, _ = library
    save(s, eid, 'Pinned before restart.')
    prepared = s.research.prepare(p['project']['project_id'], research_input(s, eid, 'lookup_word', 'target'))
    cli = ResearchCli(s)
    pipeline = Pipeline(s, cli)
    cli.during = lambda: pipeline.control(prepared['job_id'], 'pause')
    pipeline.run_next()
    assert pipeline.detail(prepared['job_id'])['job']['state'] == 'paused'
    save(s, eid, 'New text after pause.', 1)
    pipeline.control(prepared['job_id'], 'resume')
    cli.during = None
    pipeline.run_next()
    assert len(cli.calls) == 1  # The completed retained response is reused after resume.
    item = s.research.list(p['project']['project_id'])[0]
    detail = s.research.detail(item['result_id'])
    assert detail['selection']['selected_text'] == 'Pinned before restart.'
    assert pipeline.detail(prepared['job_id'])['job']['state'] == 'completed'


def test_generated_alternatives_and_historical_readiness_are_in_memory(library, person_actor):
    s, _, eid, pair = library
    s.editor.review(pair['pair_revision_id'], ReviewResponse(outcome='pass', findings=[]), 'human')
    s.editor.ready(eid, 1, ReadyInput(revision=1), 'ready1')
    entry = s.memory.search('Tibetan')['entries'][0]
    assert entry['ready'] and entry['was_ready'] and entry['reviewed']
    request = s.translations.prepare([eid], 1, 'new-alternative')
    response = response_for(request, 'An alternate rendering.')
    attempt = retain_execution(s.workspace, request, response)
    result = s.translations.commit(request.request_id, attempt, response)
    assert result['kind'] == 'proposals'
    alternative = s.memory.search('alternate rendering')['entries'][0]
    assert alternative['kind'] == 'proposal' and not alternative['ready']
    save(s, eid, 'Modified after review.')
    prior = s.memory.search('Tibetan text.')['entries'][0]
    assert not prior['ready'] and prior['was_ready']


def test_invalid_draft_alignment_does_not_authorize_research_target_edits(library):
    s, p, eid, pair = library
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=identity(),
            client_id='test',
            text='Changed.',
            expected_sequence=0,
            expected_parent_revision=1,
            alignment=[],
        ),
    )
    prepared = s.research.prepare(p['project']['project_id'], research_input(s, eid, 'suggest_translation'))
    with s.workspace.repo.connection() as db:
        request = s.workspace.repo.load(db, prepared['request_id'], ModelRequest)
        context = s.workspace.repo.document(db, request.context_ref)
        assert context['allowed_target_spans'] == []


def test_memory_per_passage_keeps_other_editions_beyond_many_revisions(library):
    """#331: twenty newer versions of one passage never hide the same text in another edition."""
    s, p, eid, _ = library
    other = p['editions'][1]['translation_edition_id']
    for sequence, text in enumerate(['Shared phrase in the other edition.', 'Since rewritten.']):
        s.editor.save(
            other,
            1,
            DraftSave(
                operation_id=identity(),
                client_id='test',
                text=text,
                expected_sequence=sequence,
                expected_parent_revision=0,
            ),
        )
    for sequence in range(22):
        save(s, eid, f'Shared phrase, version {sequence}.', sequence)
    assert other not in {
        e['translation_edition_id'] for e in s.memory.search('Shared phrase', limit=20)['entries']
    }
    for approximate in (False, True):
        found = s.memory.search('Shared phrase', limit=20, per_passage=True, approximate=approximate)
        assert [(e['translation_edition_id'], e['target_text']) for e in found['entries']] == [
            (eid, 'Shared phrase, version 21.'),
            (other, 'Shared phrase in the other edition.'),
        ], approximate
        assert found['matched'] == 2 and found['next_offset'] is None
