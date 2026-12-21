import pytest
from test_publications import published as published
from test_publications import ready

from kanava.contracts import (
    AnnotationInput,
    AnnotationSave,
    DraftCommit,
    DraftSave,
    ExecutionProfile,
    ExecutionRecord,
    GlossaryEntry,
    ModelRequest,
    PolicyInput,
    ReadingWindow,
    ReadyInput,
    ReviewFinding,
    ReviewResponse,
)
from kanava.passages import Passages, finding_count
from kanava.storage import identity, now


def ids(s, eid, status='all', query='', scope='all'):
    return [r['segment_id'] for r in s.reading.index(eid, query, scope, status)['items']]


def ai_review(s, pair, outcome='changes_requested', findings=()):
    response = ReviewResponse(outcome=outcome, findings=list(findings))
    r = s.workspace.repo
    with r.transaction() as db:
        req = ModelRequest(
            request_id=identity(),
            operation='review',
            project_id=pair['project_id'],
            text_version_id=pair['text_version_id'],
            segment_id=pair['segment_id'],
            context_ref=r.artifact(db, {'pair': pair}),
            instructions_ref=r.artifact(db, {'fixture': True}),
            execution_profile_ref=r.artifact(db, ExecutionProfile()),
            response_schema_ref=r.artifact(db, ReviewResponse.model_json_schema()),
            created_at=now(),
        )
        r.record(db, req.request_id, 'model_request', req)
        ref = r.artifact(db, response)
        execution = ExecutionRecord(
            attempt_id=identity(),
            request_id=req.request_id,
            operation='review',
            transport='fixture',
            execution_profile_ref=req.execution_profile_ref,
            prompt_ref=req.context_ref,
            response_schema_ref=req.response_schema_ref,
            stdout_ref=ref,
            stderr_ref=r.artifact(db, b''),
            response_ref=ref,
            command=[],
            requested_model='fixture',
            requested_reasoning='fixture',
            effective_model=None,
            effective_reasoning=None,
            context_verified=True,
            context_evidence='Synthetic status fixture, not live AI.',
            exit_code=0,
            status='completed',
            started_at=now(),
            completed_at=now(),
        )
        execution_ref = r.record(db, execution.attempt_id, 'execution', execution)
    return s.editor.review(pair['pair_revision_id'], response, 'ai', execution_ref)


def test_status_filters_keep_accepted_checkpoints_distinct_from_dirty_drafts(published):
    s, _, request = published
    eid = request.translation_edition_id
    assert ids(s, eid, 'not_ready') == [1, 2] and ids(s, eid, 'draft') == []
    ready(published)
    assert ids(s, eid, 'ready') == [1, 2]
    state = s.editor.state(eid, 1)
    draft = s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='marks',
            client_id='fixture',
            expected_sequence=0,
            expected_parent_revision=1,
            text=state['head']['target_text'],
            alignment=state['head']['alignment'],
            marks=[{'kind': 'italic', 'start': 0, 'end': 7}],
        ),
    )
    assert ids(s, eid, 'draft') == [1] and ids(s, eid, 'alignment') == [] and ids(s, eid, 'ready') == [2]
    accepted = s.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='accept',
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='Formatting checkpoint',
        ),
    )
    assert ids(s, eid, 'draft') == [] and ids(s, eid, 'not_ready') == [1]
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='words',
            client_id='fixture',
            expected_sequence=accepted['draft']['sequence'],
            expected_parent_revision=2,
            text='A changed translation.',
        ),
    )
    assert ids(s, eid, 'draft') == [1] and ids(s, eid, 'alignment') == [1]
    assert ids(s, eid, 'untranslated') == []


