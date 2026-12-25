"""Splitting and merging passages where they are read, and undoing either (passage_changes.py)."""

import json

import pytest
from fastapi.testclient import TestClient
from test_carry_forward import ai_review
from test_research_memory import ResearchCli

from kanava import agent_cli
from kanava.api import create_app
from kanava.contracts import (
    ProjectCreate,
    ResearchInput,
    ReviewFinding,
    SegmentProposal,
    SourceDraftOpen,
    SourceDraftSave,
    SourcePassageEdit,
    Span,
)
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.passage_changes import cut
from kanava.pipeline import Pipeline

TIBETAN = ['བོད་ཡིག།', 'ཆོས་ཉིད། སེམས་ཉིད།', 'རང་བཞིན།', 'ཡེ་ཤེས།', 'བདེ་བ།']
ENGLISH = ['Tibetan letters.', 'Reality itself. Mind itself.', 'Nature.', 'Wisdom.', 'Bliss.']
# The second passage, where the second sentence begins.
PLACE = len('ཆོས་ཉིད། ')


class Book:
    """A small translated text, used the way the app uses it."""

    def __init__(self, client, services):
        self.client, self.s, self.count = client, services, 0
        project = services.projects.create(
            ProjectCreate(text='\n\n'.join(TIBETAN), auto_process=False), 'import'
        )
        self.project_id = project['project']['project_id']
        (edition,) = project['editions']
        self.edition = edition['translation_edition_id']
        with services.workspace.repo.transaction() as db:
            provenance = services.workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'fixture'})
        services.projects.segment(
            edition['text_version_id'],
            [
                SegmentProposal(
                    text=text,
                    type='verse',
                    formatting='body',
                    list_item_id=None,
                    boundary_uncertain=False,
                    boundary_reason=None,
                )
                for text in TIBETAN
            ],
            provenance,
        )
        for number, text in enumerate(ENGLISH, 1):
            self.write(number, text)
            self.accept(number)

    def operation(self):
        self.count += 1
        return f'operation-{self.count}'

    def get(self, path, edition=None):
        answer = self.client.get(f'/api/editions/{edition or self.edition}/{path}')
        assert answer.status_code == 200, answer.text
        return answer.json()

    def post(self, path, body, status=200, edition=None, **headers):
        answer = self.client.post(
            f'/api/editions/{edition or self.edition}/{path}', json=body, headers=headers
        )
        assert answer.status_code == status, answer.text
        return answer.json()

    def passage(self, number, edition=None):
        return self.get(f'segments/{number}', edition)

    def write(self, number, text, status=200, edition=None):
        state = self.passage(number, edition)
        answer = self.client.put(
            f'/api/editions/{edition or self.edition}/segments/{number}/draft',
            json={
                'operation_id': self.operation(),
                'client_id': 'test',
                'expected_sequence': state['draft']['sequence'] if state['draft'] else 0,
                'expected_parent_revision': state['head']['revision'] if state['head'] else 0,
                'text': text,
            },
        )
        assert answer.status_code == status, answer.text
        return answer.json()

    def accept(self, number):
        state = self.passage(number)
        return self.post(
            f'segments/{number}/commit',
            {
                'operation_id': self.operation(),
                'expected_sequence': state['draft']['sequence'],
                'expected_parent_revision': state['head']['revision'] if state['head'] else 0,
                'reason': 'Fixture wording',
            },
        )

    def ready(self, number, ready=True):
        return self.post(
            f'segments/{number}/ready',
            {
                'revision': self.passage(number)['head']['revision'],
                'ready': ready,
                'acknowledge_findings': True,
            },
            **{'X-Operation-Id': self.operation()},
        )

    def go_on(self, result):
        self.edition = result['translation_edition_id']
        return result

    def split(self, number, offset, status=200):
        body = {'operation_id': self.operation(), 'segment_id': number, 'offset': offset}
        result = self.post('segments/split', body, status)
        return self.go_on(result) if status == 200 else result

    def merge(self, *numbers, status=200):
        body = {'operation_id': self.operation(), 'segment_ids': numbers}
        result = self.post('segments/merge', body, status)
        return self.go_on(result) if status == 200 else result

    def undo(self, status=200):
        result = self.post('segments/undo', {'operation_id': self.operation()}, status)
        return self.go_on(result) if status == 200 else result

    def note(self, note_id, number, status=200, **place):
        """A note on a passage, or on a place in it."""
        version = self.passage(number)['segment']['text_version_id']
        note = {'type': 'editorial', 'body': 'A remark.', 'segment_id': number, **place}
        note |= {'text_version_id': version, 'translation_edition_id': self.edition}
        answer = self.client.put(
            f'/api/projects/{self.project_id}/annotations/{note_id}',
            json={'operation_id': self.operation(), 'expected_revision': 0, 'annotation': note},
        )
        assert answer.status_code == status, answer.text
        return answer.json()

    def notes(self):
        """Where each note is."""
        rows = self.client.get(f'/api/projects/{self.project_id}/annotations').json()
        return {row['annotation_id']: (row['segment_id'], row['start'], row['anchor_text']) for row in rows}

    def project(self):
        return self.client.get(f'/api/projects/{self.project_id}').json()

    def source(self):
        project = self.project()
        chosen = project['project']['selected_source_edition_id']
        return next(s for s in project['source_editions'] if s['source_edition_id'] == chosen)

    def tibetan(self):
        rows = self.get('segments')['rows']
        return [row['segment']['source_text'] for row in rows]

    def english(self):
        rows = self.get('segments')['rows']
        return [
            row['draft']['text'] if row['draft'] else row['head'] and row['head']['target_text']
            for row in rows
        ]


