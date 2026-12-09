(
    """Answerable points (Q13), merged doubts (T5) and honest Ready (Q14): one decision record per point, """
    "attributed and\n"
    "bound to the revision and evidence it answered. See docs/history/WEAK-SPOTS-20261207.md."
)

import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.contracts import PointDecision, ReadyInput
from kanava.errors import KanavaError
from kanava.note_contracts import ThreadPost, ThreadUpdate
from kanava.passage_points import KEY, _point_id, merge
from kanava.storage import AUDIT_ACTOR, identity
from scripts.serve_test import review_fixture, seed

# Two findings: one on the words the translator was unsure of, one elsewhere.
FINDINGS = [
    {
        'code': 'word_choice',
        'note': 'Read the first word again.',
        'source_token_ids': [1],
        'target_spans': [{'start': 0, 'end': 7}],
        'suggestion': 'Written Tibetan',
    },
    {
        'code': 'register',
        'note': 'The last word is too plain.',
        'source_token_ids': [3],
        'target_spans': [{'start': 8, 'end': 12}],
        'suggestion': None,
    },
]


@pytest.fixture
def passage(tmp_path):
    s = Services(tmp_path)
    p = seed(s, uncertainty=True)
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    eid = p['editions'][0]['translation_edition_id']
    review_fixture(s, eid, 1, findings=FINDINGS)
    return s, p['project']['project_id'], eid


def points(s, eid):
    return s.editor.state(eid, 1)['points']


def decide(s, eid, point_id, outcome, reason='', operation_id=None):
    return s.editor.decide_point(
        eid,
        1,
        point_id,
        PointDecision(operation_id=operation_id or identity(), outcome=outcome, reason=reason),
    )


def test_a_doubt_and_a_finding_on_the_same_words_are_one_point_answered_once(passage):
    s, _, eid = passage
    found = points(s, eid)
    assert [[voice['who'] for voice in point['voices']] for point in found] == [
        ['reviewer', 'translator'],
        ['reviewer'],
    ]
    merged = found[0]
    assert merged['voices'][0]['suggestion'] == 'Written Tibetan' and merged['voices'][1]['kind'] == 'doubt'
    assert merged['source_token_ids'] == [1] and merged['target_spans'] == [{'start': 0, 'end': 7}]
    assert all(point['decision'] is None for point in found)


def test_merge_joins_overlapping_words_and_keeps_points_about_no_words_apart():
    def voice(kind, tokens=(), spans=()):
        return {
            'kind': kind,
            'source_token_ids': list(tokens),
            'target_spans': [{'start': a, 'end': b} for a, b in spans],
        }

    groups = merge(
        [
            voice('finding', [1], [(0, 5)]),
            voice('check'),
            voice('doubt', [2]),
            voice('finding', [], [(3, 9)]),
            voice('finding'),
            voice('doubt', [2, 4]),
            voice('doubt', [4]),
        ]
    )
    assert [[v['kind'] for v in group] for group in groups] == [
        ['finding', 'finding'],
        ['check'],
        ['doubt', 'doubt', 'doubt'],
        ['finding'],
    ]


def test_a_check_about_aligned_words_joins_the_finding_about_them():
    """
    A check that names words is a point about them like any other (T5, #393); one about none stays apart.
    """

    def voice(kind, tokens=(), spans=()):
        return {
            'kind': kind,
            'source_token_ids': list(tokens),
            'target_spans': [{'start': a, 'end': b} for a, b in spans],
        }

    found = [
        voice('finding', [1], [(0, 7)]),
        voice('check', [], [(4, 7)]),
        voice('check'),
        voice('check', [3], []),
    ]
    assert [[v['kind'] for v in group] for group in merge(found)] == [
        ['finding', 'check'],
        ['check'],
        ['check'],
    ]
    # As points were made before, every check stays apart.
    assert len(merge(found, checks_join=False)) == 4