def test_policy_updates_use_applicable_changes_and_explicit_human_acknowledgement(published, person_actor):
    s, _, request = published
    eid = request.translation_edition_id
    ready(published)
    s.policies.save(
        'unrelated',
        PolicyInput(
            name='Unrelated term',
            scope='global',
            entries=[GlossaryEntry(entry_id='x', headword='missing-term', preferred='Elsewhere')],
        ),
        'unrelated',
    )
    assert ids(s, eid, 'ready') == [1, 2] and ids(s, eid, 'policy_updates') == []
    s.policies.save(
        'changed',
        PolicyInput(
            name='Changed term',
            scope='global',
            entries=[GlossaryEntry(entry_id='y', headword='བོད་', preferred='Tibet')],
        ),
        'changed',
    )
    assert ids(s, eid, 'policy_updates') == [1] and ids(s, eid, 'not_ready') == [1]
    assert ids(s, eid, 'ready') == [2]
    # The project overview must withhold the same stale Ready mark as the editor.
    from kanava import desk

    with s.workspace.repo.connection() as db:
        pid = s.workspace.edition(db, eid).project_id
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    current = next(item for item in summary['editions'] if item['translation_edition_id'] == eid)
    assert current['ready'] == 1 and current['counts']['policy_updates'] == 1
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'review-new-policy')
    assert ids(s, eid, 'ready') == [1, 2] and ids(s, eid, 'policy_updates') == []


def test_passage_state_names_the_glossary_terms_that_apply_to_it(published):
    s, _, request = published
    eid = request.translation_edition_id
    assert s.editor.state(eid, 1)['terms'] == []
    s.policies.save(
        'terms',
        PolicyInput(
            name='Terms',
            scope='global',
            entries=[
                GlossaryEntry(
                    entry_id='tibet',
                    headword='བོད་',
                    preferred='Tibet',
                    allowed=['Tibetan'],
                    definition='The land and its language.',
                ),
                GlossaryEntry(entry_id='absent', headword='missing-term', preferred='Elsewhere'),
            ],
        ),
        'terms',
    )
    terms = s.editor.state(eid, 1)['terms']
    assert [term['entry_id'] for term in terms] == ['tibet']
    assert {
        key: terms[0][key]
        for key in ('headword', 'preferred', 'aliases', 'allowed', 'discouraged', 'definition', 'mandatory')
    } == {
        'headword': 'བོད་',
        'preferred': 'Tibet',
        'aliases': [],
        'allowed': ['Tibetan'],
        'discouraged': [],
        'definition': 'The land and its language.',
        'mandatory': True,
    }


def test_latest_ai_review_is_separate_from_human_ready_and_never_transfers_revision(published):
    s, _, request = published
    eid = request.translation_edition_id
    pair = s.editor.state(eid, 1)['head']
    ai_review(s, pair)
    assert ids(s, eid, 'ai_findings') == [1] and ids(s, eid, 'ready') == []
    ready(published)
    # Ready keeps the wording: the review's point is recorded as kept by that Ready, so nothing on the passage
    # is left to review. The review itself stays as it was, and a newer review is a new point.
    kept = [point['decision'] for point in s.editor.state(eid, 1)['points']]
    assert [(d['outcome'], bool(d['ready_event_id'])) for d in kept] == [('keep', True)]
    assert ids(s, eid, 'ai_findings') == [] and ids(s, eid, 'ready') == [1, 2]
    ai_review(s, pair, 'pass')
    assert ids(s, eid, 'ai_findings') == []
    ai_review(s, pair)
    assert ids(s, eid, 'ai_findings') == [1]
    draft = s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='save',
            client_id='fixture',
            expected_sequence=0,
            expected_parent_revision=1,
            text=pair['target_text'],
            alignment=pair['alignment'],
        ),
    )
    s.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='commit',
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='New review revision',
        ),
    )
    assert ids(s, eid, 'ai_findings') == [] and ids(s, eid, 'not_ready') == [1]