@pytest.fixture
def book(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver', '127.0.0.1'])
    with TestClient(app, headers={'X-Kanava-Client': 'test'}) as client:
        yield Book(client, app.state.services)


def seen(book, number, edition=None):
    """What a person finds at a passage: everything but the names the records have."""
    state = book.passage(number, edition)
    item = book.get('reading-index', edition)['items'][number - 1]
    return {
        'tibetan': state['segment']['source_text'],
        'layout': (state['segment']['type'], state['formatting']),
        'accepted': state['head'] and (state['head']['revision'], state['head']['target_text']),
        'draft': state['draft']
        and (state['draft']['sequence'], state['draft']['text'], state['draft']['marks']),
        'ready': (state['ready'], state['ready_at'], item['statuses']),
        'reviews': [(r['outcome'], r['reviewer_kind'], r['created_at']) for r in state['reviews']],
        'points': [[v['note'] for v in p['voices']] for p in state['points']],
        'answers': [p['decision'] and p['decision']['outcome'] for p in state['points']],
        'suggestions': [(p['old_text'], p['new_text'], p['state']) for p in state['proposals']],
        'review': state['review_request'],
        'outdated': state['policy'] and state['policy']['outdated'],
        'history': [
            (v['version'], v['kind'], v['text'], v['author'], v['saved_by'], v['activity'], v['timestamp'])
            for v in book.get(f'segments/{number}/versions', edition)['items']
        ],
        'revisions': [
            (r['revision'], r['target_text']) for r in book.get(f'segments/{number}/history', edition)
        ],
    }


def finished(book):
    """A text someone is in the middle of: reviewed, partly Ready, with a point answered and a draft open."""
    finding = ReviewFinding(
        code='meaning',
        note='Say it more plainly.',
        source_token_ids=[],
        target_spans=[Span(start=0, end=6)],
        suggestion=None,
    )
    ai_review(book.s, book.edition, 4, [finding])
    ai_review(book.s, book.edition, 3)
    ai_review(book.s, book.edition, 5)
    for number in (1, 2, 3):
        book.ready(number)
    book.write(5, 'Great bliss.')


def test_a_split_divides_a_passage_and_leaves_every_other_as_it_was(book):
    finished(book)
    before = [seen(book, number) for number in range(1, 6)]
    result = book.split(2, PLACE)
    assert (result['kind'], result['segment_id'], result['segment_ids']) == ('split', 2, [2, 3])
    assert book.tibetan() == ['བོད་ཡིག།', 'ཆོས་ཉིད།', 'སེམས་ཉིད།', 'རང་བཞིན།', 'ཡེ་ཤེས།', 'བདེ་བ།']
    assert [seen(book, number) for number in (1, 4, 5, 6)] == [before[0], *before[2:]]
    # Its English is divided where the Tibetan is, as a draft of each part.
    for number, text in ((2, 'Reality itself.'), (3, 'Mind itself.')):
        part = book.passage(number)
        assert (part['head'], part['draft']['text'], part['ready']) == (None, text, False)
    source, versions = book.source(), book.s.workspace
    with versions.repo.connection() as db:
        assert versions.version(db, source['active_text_version_id']).source_text == '\n\n'.join(TIBETAN)


def test_a_merge_joins_passages_and_leaves_every_other_as_it_was(book):
    finished(book)
    before = [seen(book, number) for number in range(1, 6)]
    result = book.merge(4, 3)
    assert (result['kind'], result['segment_id'], result['earlier_segment_ids']) == ('merge', 3, [3, 4])
    assert book.tibetan() == [*TIBETAN[:2], 'རང་བཞིན།\n\nཡེ་ཤེས།', TIBETAN[4]]
    assert [seen(book, number) for number in (1, 2, 4)] == [before[0], before[1], before[4]]
    joined = book.passage(3)
    assert (joined['head'], joined['draft']['text'], joined['ready']) == (None, 'Nature. Wisdom.', False)
    assert joined['points'] == []


@pytest.mark.parametrize('change', ['split', 'merge'])
def test_undo_brings_every_passage_back_as_it_was(book, change):
    finished(book)
    point = book.passage(4)['points'][0]['point_id']
    book.post(f'segments/4/points/{point}', {'operation_id': book.operation(), 'outcome': 'keep'})
    before = [seen(book, number) for number in range(1, 6)]
    assert before[3]['answers'] == ['keep']
    if change == 'split':
        book.split(2, PLACE)
    else:
        book.merge(2, 3, 4)
    assert book.project()['passage_change']['kind'] == change
    result = book.undo()
    assert (result['kind'], result['undid']) == ('undo', change)
    assert [seen(book, number) for number in range(1, 6)] == before
    assert 'passage_change' not in book.project()
    assert book.undo(status=409)['code'] == 'NOTHING_TO_UNDO'


def test_undo_keeps_the_work_done_since(book):
    finished(book)
    book.split(2, PLACE)
    book.write(1, 'The Tibetan script.')
    book.accept(1)
    book.ready(1)
    book.write(3, 'The mind itself.')
    since = seen(book, 1)
    book.undo()
    assert seen(book, 1) == since
    # What was written in a part since is the passage's draft; its accepted wording is there as it was.
    whole = book.passage(2)
    assert whole['head']['target_text'] == ENGLISH[1]
    assert whole['draft']['text'] == 'Reality itself. The mind itself.'
    assert book.english()[2:] == [ENGLISH[2], ENGLISH[3], 'Great bliss.']


def test_changes_are_taken_back_one_after_another(book):
    finished(book)
    before = [seen(book, number) for number in range(1, 6)]
    book.split(2, PLACE)
    book.merge(3, 4)
    after_merge = [seen(book, number) for number in range(1, 6)]
    book.merge(1, 2)
    book.undo()
    assert [seen(book, number) for number in range(1, 6)] == after_merge
    # An undo can be followed by another change, and that one is taken back first.
    book.merge(4, 5)
    for kind in ('merge', 'merge', 'split'):
        assert book.project()['passage_change']['kind'] == kind
        book.undo()
    assert [seen(book, number) for number in range(1, 6)] == before
    assert book.undo(status=409)['code'] == 'NOTHING_TO_UNDO'


def test_a_change_asked_for_twice_is_made_once(book):
    first = book.edition
    body = {'operation_id': 'once', 'segment_id': 2, 'offset': PLACE}
    result = book.post('segments/split', body)
    assert book.post('segments/split', body, edition=first) == result
    book.go_on(result)
    assert len(book.tibetan()) == 6
    late = {'operation_id': 'late', 'segment_id': 4, 'offset': 4}
    refused = book.post('segments/split', late, 409, edition=first)
    assert refused['code'] == 'EDITION_CONTINUED'


def test_where_a_passage_can_be_divided():
    text = 'ཆོས་ཉིད། སེམས་ཉིད།'
    # The sign that closes the first part stays with it, wherever around it the place is.
    ends = [len('ཆོས་ཉིད'), len('ཆོས་ཉིད།'), len('ཆོས་ཉིད། ')]
    assert {cut(text, offset) for offset in ends} == {(len('ཆོས་ཉིད།'), PLACE)}
    assert cut(text, len('ཆོས')) == (len('ཆོས་'), len('ཆོས་'))
    assert cut('ཨོཾ༔ ༄༅།། ཆོས།', 4) == (4, 5)
    for offset, reason in (
        (1, 'between two letters'),
        (len(text), 'both sides'),
        (len(text) + 9, 'both sides'),
    ):
        with pytest.raises(KanavaError, match=reason):
            cut(text, offset)


def test_what_cannot_be_split_or_merged(book):
    assert book.split(9, 3, status=404)['code'] == 'PASSAGE_NOT_FOUND'
    assert book.split(1, 1, status=422)['code'] == 'PARTITION_INVALID'
    for numbers in ([1, 3], [2, 2], [5, 6]):
        assert book.merge(*numbers, status=422)['code'] == 'PARTITION_INVALID'
    assert book.tibetan() == TIBETAN


def open_edit_source(book):
    source = book.source()
    return book.s.source_editing.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id=book.operation(), base_text_version_id=source['active_text_version_id']),
    )