def glossary_checks(monkeypatch, s, *codes):
    """Kanava's glossary checks of the passage, as named here."""
    checks = [
        {
            'code': 'TERMINOLOGY_REVIEW',
            'entry_id': f'term-{code}',
            'headword': code,
            'form': code,
            'message': f"Preferred rendering '{code}' was not found; review context and inflection.",
        }
        for code in codes
    ]
    monkeypatch.setattr(s.editor.p, 'checks', lambda *args, **kwargs: [dict(check) for check in checks])


def test_a_new_check_never_renames_the_points_after_it_or_drops_their_answers(passage, monkeypatch):
    s, _, eid = passage

    def checks():
        return [point for point in points(s, eid) if point['voices'][0]['kind'] == 'check']

    glossary_checks(monkeypatch, s, 'text', 'script')
    before = {point['voices'][0]['headword']: point['point_id'] for point in checks()}
    decide(s, eid, before['script'], 'keep', 'Script is right here.')
    # A glossary change adds a check ahead of the others.
    glossary_checks(monkeypatch, s, 'letters', 'text', 'script')
    after = {point['voices'][0]['headword']: point for point in checks()}
    assert (
        after['script']['point_id'] == before['script']
        and after['script']['decision']['reason'] == 'Script is right here.'
    )
    assert after['text']['point_id'] == before['text'] and after['letters']['decision'] is None
    # The same check twice is one point.
    glossary_checks(monkeypatch, s, 'text', 'text', 'script')
    assert [point['voices'][0]['headword'] for point in checks()] == ['text', 'script']


def test_an_answer_recorded_before_checks_lost_their_place_in_the_id_stays_with_its_point(
    passage, monkeypatch
):
    s, _, eid = passage
    glossary_checks(monkeypatch, s, 'text', 'script')
    finding = points(s, eid)[0]
    decide(s, eid, finding['point_id'], 'keep', 'As it is.')
    check = next(point for point in points(s, eid) if point['voices'][0].get('headword') == 'script')
    # An answer on the check recorded under its id from before #393, which named the check's place among the
    # checks.
    repo = s.workspace.repo
    with repo.transaction() as db:
        data, version = repo.setting(db, eid, KEY.format(1), {})
        legacy = _point_id(data['pair_revision_ref'], check['voices'], legacy=True)
        assert legacy != check['point_id']
        earlier = {**data['decisions'][finding['point_id']], 'reason': 'Script is the term here.'}
        repo.save_setting(
            db, eid, KEY.format(1), {**data, 'decisions': {**data['decisions'], legacy: earlier}}, version
        )
    assert (
        next(point for point in points(s, eid) if point['point_id'] == check['point_id'])['decision']
        == earlier
    )
    # Answering another point keeps it, now under the point's id.
    decide(s, eid, finding['point_id'], 'reopen')
    with repo.connection() as db:
        data, _ = repo.setting(db, eid, KEY.format(1), {})
    assert data['decisions'] == {check['point_id']: earlier}
    decide(s, eid, check['point_id'], 'reopen')
    assert all(point['decision'] is None for point in points(s, eid))


@pytest.mark.parametrize(
    'checks, term, place',
    [
        # Recorded before a new check came ahead of it.
        (('letters', 'text', 'script'), 'script', -1),
        # Recorded on the second of two identical checks, which are one check now.
        (('text', 'text', 'script'), 'text', 1),
    ],
)
def test_an_answer_recorded_at_another_place_of_a_check_stays_with_it(
    passage, monkeypatch, checks, term, place
):
    (
        """Before #393 a check's place among the checks named its point; an answer recorded at another """
        "place of the same\n"
        "check is still its answer (#396)."
    )
    s, _, eid = passage
    glossary_checks(monkeypatch, s, *checks)
    finding = points(s, eid)[0]
    decide(s, eid, finding['point_id'], 'keep', 'As it is.')
    check = next(point for point in points(s, eid) if point['voices'][0].get('headword') == term)
    voice = check['voices'][0]
    repo = s.workspace.repo
    with repo.transaction() as db:
        data, version = repo.setting(db, eid, KEY.format(1), {})
        elsewhere = _point_id(
            data['pair_revision_ref'], [{**voice, 'index': voice['index'] + place}], legacy=True
        )
        answer = {**data['decisions'][finding['point_id']], 'reason': 'The term is right here.'}
        repo.save_setting(
            db, eid, KEY.format(1), {**data, 'decisions': {**data['decisions'], elsewhere: answer}}, version
        )
    assert (
        next(point for point in points(s, eid) if point['point_id'] == check['point_id'])['decision']
        == answer
    )
    decide(s, eid, finding['point_id'], 'reopen')
    with repo.connection() as db:
        data, _ = repo.setting(db, eid, KEY.format(1), {})
    assert data['decisions'] == {check['point_id']: answer}


