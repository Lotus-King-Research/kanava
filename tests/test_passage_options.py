"""Options, the passage drawer's first tab: the other complete wordings the translator and the reviewer
offer for a passage's accepted wording, one card per wording, taken as a guarded, undoable draft and never as
Ready. See docs/TRANSLATION-WORKFLOW.md#options."""

import json

import pytest
from fastapi.testclient import TestClient

from kanava import agent_cli
from kanava.api import create_app
from kanava.contracts import (
    DraftCommit,
    DraftSave,
    Mark,
    OptionChoice,
    ReadyInput,
    TranslationOption,
    TranslationOutput,
)
from kanava.errors import KanavaError
from kanava.passage_options import TRANSLATOR_LIMIT, carried, offered
from kanava.review_prompt import compact_review_prompt
from kanava.storage import AUDIT_ACTOR, identity
from scripts.serve_test import OPTION_FINDINGS, TRANSLATOR_OPTIONS, review_fixture, seed


@pytest.fixture
def passage(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    s = app.state.services
    p = seed(s, options=True)
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    return app, s, p['editions'][0]['translation_edition_id']


def state(s, eid):
    return s.editor.state(eid, 1)


def take(s, eid, option_id, operation_id=None, sequence=None, revision=None):
    current = state(s, eid)
    return s.editor.take_option(
        eid,
        1,
        OptionChoice(
            operation_id=operation_id or identity(),
            option_id=option_id,
            client_id='test',
            expected_sequence=(current['draft'] or {}).get('sequence', 0) if sequence is None else sequence,
            expected_parent_revision=current['head']['revision'] if revision is None else revision,
        ),
    )


def test_the_translator_offers_each_wording_once_for_the_doubts_it_answers():
    def option(text, *issues):
        return TranslationOption(text=text, issues=list(issues))

    kept = offered(
        [
            option(' Tibetan  text.', 0),  # the translation itself, spaced differently
            option('Tibetan script.', 0),
            option('Tibetan script.', 1),  # the same wording again, for the other doubt
            option('Tibetan writing.', 7),  # a doubt the translation does not have
            option('Tibetan letters.'),  # no doubt at all
            *[option(f'Tibetan {word}.', 1) for word in ('signs', 'marks', 'glyphs', 'runes')],
        ],
        'Tibetan text.',
        2,
    )
    assert [(o.text, o.issues) for o in kept] == [
        ('Tibetan script.', [0, 1]),
        ('Tibetan signs.', [1]),
        ('Tibetan marks.', [1]),
        ('Tibetan glyphs.', [1]),
    ]
    assert len(kept) == TRANSLATOR_LIMIT


def test_the_translator_must_answer_with_options_and_an_answer_retained_before_them_still_reads():
    assert 'options' in TranslationOutput.model_json_schema()['required']
    earlier = TranslationOutput.model_validate(
        {
            'translation_edition_id': 'edition_1',
            'target_language': 'en',
            'target_text': 'Tibetan text.',
            'alignment': [],
            'translation_issues': [],
        }
    )
    assert earlier.options == []


def test_a_translation_keeps_its_options_and_the_reviewer_adds_only_wordings_not_yet_offered(passage):
    _, s, eid = passage
    head = state(s, eid)['head']
    assert [(o['text'], o['issues']) for o in head['translation_options']] == TRANSLATOR_OPTIONS
    assert [(o['text'], o['by']) for o in state(s, eid)['options']] == [
        ('Tibetan script.', 'translator'),
        ('The Tibetan letters.', 'translator'),
    ]
    review = review_fixture(s, eid, 1, findings=OPTION_FINDINGS)
    script, letters, writing = state(s, eid)['options']
    assert [(o['text'], o['by']) for o in (script, letters, writing)] == [
        ('Tibetan script.', 'translator'),
        ('The Tibetan letters.', 'translator'),
        ('Tibetan writing.', 'reviewer'),
    ]
    # Why: the doubts each of the translator's wordings answers, and the finding behind the reviewer's.
    assert [reason['code'] for reason in letters['reasons']] == ['ambiguous_reading', 'other_uncertainty']
    assert writing['reasons'] == [
        {
            'kind': 'finding',
            'index': 0,
            'review_event_id': review['review_event_id'],
            'code': 'word_choice',
            'note': 'The passage names the writing itself.',
        }
    ]
    # A newer review replaces the older one's wordings; the translator's stay.
    review_fixture(s, eid, 1, outcome='pass')
    assert [o['option_id'] for o in state(s, eid)['options']] == [script['option_id'], letters['option_id']]


def test_the_reviewer_is_shown_the_translators_options(passage):
    _, s, eid = passage
    current = state(s, eid)
    with s.workspace.repo.connection() as db:
        policy = s.policies.model_context(s.policies.effective(db, s.workspace.edition(db, eid)))
    prompt = compact_review_prompt(
        s.workspace,
        {
            'instructions': '',
            'request': {'request_id': 'request_1', 'text_version_id': current['head']['text_version_id']},
            'context': {
                'pair': current['head'],
                'target_segment': current['segment'],
                'source_snapshot': current['source_tokens'],
                'policy': policy,
                'editorial_notes': [],
            },
        },
    )
    assert prompt['context']['item']['translator_options'] == [text for text, _ in TRANSLATOR_OPTIONS]
    assert 'never suggest a replacement that would give one of them again' in prompt['instructions']


def test_taking_options_makes_each_the_draft_and_the_accepted_wording_comes_back(passage, person_actor):
    _, s, eid = passage
    review_fixture(s, eid, 1, findings=OPTION_FINDINGS)
    head = state(s, eid)['head']
    script, letters, writing = state(s, eid)['options']
    draft = take(s, eid, letters['option_id'])
    assert (draft['text'], draft['origin']) == ('The Tibetan letters.', 'accepted_suggestion')
    draft = take(s, eid, writing['option_id'])
    assert (draft['text'], draft['sequence']) == ('Tibetan writing.', 2)
    # The options still belong to the same accepted wording, so each can be taken in turn.
    assert state(s, eid)['options'] == [script, letters, writing]
    back = take(s, eid, None)
    assert (back['text'], back['origin'], back['sequence']) == (head['target_text'], 'human', 3)
    assert state(s, eid)['head'] == head


def test_an_option_is_taken_once_and_never_over_newer_work(passage):
    app, s, eid = passage
    script = state(s, eid)['options'][0]
    first = take(s, eid, script['option_id'], operation_id='take-1')
    assert take(s, eid, script['option_id'], operation_id='take-1', sequence=0) == first
    assert state(s, eid)['draft']['sequence'] == 1
    with pytest.raises(KanavaError) as stale:
        take(s, eid, script['option_id'], sequence=0)
    assert (stale.value.code, stale.value.status) == ('DRAFT_CONFLICT', 409)
    with pytest.raises(KanavaError) as moved:
        take(s, eid, script['option_id'], revision=0)
    assert (moved.value.code, moved.value.status) == ('DRAFT_CONFLICT', 409)
    refused = TestClient(app, base_url='http://localhost').post(
        f'/api/editions/{eid}/segments/1/options',
        headers={'X-Kanava-Client': 'test'},
        json=OptionChoice(
            operation_id='unknown',
            option_id='option_' + '0' * 32,
            client_id='test',
            expected_sequence=1,
            expected_parent_revision=1,
        ).model_dump(),
    )
    assert refused.status_code == 409 and refused.json()['code'] == 'OPTION_UNAVAILABLE'
    assert state(s, eid)['draft'] == first


def test_taking_an_option_clears_ready_and_keeps_formatting_on_the_words_it_shares(passage, person_actor):
    _, s, eid = passage
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=identity(),
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Tibetan text.',
            marks=[Mark(start=0, end=7, kind='italic'), Mark(start=8, end=12, kind='bold')],
        ),
    )
    draft = take(s, eid, state(s, eid)['options'][0]['option_id'])
    assert draft['text'] == 'Tibetan script.'
    assert draft['marks'] == [{'start': 0, 'end': 7, 'kind': 'italic', 'href': None}]
    take(s, eid, None)
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), identity())
    assert state(s, eid)['ready']
    take(s, eid, state(s, eid)['options'][1]['option_id'])
    assert not state(s, eid)['ready']