def test_edit_source_left_open_holds_nothing_back_until_it_has_changes(book):
    draft = open_edit_source(book)
    book.split(2, PLACE)
    assert book.s.source_editing.get(draft['source_draft_id'])['state'] == 'abandoned'
    draft = open_edit_source(book)
    book.s.source_editing.save(
        draft['source_draft_id'],
        SourceDraftSave(
            operation_id=book.operation(),
            expected_revision=draft['entity_version'],
            client_id='test',
            passages=[SourcePassageEdit(segment_id=1, text='བོད་སྐད།')],
        ),
    )
    refused = book.merge(1, 2, status=409)
    assert refused['code'] == 'DRAFT_CONFLICT' and 'Edit source has changes' in refused['message']


def test_nothing_more_is_written_to_an_edition_left_behind(book):
    finished(book)
    earlier, revision = book.edition, book.passage(4)['head']['revision']
    book.split(2, PLACE)
    assert book.write(4, 'Late.', 409, edition=earlier)['code'] == 'EDITION_CONTINUED'
    late = {'revision': revision, 'ready': True, 'acknowledge_findings': True}
    answer = book.post('segments/4/ready', late, 409, edition=earlier, **{'X-Operation-Id': 'late-ready'})
    assert answer['code'] == 'EDITION_CONTINUED'
    # A window still there finds where its passage is now, and its place in the Tibetan.
    now = book.get('successor?segment_id=4&offset=3', earlier)
    assert (now['translation_edition_id'], now['segment_id'], now['offset']) == (book.edition, 5, 3)
    assert now['same'] is True
    divided = book.get(f'successor?segment_id=2&offset={PLACE + 2}', earlier)
    assert (divided['segment_id'], divided['offset'], divided['same']) == (3, 2, False)
    # Each step on the way says which numbers became which, so the window can move what it holds.
    book.merge(4, 5)
    book.undo()
    steps = book.get('successor?segment_id=4', earlier)['changes']
    assert steps == [
        {'kind': 'split', 'before': [2], 'after': [2, 3]},
        {'kind': 'merge', 'before': [4, 5], 'after': [4]},
        {'kind': 'undo', 'before': [4], 'after': [4, 5]},
    ]