def test_keeping_a_point_is_recorded_with_its_reason_and_can_be_reopened(passage, person_actor):
    s, _, eid = passage
    point = points(s, eid)[0]
    operation = identity()
    kept = decide(s, eid, point['point_id'], 'keep', '  The established term.  ', operation)
    assert kept['decision']['outcome'] == 'keep' and kept['decision']['reason'] == 'The established term.'
    assert kept['decision']['actor'] == 'local-user' and kept['decision']['ready_event_id'] is None
    # The same operation answers again without a second record.
    assert decide(s, eid, point['point_id'], 'keep', '  The established term.  ', operation) == kept
    assert points(s, eid)[0]['decision'] == kept['decision'] and points(s, eid)[1]['decision'] is None
    decide(s, eid, point['point_id'], 'reopen')
    assert points(s, eid)[0]['decision'] is None
    with s.workspace.repo.connection() as db:
        kinds = [
            row[0]
            for row in db.execute(
                "SELECT kind FROM events WHERE entity_id=? AND kind='points.decided'", (eid,)
            )
        ]
    assert len(kinds) == 2


def test_an_agent_decision_is_never_attributed_to_you(passage):
    s, _, eid = passage
    point = points(s, eid)[1]
    token = AUDIT_ACTOR.set('agent')
    try:
        kept = decide(s, eid, point['point_id'], 'keep', 'Supported by the commentary.')
    finally:
        AUDIT_ACTOR.reset(token)
    assert kept['decision']['actor'] == 'agent'


def test_a_decision_belongs_to_its_review_and_never_carries_to_a_newer_one(passage):
    s, _, eid = passage
    point = points(s, eid)[1]
    decide(s, eid, point['point_id'], 'keep')
    review_fixture(s, eid, 1, findings=FINDINGS)
    found = points(s, eid)
    assert point['point_id'] not in {p['point_id'] for p in found}
    assert all(p['decision'] is None for p in found)
    with pytest.raises(KanavaError) as error:
        decide(s, eid, point['point_id'], 'keep')
    assert error.value.code == 'POINT_SUPERSEDED'


def test_point_route_records_the_answer_and_refuses_a_superseded_point(passage):
    s, _, eid = passage
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        passage_path = f'/api/editions/{eid}/segments/1'
        point = client.get(passage_path).raise_for_status().json()['points'][0]
        path = f"{passage_path}/points/{point['point_id']}"
        body = {'operation_id': 'keep-point', 'outcome': 'keep', 'reason': 'The established rendering.'}
        decision = client.post(path, json=body).raise_for_status().json()['decision']
        assert decision['actor'] == 'local-user' and decision['reason'] == body['reason']
        assert client.get(passage_path).json()['points'][0]['decision'] == decision

        review_fixture(s, eid, 1, findings=FINDINGS)
        refused = client.post(path, json={**body, 'operation_id': 'keep-stale-point'})
        assert (refused.status_code, refused.json()['code']) == (409, 'POINT_SUPERSEDED')
        assert all(point['decision'] is None for point in client.get(passage_path).json()['points'])