def test_finding_count_is_the_ai_findings_filter_as_a_number():
    passing, silent, named = (
        {'outcome': 'pass', 'findings': []},
        {'outcome': 'uncertain', 'findings': []},
        {'outcome': 'changes_requested', 'findings': [{}, {}]},
    )
    assert [
        finding_count(0, None),
        finding_count(2, None),
        finding_count(1, passing),
        finding_count(0, silent),
        finding_count(1, named),
    ] == [0, 2, 1, 1, 3]
    # Validation diagnostics and retained glossary checks count too: what Ready asks to acknowledge is what is
    # marked.
    assert [finding_count(0, None, 2), finding_count(1, passing, 1)] == [2, 2]


def test_retained_glossary_checks_mark_the_passage_where_ready_asks_about_them(published):
    # Coherence review V5: a passage Ready stops on carries a mark. A glossary check retained with its
    # revision counts in the window (the gutter), the filter and Contents alike.
    s, _, request = published
    eid = request.translation_edition_id
    pair = s.editor.state(eid, 1)['head']
    with s.workspace.repo.transaction() as db:
        s.workspace.repo.record(
            db,
            'policy_check_' + pair['pair_revision_id'],
            'policy_check',
            {
                'schema_version': 1,
                'pair_revision_id': pair['pair_revision_id'],
                'policy_ref': pair['policy_snapshot_ref'],
                'findings': [{'code': 'preferred_rendering', 'message': 'Use the preferred rendering.'}],
                'created_at': '2026-12-05T00:00:00Z',
            },
        )
    counts = {
        row['segment'].segment_id: row['findings']
        for row in s.reading.window(eid, ReadingWindow(segment_ids=[1, 2]), editable=True)['rows']
    }
    assert counts == {1: 1, 2: 0} and ids(s, eid, 'ai_findings') == [1]


def test_editing_window_counts_ai_findings_as_the_filter_does(published):
    s, _, request = published
    eid = request.translation_edition_id

    def counts():
        return {
            row['segment'].segment_id: row['findings']
            for row in s.reading.window(eid, ReadingWindow(segment_ids=[1, 2]), editable=True)['rows']
        }

    assert counts() == {1: 0, 2: 0} and ids(s, eid, 'ai_findings') == []
    pair = s.editor.state(eid, 1)['head']
    finding = ReviewFinding(
        code='omission',
        note='A qualifier is missing.',
        source_token_ids=[1],
        target_spans=[],
        suggestion=None,
    )
    ai_review(s, pair, findings=[finding, finding])
    assert counts() == {1: 2, 2: 0} and ids(s, eid, 'ai_findings') == [1]
    ai_review(s, pair)
    assert counts() == {1: 1, 2: 0} and ids(s, eid, 'ai_findings') == [1]
    ai_review(s, pair, 'pass')
    assert counts() == {1: 0, 2: 0} and ids(s, eid, 'ai_findings') == []
    # The index carries each passage's list item, so the editor can set a list's items close together.
    assert all('list_item_id' in item for item in s.reading.index(eid)['items'])


def test_ready_projection_cannot_borrow_another_edition_human_event(published, person_actor):
    s, project, request = published
    eid = request.translation_edition_id
    ready(published)
    other = next(
        e['translation_edition_id'] for e in project['editions'] if e['translation_edition_id'] != eid
    )
    s.editor.ready(other, 1, ReadyInput(revision=1, acknowledge_findings=True), 'other-ready')
    with s.workspace.repo.transaction() as db:
        db.execute(
            (
                'UPDATE ready SET event_id=(SELECT event_id FROM ready WHERE edition_id=? AND segment_id=1) '
                'WHERE edition_id=? AND segment_id=1'
            ),
            (other, eid),
        )
    assert ids(s, eid, 'ready') == [2] and ids(s, other, 'ready') == [1]