def test_history_says_what_a_passage_was_split_or_merged_from(book):
    book.write(4, 'Great wisdom. Great bliss.')
    book.merge(4, 5)
    newest = book.get('segments/4/versions')['items'][0]
    assert (newest['activity'], newest['saved_by']) == ('Merged from passages 4–5', 'reviewer')
    book.split(4, len(book.passage(4)['segment']['source_text']) // 2)
    assert book.get('segments/4/versions')['items'][0]['activity'] == 'Split from passage 4'
    assert book.get('segments/5/versions')['items'][0]['activity'] == 'Split from passage 4'


def test_an_edition_left_behind_is_listed_nowhere(book):
    book.split(2, PLACE)
    project = book.project()
    assert [e['translation_edition_id'] for e in project['editions']] == [book.edition]
    found = book.s.project_search.search(book.project_id, 'Wisdom')['entries']
    assert [(hit['translation_edition_id'], hit['segment_id']) for hit in found] == [(book.edition, 5)]
    tibetan = book.s.project_search.search(book.project_id, 'ཡེ་ཤེས', scope='source')['entries']
    assert [hit['segment_id'] for hit in tibetan] == [5]
    remembered = book.s.memory.search('Wisdom', language='en')['entries']
    assert {(entry['translation_edition_id'], entry['segment_id']) for entry in remembered} == {
        (book.edition, 5)
    }
    book.undo()
    found = book.s.project_search.search(book.project_id, 'Wisdom')['entries']
    assert [(hit['translation_edition_id'], hit['segment_id']) for hit in found] == [(book.edition, 4)]


def ask(book, number, during=None):
    """Research asked about a passage's English, and answered with a suggestion."""
    state = book.passage(number)
    text = state['draft']['text']
    prepared = book.s.research.prepare(
        book.project_id,
        ResearchInput(
            operation_id=book.operation(),
            action='suggest_translation',
            translation_edition_id=book.edition,
            segment_id=number,
            side='target',
            start=0,
            end=len(text),
            selected_text=text,
            base_text_sha256=digest(text),
            expected_revision=state['head']['revision'],
            expected_draft_sequence=state['draft']['sequence'],
        ),
    )
    with book.s.workspace.repo.transaction() as db:
        # Only the research runs.
        db.execute("UPDATE jobs SET state='paused' WHERE kind!='research' AND state='queued'")
    cli = ResearchCli(book.s)
    cli.during = during
    pipeline = Pipeline(book.s, cli)
    pipeline.run_next()
    assert pipeline.detail(prepared['job_id'])['run']['state'] == 'completed'
    (asked,) = book.s.research.list(book.project_id)
    return asked


def test_a_suggestion_goes_with_its_passage(book):
    ask(book, 4)
    suggested = seen(book, 4)
    assert suggested['suggestions'] == [('Wisdom.', 'Written Tibetan.', 'pending')]
    book.split(2, PLACE)
    assert seen(book, 5) == suggested
    (proposal,) = book.passage(5)['proposals']
    decision = {'operation_id': book.operation(), 'client_id': 'test', 'decision': 'accept'}
    body = decision | {'proposal_ids': [proposal['proposal_id']]}
    assert book.client.post('/api/proposals/decide', json=body).status_code == 200
    assert book.english()[4] == 'Written Tibetan.'


def test_research_that_answers_late_comes_to_where_its_passage_is(book):
    asked = ask(book, 4, during=lambda: book.split(2, PLACE))
    assert (asked['translation_edition_id'], asked['segment_id']) == (book.edition, 5)
    assert seen(book, 5)['suggestions'] == [('Wisdom.', 'Written Tibetan.', 'pending')]
    detail = book.s.research.detail(asked['result_id'])
    assert [(p['segment_id'], p['state']) for p in detail['proposals']] == [(5, 'pending')]


def test_a_suggestion_for_a_passage_split_meanwhile_stays_with_its_answer(book):
    asked = ask(book, 2, during=lambda: book.split(2, PLACE))
    assert [seen(book, number)['suggestions'] for number in (2, 3)] == [[], []]
    (proposal,) = book.s.research.detail(asked['result_id'])['proposals']
    assert proposal['state'] == 'superseded'


def test_a_note_from_a_window_that_is_behind_goes_to_where_its_passage_is(book):
    behind = book.passage(4)['segment']['text_version_id'], book.edition
    book.split(2, PLACE)
    note = {'type': 'editorial', 'body': 'Late.', 'text_version_id': behind[0], 'segment_id': 4}
    note |= {'translation_edition_id': behind[1], 'start': 0, 'end': 3, 'anchor_text': 'ཡེ་'}
    answer = book.client.put(
        f'/api/projects/{book.project_id}/annotations/late',
        json={'operation_id': book.operation(), 'expected_revision': 0, 'annotation': note},
    )
    assert answer.status_code == 200, answer.text
    assert book.notes() == {'late': (5, 0, 'ཡེ་')}


def test_notes_go_with_their_place_and_come_back(book):
    book.note('on-the-second-sentence', 2, start=PLACE, end=PLACE + 5, anchor_text='སེམས་')
    book.note('on-another-passage', 4, start=0, end=3, anchor_text='ཡེ་')
    book.note('on-a-whole-passage', 3)
    before = book.notes()
    book.split(2, PLACE)
    assert book.notes() == {
        'on-the-second-sentence': (3, 0, 'སེམས་'),
        'on-another-passage': (5, 0, 'ཡེ་'),
        'on-a-whole-passage': (4, None, ''),
    }
    book.undo()
    assert book.notes() == before
    book.merge(2, 3)
    assert book.notes()['on-the-second-sentence'] == (2, PLACE, 'སེམས་')
    assert book.notes()['on-another-passage'] == (3, 0, 'ཡེ་')
    book.undo()
    assert book.notes() == before


def test_the_cli_splits_merges_and_undoes(book, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kw: TestClient(book.client.app, base_url=kw['base_url'])
    )

    def run(command, body):
        path = tmp_path / f'{command}.json'
        path.write_text(json.dumps({'operation_id': f'cli-{command}-operation', **body}))
        assert agent_cli.main(['--no-profile', command, book.edition, '--input', str(path)]) == 0
        result = json.loads(capsys.readouterr().out)
        book.edition = result['translation_edition_id']
        return result['segment_ids']

    assert run('split-passage', {'segment_id': 2, 'offset': PLACE}) == [2, 3]
    assert run('merge-passages', {'segment_ids': [4, 5]}) == [4]
    assert run('undo-passage-change', {}) == [4, 5]