def test_asking_the_translator_records_the_question_and_a_reply_links_without_deciding(passage):
    s, pid, eid = passage
    first, second = points(s, eid)
    asked = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id=identity(),
            note_id=identity('note_'),
            edition_id=eid,
            segment_id=1,
            body='Please read the first word again.',
            assigned_to='translator',
            point_id=first['point_id'],
        ),
    )
    replied = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id=identity(),
            note_id=identity('note_'),
            edition_id=eid,
            segment_id=1,
            body='Plain is right here.',
            assigned_to='reviewer',
            point_id=second['point_id'],
        ),
    )
    assert f"point:{first['point_id']}" in asked['tags'] and f"point:{second['point_id']}" in replied['tags']
    first, second = points(s, eid)
    assert first['decision']['outcome'] == 'ask' and first['decision']['note_id'] == asked['annotation_id']
    assert second['decision'] is None
    with pytest.raises(KanavaError) as error:
        s.note_threads.post(
            pid,
            ThreadPost(
                operation_id=identity(),
                note_id=identity('note_'),
                edition_id=eid,
                segment_id=1,
                body='Too late.',
                assigned_to='reviewer',
                point_id='0' * 64,
            ),
        )
    assert error.value.code == 'POINT_SUPERSEDED'


def test_ready_keeps_what_is_open_and_withdrawing_it_restores_every_earlier_answer(passage, person_actor):
    s, pid, eid = passage
    first, second = points(s, eid)
    asked = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id=identity(),
            note_id=identity('note_'),
            edition_id=eid,
            segment_id=1,
            body='Please read the first word again.',
            assigned_to='translator',
            point_id=first['point_id'],
        ),
    )
    # Ready keeps the wording: both points are recorded as kept by it, and it says how many.
    result = s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())
    assert result['kept'] == 2
    first, second = points(s, eid)
    assert first['decision']['outcome'] == second['decision']['outcome'] == 'keep'
    assert (
        first['decision']['ready_event_id'] == result['event_id']
        and first['decision']['note_id'] == asked['annotation_id']
    )
    # A point you kept yourself stays yours; withdrawing Ready gives back the question and the open point.
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=False), identity())
    first, second = points(s, eid)
    assert first['decision']['outcome'] == 'ask' and second['decision'] is None
    decide(s, eid, second['point_id'], 'keep', 'Mine.')
    result = s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())
    assert result['kept'] == 1
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=False), identity())
    first, second = points(s, eid)
    assert second['decision']['reason'] == 'Mine.' and first['decision']['outcome'] == 'ask'


def test_ready_without_open_points_keeps_nothing_and_an_agent_still_cannot_mark_ready(passage, person_actor):
    s, _, eid = passage
    for point in points(s, eid):
        decide(s, eid, point['point_id'], 'keep')
    assert (
        s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())[
            'kept'
        ]
        == 0
    )
    token = AUDIT_ACTOR.set('agent')
    try:
        with pytest.raises(KanavaError) as error:
            s.editor.ready(eid, 2, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())
    finally:
        AUDIT_ACTOR.reset(token)
    assert error.value.code == 'HUMAN_REVIEW_REQUIRED'


def proposal_state(s, eid, proposal_id):
    return next(p['state'] for p in s.editor.state(eid, 1)['proposals'] if p['proposal_id'] == proposal_id)


def test_keeping_a_point_declines_its_suggestion_and_reopening_offers_it_again(passage, person_actor):
    s, _, eid = passage
    first = points(s, eid)[0]
    suggestion = first['voices'][0]['proposal_id']
    assert suggestion and proposal_state(s, eid, suggestion) == 'pending'
    assert first['voices'][1].get('proposal_id') is None
    kept = decide(s, eid, first['point_id'], 'keep')
    assert kept['decision']['declined'] == [suggestion] and proposal_state(s, eid, suggestion) == 'declined'
    # Giving a reason afterwards keeps the record of what was declined.
    assert decide(s, eid, first['point_id'], 'keep', 'Settled usage.')['decision']['declined'] == [suggestion]
    decide(s, eid, first['point_id'], 'reopen')
    assert proposal_state(s, eid, suggestion) == 'pending' and points(s, eid)[0]['decision'] is None
    # Ready keeps the wording without deciding the suggestion, so withdrawing Ready leaves it as it was.
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())
    assert proposal_state(s, eid, suggestion) == 'pending'