def test_annotation_search_is_literal_and_bound_to_source_and_edition(published):
    s, project, request = published
    eid = request.translation_edition_id
    version = project['source_edition']['active_text_version_id']
    other = next(
        e['translation_edition_id'] for e in project['editions'] if e['translation_edition_id'] != eid
    )
    for aid, edition, segment, body in [
        ('ours', eid, 1, '[.*] reference'),
        ('theirs', other, 2, '[.*] reference'),
        ('shared', None, 2, 'Shared source note'),
    ]:
        s.annotations.save(
            project['project']['project_id'],
            aid,
            AnnotationSave(
                operation_id=aid,
                expected_revision=0,
                annotation=AnnotationInput(
                    type='research',
                    body=body,
                    text_version_id=version,
                    segment_id=segment,
                    translation_edition_id=edition,
                ),
            ),
        )
    assert ids(s, eid, query='[.*]', scope='annotations') == [1]
    assert ids(s, other, query='[.*]', scope='annotations') == [2]
    assert ids(s, eid, query='Shared source', scope='all') == [2]
    assert ids(s, eid, query='Shared source', scope='target') == []
    assert ids(s, eid, scope='annotations') == [1, 2]
    assert ids(s, eid, query='translation_edition_id', scope='annotations') == []


def test_find_ignores_case_in_english_and_keeps_tibetan_exact(published):
    (
        """Find's index (#404): an English word is found in any case, at the start of a sentence too, and """
        "counted where it\n"
        "occurs; a Tibetan query matches only the same characters, tsheg included."
    )
    s, _, request = published
    eid = request.translation_edition_id
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='case',
            client_id='fixture',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Primordial wisdom is present. It is primordial.',
        ),
    )

    def found(query, scope='all'):
        return {
            item['segment_id']: item['matches'] for item in s.reading.index(eid, query, scope, 'all')['items']
        }

    assert found('primordial') == found('PRIMORDIAL') == found('Primordial') == {1: 2}
    # Passage 2's accepted translation opens with the word: "Tibetan text."
    assert found('tibetan', 'target') == found('TIBETAN', 'target') == {2: 1}
    assert found('primordial', 'source') == {}
    assert found('བོད་', 'source') == {1: 1} and found('ཆོས', 'source') == {2: 1}
    # The non-breaking tsheg is another character, and nothing joins the syllables across the space.
    assert found('བོད༌', 'source') == {} and found('བོད་ཡིག', 'source') == {}


def test_unresolved_navigation_uses_source_order_filters_and_current_edition(published, person_actor):
    s, project, request = published
    eid = request.translation_edition_id
    other = next(
        e['translation_edition_id'] for e in project['editions'] if e['translation_edition_id'] != eid
    )
    passages = Passages(s)
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready-first')
    assert passages.unresolved(eid, 0, 1)['segment_id'] == 2
    assert passages.unresolved(eid, 3, -1)['segment_id'] == 2
    assert passages.unresolved(eid, 2, -1)['segment_id'] is None
    assert passages.unresolved(eid, 0, 1, status='ready')['remaining'] == 0
    assert passages.unresolved(other, 0, 1)['segment_id'] == 1
    assert passages.unresolved(other, 1, 1, wrap=True)['segment_id'] == 2
    assert passages.unresolved(other, 2, 1)['segment_id'] is None
    assert passages.unresolved(other, 2, 1, wrap=True)['segment_id'] == 1
    assert passages.unresolved(eid, 2, 1, status='ready', wrap=True)['segment_id'] is None
    advance = passages.unresolved(eid, 0, 1, status='not_ready', include_index=True)
    assert [item['segment_id'] for item in advance['index']['items']] == [advance['segment_id']] == [2]
    assert passages.unresolved(eid, 0, 1, query='Does not exist')['segment_id'] is None
    result = s.reading.index(eid)
    assert result['counts']['ready'] == result['counts']['not_ready'] == 1
    assert not any('source_text' in i or 'target_text' in i for i in result['items'])