def test_an_agent_takes_options_through_the_cli_and_is_never_taken_for_you(passage, monkeypatch, capsys):
    app, s, eid = passage
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kwargs: TestClient(app, base_url=kwargs['base_url'])
    )
    assert agent_cli.main(['--no-profile', 'passage', eid, '1']) == 0
    letters = json.loads(capsys.readouterr().out)['options'][1]
    arguments = ['--no-profile', 'take-option', eid, '1']
    guards = ['--expected-parent-revision', '1', '--expected-sequence']
    assert agent_cli.main([*arguments, letters['option_id'], '--operation-id', 'cli-1', *guards, '0']) == 0
    draft = json.loads(capsys.readouterr().out)
    assert (draft['text'], draft['origin']) == ('The Tibetan letters.', 'accepted_suggestion')
    assert agent_cli.main([*arguments, 'accepted', '--operation-id', 'cli-2', *guards, '1']) == 0
    back = json.loads(capsys.readouterr().out)
    assert (back['text'], back['origin']) == ('Tibetan text.', 'agent')
    with s.workspace.repo.connection() as db:
        provenance = s.workspace.repo.document(db, draft['provenance_ref'])
    assert (provenance['kind'], provenance['by'], provenance['actor']) == (
        'option_choice',
        'translator',
        'agent',
    )