def test_a_newer_review_answers_with_its_own_suggestion(passage):
    s, _, eid = passage
    earlier = points(s, eid)[0]['voices'][0]['proposal_id']
    review_fixture(s, eid, 1, findings=FINDINGS)
    newer = points(s, eid)[0]['voices'][0]['proposal_id']
    assert newer and newer != earlier


def test_sending_a_reply_about_a_point_to_the_translator_asks_about_it(passage):
    s, pid, eid = passage
    first = points(s, eid)[0]
    reply = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id=identity(),
            note_id=identity('note_'),
            edition_id=eid,
            segment_id=1,
            body='Is this the established term?',
            assigned_to='reviewer',
            point_id=first['point_id'],
        ),
    )
    assert points(s, eid)[0]['decision'] is None
    s.note_threads.update(
        pid,
        reply['annotation_id'],
        ThreadUpdate(
            operation_id=identity(),
            edition_id=eid,
            expected_revision=reply['entity_version'],
            assigned_to='translator',
        ),
    )
    decision = points(s, eid)[0]['decision']
    assert decision['outcome'] == 'ask' and decision['note_id'] == reply['annotation_id']


def test_keeping_a_point_resolves_the_conversation_about_it_and_reopening_opens_it_again(
    passage, person_actor
):
    s, pid, eid = passage
    first = points(s, eid)[0]
    asked = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id=identity(),
            note_id=identity('note_'),
            edition_id=eid,
            segment_id=1,
            body='Please read the first word again.',
            assigned_to='translator',
            point_id=first['point_id'],
        ),
    )
    s.note_threads.update(
        pid,
        asked['annotation_id'],
        ThreadUpdate(
            operation_id=identity(),
            edition_id=eid,
            expected_revision=asked['entity_version'],
            assigned_to='reviewer',
        ),
    )

    def note_state():
        with s.workspace.repo.connection() as db:
            return s.workspace.repo.entity(db, asked['annotation_id'], kind='annotation')[0]['state']

    kept = decide(s, eid, first['point_id'], 'keep', 'The translator agreed.')
    assert kept['decision']['resolved'] == [asked['annotation_id']] and note_state() in {
        'completed',
        'resolved',
    }
    decide(s, eid, first['point_id'], 'reopen')
    assert note_state() == 'open'
    # Ready keeps the wording and leaves the conversation as it was.
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())
    assert note_state() == 'open'


def test_the_gutter_the_filter_and_waiting_count_what_is_still_open(passage):
    from kanava.contracts import ReadingWindow
    from kanava.passages import Passages

    s, _, eid = passage

    def counts():
        row = s.reading.window(eid, ReadingWindow(segment_ids=[1]), editable=True)['rows'][0]
        with s.workspace.repo.connection() as db:
            waiting = Passages(s).waiting(eid, db)
        flagged = 1 in {item['segment_id'] for item in s.reading.index(eid, status='ai_findings')['items']}
        return row['findings'], flagged, waiting['first'] == 1

    findings, flagged, waiting = counts()
    assert findings > 0 and flagged and waiting
    first, second = points(s, eid)
    decide(s, eid, first['point_id'], 'keep')
    assert counts() == (1, True, True)
    decide(s, eid, second['point_id'], 'keep')
    assert counts() == (0, False, False)
    decide(s, eid, second['point_id'], 'reopen')
    assert counts() == (1, True, True)
    # A newer review brings its own findings back into the counts.
    decide(s, eid, second['point_id'], 'keep')
    review_fixture(s, eid, 1, findings=FINDINGS)
    assert counts()[0] > 0