def test_empty_and_whitespace_drafts_are_untranslated_without_fake_alignment_work(published):
    s, _, request = published
    eid = request.translation_edition_id
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='empty',
            client_id='fixture',
            expected_sequence=0,
            expected_parent_revision=1,
            text='\u2003\n',
        ),
    )
    assert ids(s, eid, 'untranslated') == [1] and ids(s, eid, 'draft') == [1]
    assert ids(s, eid, 'alignment') == []
    assert s.editor.state(eid, 1)['draft']['text'] == '\u2003\n'


@pytest.mark.parametrize('scope,status', [('wrong', 'all'), ('all', 'wrong')])
def test_unknown_filters_are_rejected(published, scope, status):
    from kanava.errors import KanavaError

    s, _, request = published
    with pytest.raises(KanavaError):
        s.reading.index(request.translation_edition_id, scope=scope, status=status)


@pytest.mark.parametrize(
    'change', ['metadata', 'preferred', 'alias', 'duplicate', 'context', 'guideline', 'baseline']
)
def test_compiled_policy_delta_matches_retained_currency(published, change):
    import copy

    from kanava.passages import policy_delta

    s, _, request = published
    with s.workspace.repo.connection() as db:
        before = s.policies.effective(db, s.workspace.edition(db, request.translation_edition_id))
    before['entries'] = [
        {
            **GlossaryEntry(
                entry_id='term', headword='བོད་', preferred='Tibet', aliases=['alias']
            ).model_dump(),
            'collection_revision': 1,
            'collection_id': 'collection',
            'precedence': 0,
        }
    ]
    after = copy.deepcopy(before)
    if change == 'metadata':
        after['entries'][0].update(collection_revision=2, collection_id='other', entry_id='renamed')
    elif change == 'preferred':
        after['entries'][0]['preferred'] = 'Tibetan'
    elif change == 'alias':
        after['entries'][0]['aliases'] = ['another']
    elif change == 'duplicate':
        after['entries'].append(copy.deepcopy(after['entries'][0]))
    elif change == 'context':
        after['entries'][0]['context'] = 'A different usage'
    elif change == 'guideline':
        after['guidelines'].append({'precedence': 1, 'sections': {'style': 'Concise.'}})
    elif change == 'baseline':
        after['baseline'] += ' Changed fixture baseline.'
    all_passages, terms = policy_delta(before, after)
    for source in ['བོད་ ཡིག།', 'No applicable entry', 'alias', 'another', 'alias another', '']:
        assert (all_passages or any(term in source for term in terms)) == (
            s.policies.currency(before, source) != s.policies.currency(after, source)
        )
        # Guideline wording puts nothing out of date; only the exact comparison, which a review someone asked
        # for is matched on, tells the two apart.
        if change == 'guideline':
            assert not all_passages and not terms
            assert s.policies.fingerprint(before, source) != s.policies.fingerprint(after, source)


def test_initial_translation_uncertainty_is_visible_even_after_ai_review_passes(
    work, segmented, person_actor
):
    from conftest import response_for, retain_execution

    from kanava.api import Services
    from kanava.contracts import TranslationIssue

    w, _, _, translations = work
    s = Services(w.repo.directory)
    eid = segmented['editions'][0]['translation_edition_id']
    request = translations.prepare([eid], 1, 'uncertainty')
    response = response_for(request)
    response.outputs[0].translation_issues = [
        TranslationIssue(code='ambiguous_reading', source_token_ids=[1], note='Retained source uncertainty.')
    ]
    translations.commit(request.request_id, retain_execution(w, request, response), response)
    state = s.editor.state(eid, 1)
    ai_review(s, state['head'], 'pass')
    assert ids(s, eid, 'ai_findings') == [1]
    assert state['head']['translation_issues'][0]['note'] == 'Retained source uncertainty.'
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'acknowledge')
    # Ready records the doubt as kept; withdrawing Ready opens it again.
    assert ids(s, eid, 'ready') == [1] and ids(s, eid, 'ai_findings') == []
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=False), 'withdraw')
    assert ids(s, eid, 'ready') == [] and ids(s, eid, 'ai_findings') == [1]