@pytest.mark.parametrize("by", ["translator", "reviewer"])
def test_committing_a_saved_option_preserves_its_wording_and_origin(passage, by, monkeypatch, capsys):
    app, s, eid = passage
    review_fixture(s, eid, 1, findings=OPTION_FINDINGS)
    original = state(s, eid)['head']
    option = next(option for option in state(s, eid)['options'] if option['by'] == by)
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kwargs: TestClient(app, base_url=kwargs['base_url'])
    )
    assert (
        agent_cli.main(
            [
                '--no-profile',
                'take-option',
                eid,
                '1',
                option['option_id'],
                '--operation-id',
                'take-wording',
                '--expected-parent-revision',
                '1',
                '--expected-sequence',
                '0',
            ]
        )
        == 0
    )
    draft = json.loads(capsys.readouterr().out)
    review_fixture(s, eid, 1, outcome='pass')
    if by == 'reviewer':
        assert option['option_id'] not in {item['option_id'] for item in state(s, eid)['options']}
    assert (
        agent_cli.main(
            [
                '--no-profile',
                'commit',
                eid,
                '1',
                '--operation-id',
                'commit-wording',
                '--expected-parent-revision',
                '1',
                '--expected-sequence',
                str(draft['sequence']),
                '--reason',
                'The selected wording fits the source.',
            ]
        )
        == 0
    )
    committed = json.loads(capsys.readouterr().out)['revision']
    assert (committed['revision'], committed['target_text'], committed['origin']) == (
        2,
        option['text'],
        'accepted_suggestion',
    )
    with s.workspace.repo.connection() as db:
        change = s.workspace.repo.document(db, committed['change_record_ref'])
        lineage = s.workspace.repo.document(db, change['lineage_ref'])
        assert change['lineage_ref'] == draft['provenance_ref']
        assert (lineage['kind'], lineage['offered_for'], lineage['by'], lineage['actor']) == (
            'option_choice',
            original['pair_revision_id'],
            by,
            'agent',
        )
    assert not state(s, eid)['ready']


def test_the_same_wording_keeps_the_translators_options_and_a_new_one_brings_its_own(passage, person_actor):
    _, s, eid = passage
    doubts = [
        {'code': 'ambiguous_reading', 'source_token_ids': [1], 'note': 'First.'},
        {'code': 'other_uncertainty', 'source_token_ids': [1], 'note': 'Second.'},
    ]
    offers = [
        TranslationOption(text='A.', issues=[0]),
        TranslationOption(text='B.', issues=[0, 1]),
        TranslationOption(text='C.', issues=[1]),
    ]
    assert carried(offers, doubts, doubts) == offers
    # Resolving the first doubt withdraws the wording offered only for it.
    assert [(o.text, o.issues) for o in carried(offers, doubts, doubts[1:])] == [('B.', [0]), ('C.', [0])]

    def commit(sequence, reason):
        current = state(s, eid)['head']
        return s.editor.commit(
            eid,
            1,
            DraftCommit(
                operation_id=identity(),
                expected_sequence=sequence,
                expected_parent_revision=current['revision'],
                reason=reason,
            ),
        )

    take(s, eid, None)
    commit(1, 'Accepted as it stands.')
    kept = state(s, eid)
    assert kept['head']['revision'] == 2
    assert [(o['text'], o['issues']) for o in kept['head']['translation_options']] == TRANSLATOR_OPTIONS
    assert [o['text'] for o in kept['options']] == [text for text, _ in TRANSLATOR_OPTIONS]
    head = kept['head']
    sequence = (kept['draft'] or {}).get('sequence', 0)
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=identity(),
            client_id='test',
            expected_sequence=sequence,
            expected_parent_revision=2,
            text='Tibetan writing.',
            source_token_snapshot_id=head['source_token_snapshot_id'],
        ),
    )
    commit(sequence + 1, 'New wording.')
    after = state(s, eid)
    assert after['head']['revision'] == 3 and 'translation_options' not in after['head']
    assert after['options'] == []


def test_without_a_person_an_option_is_still_attributed_to_whoever_takes_it(passage):
    _, s, eid = passage
    token = AUDIT_ACTOR.set('agent')
    try:
        back = take(s, eid, None)
    finally:
        AUDIT_ACTOR.reset(token)
    assert back['origin'] == 'agent'
