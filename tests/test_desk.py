"""The bar's status and the Library desk: processing, per-edition progress, titles and last change."""

import json

import pytest
from fastapi.testclient import TestClient

from kanava import desk
from kanava.api import Services, create_app
from kanava.contracts import (
    DraftSave,
    GlossaryEntry,
    Guidelines,
    PolicyInput,
    ReadingPositionSave,
    ReadingWindow,
    ReadyInput,
)
from kanava.errors import KanavaError
from kanava.passages import Passages
from scripts.serve_test import rhythm, seed


@pytest.fixture
def library(tmp_path):
    services = Services(tmp_path / 'library')
    return services, seed(services)


def edition(summary, purpose):
    return next(item for item in summary['editions'] if item['purpose'] == purpose)


@pytest.mark.parametrize('view', ['editor', 'reader'])
def test_opening_index_uses_the_same_position_and_passages(library, view):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    source = project['source_edition']['active_text_version_id']
    s.reading.save_position(
        eid,
        ReadingPositionSave(expected_version=0, position={'text_version_id': source, 'segment_id': 3}),
        view,
    )

    for recovered, ids in ((None, [3, 4]), (2, [2, 3, 4])):
        index, state, first = s.reading.opening(eid, '', 'all', 'all', view, recovered)
        assert index == s.reading.index(eid)
        assert state == s.reading.position(eid, view)
        assert state['position']['segment_id'] == 3
        assert first == s.reading.window(eid, ReadingWindow(segment_ids=ids), editable=view == 'editor')


def test_phonetic_exceptions_are_read_once_per_window_and_refreshed_on_the_next(library, monkeypatch):
    s, project = library
    eid = project['editions'][0]['translation_edition_id']
    source = project['source_edition']['source_edition_id']
    request = ReadingWindow(segment_ids=[1, 2])
    for sid in request.segment_ids:
        s.phonetics.generate(source, sid)
    exceptions = s.phonetics.exceptions
    calls = []

    def observe(*args):
        calls.append(1)
        return exceptions(*args)

    monkeypatch.setattr(s.phonetics, 'exceptions', observe)
    first = s.reading.window(eid, request, editable=True)
    assert calls == [1]
    assert s.reading.window(eid, request)['units'] == first['units']
    assert calls == [1, 1]


def test_reading_window_checks_current_policy_once_when_it_has_ready_marks(
    library, monkeypatch, person_actor
):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    request = ReadingWindow(segment_ids=[1, 2])
    effective = s.policies.effective
    calls = []

    def observe(*args, **kwargs):
        calls.append(1)
        return effective(*args, **kwargs)

    monkeypatch.setattr(s.policies, 'effective', observe)
    assert not any(unit.ready for unit in s.reading.window(eid, request)['units'])
    assert not calls

    for sid in request.segment_ids:
        s.editor.ready(eid, sid, ReadyInput(revision=1, acknowledge_findings=True), f'window-ready-{sid}')
    calls.clear()
    assert all(unit.ready for unit in s.reading.window(eid, request)['units'])
    assert calls == [1]

    s.policies.save(
        'policy_window',
        PolicyInput(
            name='Window policy',
            scope='project',
            scope_id=pid,
            guidelines=Guidelines(style='Use short sentences.'),
            # A term of every passage's Tibetan: reworded guidelines alone leave Ready marks as they are.
            entries=[GlossaryEntry(entry_id='term', headword='བོད་', preferred='Tibet')],
        ),
        'window-policy',
    )
    calls.clear()
    units = s.reading.window(eid, request)['units']
    assert all(not unit.ready and 'POLICY_OUTDATED' in {d.code for d in unit.diagnostics} for unit in units)
    assert calls == [1]


def test_status_reports_progress_per_edition_and_the_waiting_pipeline(library):
    s, project = library
    pid = project['project']['project_id']
    summary = desk.status(s, pid)
    assert [item['purpose'] for item in summary['editions']] == ['readable', 'close']
    readable = edition(summary, 'readable')
    assert (readable['total'], readable['accepted'], readable['ready']) == (4, 4, 0)
    assert readable['last_edited_at']
    # The seeded project's pipeline job waits for a worker, and no worker runs here.
    assert summary['processing']['state'] == 'queued'
    assert summary['processing']['counts']['queued'] == 1
    assert summary['processing']['worker_running'] is False
    assert summary['english_title'] is None


def test_ready_counts_follow_the_current_accepted_version(library, person_actor):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'desk-ready-1')
    s.editor.ready(eid, 2, ReadyInput(revision=1, acknowledge_findings=True), 'desk-ready-2')
    assert edition(desk.status(s, pid), 'readable')['ready'] == 2
    # Changing the text withdraws Ready from that passage.
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='desk-edit',
            client_id='desk-test',
            expected_sequence=0,
            expected_parent_revision=1,
            text='A changed translation.',
        ),
    )
    after = edition(desk.status(s, pid), 'readable')
    assert after['ready'] == 1
    assert after['last_edited_at'] >= edition(desk.status(s, pid), 'close')['last_edited_at']


def test_every_progress_surface_withholds_ready_after_an_instruction_change(library, person_actor):
    """The bar, the Library and the Continue card count Ready as the editor does (#119)."""
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'policy-ready')
    assert edition(desk.status(s, pid), 'readable')['ready'] == 1
    house = PolicyInput(
        name='House style',
        scope='project',
        scope_id=pid,
        expected_revision=0,
        guidelines=Guidelines(style='Prefer plain words.'),
    )
    s.policies.save('policy_house', house, 'policy-house')
    # Reworded guidelines leave the Ready mark as it is, on every surface.
    assert s.editor.state(eid, 1)['ready'] and not s.editor.state(eid, 1)['needs_policy_review']
    assert s.reading.index(eid)['counts']['ready'] == 1
    assert edition(desk.status(s, pid), 'readable')['ready'] == 1
    assert edition(desk.desk(s, [pid])['projects'][pid], 'readable')['ready'] == 1
    s.policies.save(
        'policy_house',
        house.model_copy(
            update={
                'expected_revision': 1,
                'entries': [GlossaryEntry(entry_id='term', headword='བོད་', preferred='Tibet')],
            }
        ),
        'policy-house-term',
    )
    # The editor withholds Ready from a passage whose own glossary terms changed after marking.
    assert s.editor.state(eid, 1)['needs_policy_review'] and not s.editor.state(eid, 1)['ready']
    assert s.reading.index(eid)['counts']['ready'] == 0
    assert edition(desk.status(s, pid), 'readable')['ready'] == 0
    assert edition(desk.desk(s, [pid])['projects'][pid], 'readable')['ready'] == 0
    assert edition(desk.place(s, pid), 'readable')['ready'] == 0
    assert edition(desk.desk(s, [pid], overview=True)['projects'][pid], 'readable')['ready'] == 0


def test_a_glossary_change_withholds_ready_only_where_its_terms_occur(tmp_path, person_actor):
    s = Services(tmp_path / 'library')
    project = rhythm(s)
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    for segment_id in (2, 3):
        s.editor.ready(
            eid, segment_id, ReadyInput(revision=1, acknowledge_findings=True), f'term-ready-{segment_id}'
        )
    assert edition(desk.status(s, pid), 'readable')['ready'] == 2
    # A term that occurs only in passage 2 leaves passage 3's Ready standing.
    s.policies.save(
        'policy_terms',
        PolicyInput(
            name='Terms',
            scope='project',
            scope_id=pid,
            expected_revision=0,
            entries=[GlossaryEntry(entry_id='term-1', headword='སྐྱེ་མེད', preferred='unborn', language='en')],
        ),
        'policy-terms',
    )
    assert [s.editor.state(eid, segment_id)['ready'] for segment_id in (2, 3)] == [False, True]
    assert s.reading.index(eid)['counts']['ready'] == 1
    assert edition(desk.status(s, pid), 'readable')['ready'] == 1
    assert edition(desk.desk(s, [pid])['projects'][pid], 'readable')['ready'] == 1


def test_ready_progress_follows_a_shared_collection_selection_both_ways(library, person_actor):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    s.policies.save(
        'policy_shared',
        PolicyInput(
            name='Shared style',
            scope='global',
            expected_revision=0,
            selected_only=True,
            guidelines=Guidelines(style='Keep honorifics.'),
            entries=[GlossaryEntry(entry_id='term', headword='བོད་', preferred='Tibet')],
        ),
        'policy-shared',
    )
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'shared-ready')
    assert edition(desk.status(s, pid), 'readable')['ready'] == 1
    selected = s.policies.select_shared(pid, ['policy_shared'], 0, 'select-shared')
    assert (s.reading.index(eid)['counts']['ready'], edition(desk.status(s, pid), 'readable')['ready']) == (
        0,
        0,
    )
    s.policies.select_shared(pid, [], selected['selection_version'], 'deselect-shared')
    assert (s.reading.index(eid)['counts']['ready'], edition(desk.status(s, pid), 'readable')['ready']) == (
        1,
        1,
    )


def test_policy_inputs_change_with_every_stored_input_of_the_effective_policy(library):
    """Ready progress reuses a policy comparison only while nothing the effective policy reads has changed."""
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    r = s.workspace.repo

    def inputs():
        with r.connection() as db:
            return s.policies.inputs(db, s.workspace.edition(db, eid))

    seen = [inputs()]
    assert inputs() == seen[0]
    for scope, key, values in (
        (pid, 'shared_policies', ([], ['policy_none'])),
        (pid, 'glossary_selection', ({'collection_id': None}, {'collection_id': 'policy_none'})),
        (pid, 'reference_dictionaries', ({'sources': []}, {'sources': ['first']})),
        ('global', 'reference_dictionaries', ({'sources': []}, {'sources': ['first']})),
    ):
        # Creating a selection and updating it each give new inputs.
        for version, value in enumerate(values):
            with r.transaction() as db:
                r.save_setting(db, scope, key, value, version)
            seen.append(inputs())
    s.policies.save(
        'policy_inputs',
        PolicyInput(name='Inputs', scope='project', scope_id=pid, expected_revision=0),
        'policy-inputs',
    )
    seen.append(inputs())
    s.policies.save(
        'policy_inputs',
        PolicyInput(
            name='Inputs',
            scope='project',
            scope_id=pid,
            expected_revision=1,
            guidelines=Guidelines(style='Short sentences.'),
        ),
        'policy-inputs-2',
    )
    seen.append(inputs())
    assert len(set(seen)) == len(seen)
    # Another text's own collections cannot apply here.
    other = seed(s, 'Another text', 'another-import')['project']['project_id']
    s.policies.save(
        'policy_other',
        PolicyInput(
            name='Other',
            scope='project',
            scope_id=other,
            expected_revision=0,
            guidelines=Guidelines(style='Long sentences.'),
        ),
        'policy-other',
    )
    assert inputs() == seen[-1]


def test_a_warm_poll_reuses_each_passages_verdict_after_a_large_glossary_change(
    tmp_path, monkeypatch, person_actor
):
    """After a glossary loses many terms, only the first poll compares them with the approved passages."""
    from kanava import passages

    s = Services(tmp_path / 'library')
    project = rhythm(s)
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    terms = [
        GlossaryEntry(entry_id=f'term-{i}', headword=f'ཀཀ{i}', preferred=f'word {i}') for i in range(2000)
    ]
    s.policies.save(
        'policy_big',
        PolicyInput(name='Big', scope='project', scope_id=pid, expected_revision=0, entries=terms),
        'big-1',
    )
    for segment_id in (2, 3, 4):
        s.editor.ready(
            eid, segment_id, ReadyInput(revision=1, acknowledge_findings=True), f'big-ready-{segment_id}'
        )
    s.policies.save(
        'policy_big',
        PolicyInput(name='Big', scope='project', scope_id=pid, expected_revision=1, entries=terms[:1]),
        'big-2',
    )
    calls, verdicts = [], []
    original_delta, original_changed = passages.policy_delta, passages.changed_for
    monkeypatch.setattr(
        passages, 'policy_delta', lambda before, after: calls.append(1) or original_delta(before, after)
    )
    monkeypatch.setattr(
        passages, 'changed_for', lambda delta, source: verdicts.append(1) or original_changed(delta, source)
    )
    assert edition(desk.status(s, pid), 'readable')['ready'] == 3
    assert (len(calls), len(verdicts)) == (1, 3)
    # A warm poll compares nothing again: each Ready passage's verdict is kept, not only the glossary change.
    assert edition(desk.status(s, pid), 'readable')['ready'] == 3
    assert (len(calls), len(verdicts)) == (1, 3)
    # A full cache evicts its oldest inputs without disturbing the answer. The other text has a Ready mark, so
    # its poll inserts an entry of its own, which evicts this text's: the next poll here compares its passages
    # again.
    monkeypatch.setattr(passages, 'CURRENT_POLICY_LIMIT', 1)
    other = seed(s, 'Another text', 'another-big')['project']['project_id']
    other_edition = edition(desk.status(s, other), 'readable')['translation_edition_id']
    s.editor.ready(other_edition, 1, ReadyInput(revision=1, acknowledge_findings=True), 'other-ready')
    assert edition(desk.status(s, other), 'readable')['ready'] == 1
    assert edition(desk.status(s, pid), 'readable')['ready'] == 3
    assert len(passages.CURRENT_POLICY) == 1 and len(verdicts) == 6


def test_a_passage_scan_never_crowds_out_the_ready_verdicts(tmp_path, monkeypatch, person_actor):
    (
        """A reading-index scan fills the verdict cache with every draft and accepted passage; the Ready """
        "marks keep their\n"
        "own, so status polls compare nothing again. Even a verdict that does not fit never reloads the "
        "policies (#226)."
    )
    from kanava import passages

    s = Services(tmp_path / 'library')
    project = rhythm(s)
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    with s.workspace.repo.connection() as db:
        accepted = [sid for sid in range(1, 23) if s.workspace.head(db, eid, sid)]
    terms = [
        GlossaryEntry(entry_id=f'term-{i}', headword=f'ཀཀ{i}', preferred=f'word {i}') for i in range(200)
    ]
    s.policies.save(
        'policy_scan',
        PolicyInput(name='Scan', scope='project', scope_id=pid, expected_revision=0, entries=terms),
        'scan-1',
    )
    for segment_id in accepted[-3:]:
        s.editor.ready(
            eid, segment_id, ReadyInput(revision=1, acknowledge_findings=True), f'scan-ready-{segment_id}'
        )
    s.policies.save(
        'policy_scan',
        PolicyInput(name='Scan', scope='project', scope_id=pid, expected_revision=1, entries=terms[:1]),
        'scan-2',
    )
    # The scan meets the passages before the Ready ones and fills every verdict slot with theirs.
    monkeypatch.setattr(passages, 'VERDICT_LIMIT', len(accepted) - 3)
    s.reading.index(eid)
    calls, verdicts = [], []
    original_delta, original_changed = passages.policy_delta, passages.changed_for
    monkeypatch.setattr(
        passages, 'policy_delta', lambda before, after: calls.append(1) or original_delta(before, after)
    )
    monkeypatch.setattr(
        passages, 'changed_for', lambda delta, source: verdicts.append(1) or original_changed(delta, source)
    )
    for _ in range(2):
        assert edition(desk.status(s, pid), 'readable')['ready'] == 3
    assert (calls, verdicts) == ([], [])
    # With no room for any verdict, each poll compares the passages again, but against the change it already
    # knows.
    passages.CURRENT_POLICY.clear()
    monkeypatch.setattr(passages, 'VERDICT_LIMIT', 0)
    for _ in range(2):
        assert edition(desk.status(s, pid), 'readable')['ready'] == 3
    assert (len(calls), len(verdicts)) == (1, 6)


def test_a_cold_scan_compares_each_snapshot_once_however_many_interleave(tmp_path, monkeypatch, person_actor):
    (
        """More retained snapshots than the shared cache holds, interleaved passage by passage: a cold """
        "poll still reads\n"
        "and compares each snapshot's change once, not once per passage (#256)."
    )
    from kanava import passages

    s = Services(tmp_path / 'library')
    project = rhythm(s)
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    with s.workspace.repo.connection() as db:
        accepted = [sid for sid in range(1, 23) if s.workspace.head(db, eid, sid)]
    terms = [GlossaryEntry(entry_id=f'term-{i}', headword=f'ཀཀ{i}', preferred=f'word {i}') for i in range(20)]
    first, second = (
        accepted[0::2][:2],
        accepted[1::2][:2],
    )  # Ready under two snapshots, alternating by passage.
    s.policies.save(
        'policy_cold',
        PolicyInput(name='Cold', scope='project', scope_id=pid, expected_revision=0, entries=terms),
        'cold-1',
    )
    for segment_id in first:
        s.editor.ready(
            eid, segment_id, ReadyInput(revision=1, acknowledge_findings=True), f'cold-a-{segment_id}'
        )
    s.policies.save(
        'policy_cold',
        PolicyInput(name='Cold', scope='project', scope_id=pid, expected_revision=1, entries=terms[:10]),
        'cold-2',
    )
    for segment_id in second:
        s.editor.ready(
            eid, segment_id, ReadyInput(revision=1, acknowledge_findings=True), f'cold-b-{segment_id}'
        )
    s.policies.save(
        'policy_cold',
        PolicyInput(name='Cold', scope='project', scope_id=pid, expected_revision=2, entries=terms[:1]),
        'cold-3',
    )
    passages.CURRENT_POLICY.clear()
    monkeypatch.setattr(passages, 'DELTA_LIMIT', 1)
    monkeypatch.setattr(passages, 'VERDICT_LIMIT', 0)
    calls = []
    original_delta = passages.policy_delta
    monkeypatch.setattr(
        passages, 'policy_delta', lambda before, after: calls.append(1) or original_delta(before, after)
    )
    assert edition(desk.status(s, pid), 'readable')['ready'] == 4
    assert len(calls) == 2


def test_the_english_title_is_the_readable_editions_first_heading(tmp_path):
    s = Services(tmp_path / 'library')
    project = rhythm(s)
    summary = desk.status(s, project['project']['project_id'])
    assert summary['english_title'] == 'A Bank of Clouds in the Sky'
    assert all(item['title'] == 'A Bank of Clouds in the Sky' for item in summary['editions'])


def test_blocked_work_is_reported_and_resumed_together(library):
    s, project = library
    pid = project['project']['project_id']
    error = json.dumps(
        {
            'code': 'RATE_LIMITED',
            'message': 'Codex reported a usage or rate limit.',
            'path': 'run',
            'severity': 'error',
        }
    )
    with s.workspace.repo.transaction() as db:
        db.execute(
            "UPDATE jobs SET state='blocked',error=? WHERE project_id=? AND kind='pipeline'", (error, pid)
        )
    blocked = desk.status(s, pid)['processing']
    assert blocked['state'] == 'blocked'
    assert blocked['active']['error']['code'] == 'RATE_LIMITED'
    assert [item['error']['code'] for item in blocked['attention']] == ['RATE_LIMITED']
    assert desk.resume(s, pid) == {'resumed': 1}
    resumed = desk.status(s, pid)['processing']
    assert resumed['state'] == 'queued' and resumed['attention'] == []
    assert desk.resume(s, pid) == {'resumed': 0}


def test_desk_summarises_a_page_of_texts_and_skips_unknown_ones(library):
    s, project = library
    other = rhythm(s)
    ids = [project['project']['project_id'], 'project_missing', other['project']['project_id']]
    result = desk.desk(s, ids)['projects']
    assert set(result) == {ids[0], ids[2]}
    assert result[ids[2]]['english_title'] == 'A Bank of Clouds in the Sky'
    assert edition(result[ids[2]], 'readable')['total'] == 22
    with pytest.raises(KanavaError):
        desk.desk(s, [f'project_{i}' for i in range(101)])


def test_place_is_the_edition_view_and_passage_last_used(library):
    s, project = library
    pid = project['project']['project_id']
    # Nothing recorded yet: the readable edition, in the editor, with no passage.
    place = desk.place(s, pid)['place']
    readable = edition(desk.status(s, pid), 'readable')
    assert place == {
        'translation_edition_id': readable['translation_edition_id'],
        'view': 'editor',
        'segment_id': None,
    }
    close = edition(desk.status(s, pid), 'close')
    with s.workspace.repo.transaction() as db:
        s.workspace.repo.save_setting(
            db, pid, 'workspace', {'view': 'reader', 'editionId': close['translation_edition_id']}, 0
        )
    position = {
        'text_version_id': close['text_version_id'],
        'segment_id': 3,
        'side': 'target',
        'offset': 0,
        'inset': 0,
        'layout': 'target_source',
    }
    s.reading.save_position(
        close['translation_edition_id'], ReadingPositionSave(position=position, expected_version=0)
    )
    assert desk.place(s, pid)['place'] == {
        'translation_edition_id': close['translation_edition_id'],
        'view': 'reader',
        'segment_id': 3,
    }
    # A position in the other view is not where the reader was.
    with s.workspace.repo.transaction() as db:
        s.workspace.repo.save_setting(
            db, pid, 'workspace', {'view': 'editor', 'editionId': close['translation_edition_id']}, 1
        )
    assert desk.place(s, pid)['place']['segment_id'] is None
    with pytest.raises(KanavaError):
        desk.place(s, 'project_missing')


def test_desk_routes(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    project = seed(app.state.services)
    pid = project['project']['project_id']
    with TestClient(app, base_url='http://127.0.0.1') as client:
        headers = {'X-Kanava-Client': 'desk-test'}
        assert (
            client.get(f'/api/projects/{pid}/status', headers=headers).json()['processing']['state']
            == 'queued'
        )
        assert set(client.get(f'/api/library/desk?ids={pid}', headers=headers).json()['projects']) == {pid}
        assert client.post(
            f'/api/projects/{pid}/processing/resume', headers={**headers, 'X-Operation-Id': 'desk-resume'}
        ).json() == {'resumed': 0}
        assert client.get('/api/projects/project_missing/status', headers=headers).status_code == 404
        assert client.get(f'/api/projects/{pid}/place', headers=headers).json()['place']['view'] == 'editor'
        overview = client.get(f'/api/library/desk?ids={pid}&overview=true', headers=headers).json()[
            'projects'
        ][pid]['overview']
        assert (overview['with_text'], overview['accepted'], overview['ready'], overview['total']) == (
            8,
            8,
            0,
            8,
        )
        for item in project['editions']:
            app.state.services.editor.save(
                item['translation_edition_id'],
                1,
                DraftSave(
                    operation_id=f"desk-blank-{item['translation_edition_id']}",
                    client_id='test',
                    text='',
                    expected_sequence=0,
                    expected_parent_revision=1,
                ),
            )
        overview = client.get(f'/api/library/desk?ids={pid}&overview=true', headers=headers).json()[
            'projects'
        ][pid]['overview']
        assert overview['untranslated'] == 2
        assert '2 untranslated translations across 2 editions' in overview['attention']


def test_overview_uses_editor_counts_for_blank_drafts_and_human_ready(library, person_actor):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'overview-ready')
    s.editor.save(
        eid,
        2,
        DraftSave(
            operation_id='overview-empty',
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=1,
            text='',
        ),
    )
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    assert (
        summary['overview']['with_text'],
        summary['overview']['accepted'],
        summary['overview']['ready'],
    ) == (7, 8, 1)
    assert summary['overview']['draft'] == 1
    assert summary['overview']['untranslated'] == 1
    for item in summary['editions']:
        assert item['counts'] == s.reading.index(item['translation_edition_id'])['counts']
        assert item['ready'] == item['counts']['ready']
    # The normal desk poll stays lightweight and does not add management details.
    assert 'overview' not in desk.desk(s, [pid])['projects'][pid]
    with pytest.raises(KanavaError):
        desk.desk(s, [f'project_{i}' for i in range(41)], overview=True)


def test_overview_counts_review_obligations_once_including_archived_editions(library):
    from kanava.completion_contracts import EditionUpdate
    from kanava.contracts import AnnotationInput, AnnotationSave
    from kanava.management import Management
    from kanava.note_contracts import ThreadPost, ThreadUpdate

    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    other = edition(desk.status(s, pid), 'close')['translation_edition_id']
    root = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id='overview-note',
            note_id='overview-note',
            edition_id=eid,
            segment_id=1,
            body='An unresolved review question.',
            assigned_to='unassigned',
        ),
    )
    s.note_threads.post(
        pid,
        ThreadPost(
            operation_id='overview-reply',
            note_id='overview-reply',
            edition_id=eid,
            parent_id=root['annotation_id'],
            body='A reply is not another obligation.',
        ),
    )
    closed = s.note_threads.post(
        pid,
        ThreadPost(
            operation_id='overview-closed',
            note_id='overview-closed',
            edition_id=eid,
            body='Completed question.',
            assigned_to='reviewer',
        ),
    )
    s.note_threads.update(
        pid,
        closed['annotation_id'],
        ThreadUpdate(
            operation_id='overview-close',
            edition_id=eid,
            expected_revision=closed['entity_version'],
            state='completed',
        ),
    )
    s.note_threads.post(
        pid,
        ThreadPost(
            operation_id='overview-archived-note',
            note_id='overview-archived-note',
            edition_id=other,
            segment_id=1,
            body='Keep this obligation after archiving.',
            assigned_to='reviewer',
        ),
    )
    with s.workspace.repo.connection() as db:
        value, version = s.workspace.repo.entity(db, other, kind='translation_edition')
    Management(s).update_edition(
        other,
        EditionUpdate(
            operation_id='overview-archive', expected_version=version, name=value['name'], archived=True
        ),
    )
    s.annotations.save(
        pid,
        'overview-apparatus',
        AnnotationSave(
            operation_id='overview-apparatus',
            expected_revision=0,
            annotation=AnnotationInput(type='pedurma', body='Source apparatus is not a review task.'),
        ),
    )
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    assert summary['overview']['open_threads'] == 2
    assert summary['overview']['assignments'] == {'reviewer': 1, 'translator': 0, 'unassigned': 1}
    assert summary['overview']['total'] == 4
    assert summary['overview']['last_activity_at'] >= root['updated_at']


def test_overview_reports_draft_text_without_claiming_acceptance(library):
    from kanava.contracts import EditionCreate

    s, project = library
    pid = project['project']['project_id']
    source = project['source_edition']
    result = s.projects.add_edition(
        pid,
        EditionCreate(
            name='Imported draft',
            language='en',
            purpose='custom',
            source_edition_id=source['source_edition_id'],
            text_version_id=source['active_text_version_id'],
        ),
        'overview-draft-edition',
    )
    eid = result['edition']['translation_edition_id']
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='overview-imported-text',
            client_id='test',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Existing translation text.',
        ),
    )
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    draft = next(e for e in summary['editions'] if e['translation_edition_id'] == eid)
    assert (draft['accepted'], draft['ready'], draft['counts']['draft'], draft['counts']['untranslated']) == (
        0,
        0,
        1,
        3,
    )
    assert summary['overview']['with_text'] == 9
    assert summary['overview']['accepted'] == 8


def test_unsegmented_status_tracks_the_requested_source(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        headers = {'X-Kanava-Client': 'desk-test', 'X-Operation-Id': 'desk-paused-import'}
        created = client.post(
            '/api/projects', headers=headers, json={'text': 'བོད།', 'auto_process': False}
        ).json()
        pid = created['project']['project_id']
        version = created['source_edition']['active_text_version_id']
        # Another source in the same project can be running while this source remains paused.
        with app.state.services.workspace.repo.transaction() as db:
            db.execute(
                (
                    "INSERT INTO jobs\n"
                    "                SELECT 'other-job', project_id, NULL, kind, json_set(payload,"
                    "'$.text_version_id','other-version'),\n"
                    "                       'running', NULL, NULL, created_at, updated_at FROM jobs WHERE "
                    "id=?"
                ),
                (created['job_id'],),
            )
        status_url = f'/api/projects/{pid}/status'
        summary = client.get(status_url, headers=headers, params={'text_version_id': version}).json()
        assert summary['processing']['state'] == 'running'
        assert summary['source_status']['processing']['state'] == 'paused'
        assert summary['source_status']['processing']['active']['job_id'] == created['job_id']
        assert summary['source_status']['total'] is None
        assert edition(summary, 'readable')['total'] is None
        assert 'source_status' not in client.get(status_url, headers=headers).json()


def test_attention_phrases_agree_with_their_numbers():
    # The Library table's Activity & attention reads correctly at one and at many (coherence review B7).
    totals = {'alignment': 1, 'draft': 1, 'untranslated': 0, 'ai_findings': 27, 'policy_updates': 2}
    assert desk.attention_counts(totals) == [
        '1 passage needs alignment',
        '1 unaccepted draft',
        '27 passages with findings',
        '2 passages whose instructions changed',
    ]
    assert desk.attention_counts({'alignment': 3, 'draft': 0}) == ['3 passages need alignment']
    assert desk.attention_counts(totals, 2) == [
        '1 translation needs alignment across 2 editions',
        '1 unaccepted draft across 2 editions',
        '27 translations with findings across 2 editions',
        '2 translations whose instructions changed across 2 editions',
    ]


def test_waiting_lists_the_passages_that_are_yours_to_settle_until_they_are_ready(
    tmp_path, person_actor, monkeypatch
):
    # Coherence review W4: the Library's "Waiting for you" is what each passage's inspector calls Waiting for
    # you: findings that are yours, and not Ready. Passage 9 of the rhythm fixture has a translator's question
    # in each edition.
    services = Services(tmp_path / 'library')
    project = rhythm(services)
    pid = project['project']['project_id']

    def mine():
        return sorted(
            (item['translation_edition_id'], item['count'], item['segment_id'])
            for item in desk.waiting(services)['texts']
            if item['project_id'] == pid
        )

    editions = sorted(e['translation_edition_id'] for e in project['editions'])
    assert mine() == [(eid, 1, 9) for eid in editions]
    services.editor.ready(editions[0], 9, ReadyInput(revision=1, acknowledge_findings=True), 'waiting-ready')
    assert mine() == [(editions[1], 1, 9)]
    services.policies.save(
        'policy_waiting',
        PolicyInput(
            name='Policy', scope='project', scope_id=pid, guidelines=Guidelines(style='Short sentences.')
        ),
        'update-policy',
    )
    assert mine() == [(editions[1], 1, 9)]
    # The overview already reads the same findings. A policy change alone never reopens one.
    monkeypatch.setattr(Passages, 'waiting', lambda *_: pytest.fail('second scan of every accepted passage'))
    overview = desk.desk(services, [pid], overview=True)['projects'][pid]
    assert {e['translation_edition_id']: e['waiting'] for e in overview['editions']} == {
        editions[0]: {'count': 0, 'first': None},
        editions[1]: {'count': 1, 'first': 9},
    }


def test_waiting_reads_findings_and_ready_marks_without_comparing_the_glossary(tmp_path, monkeypatch):
    # The Library's band stays cheap on a large glossary (the 100,001-term scale fixture): it never compiles
    # the current glossary and guidelines, which only a passage's policy update needs.
    services = Services(tmp_path / 'library')
    project = rhythm(services)

    def compiled(self, db, edition):
        raise AssertionError('Waiting for you compared the glossary.')

    monkeypatch.setattr(Passages, '_outdated', compiled)
    assert [
        item['segment_id']
        for item in desk.waiting(services)['texts']
        if item['project_id'] == project['project']['project_id']
    ] == [9, 9]


def test_waiting_agrees_with_what_the_index_marks_as_findings_and_not_ready(tmp_path):
    # Waiting for you reads accepted revisions only; on a text without glossary changes it counts what the
    # passage index marks as having findings and not being Ready, and starts where the first of them is.
    services = Services(tmp_path / 'library')
    project = rhythm(services)
    passages = Passages(services)
    for edition in project['editions']:
        eid = edition['translation_edition_id']
        items = passages.index(eid)['items']
        expected = [
            item['segment_id']
            for item in items
            if 'ai_findings' in item['statuses'] and 'ready' not in item['statuses']
        ]
        with services.workspace.repo.connection() as db:
            assert passages.waiting(eid, db) == {
                'count': len(expected),
                'first': expected[0] if expected else None,
            }


def test_the_library_shows_and_counts_what_waits_for_you_as_the_strip_does(tmp_path, person_actor):
    # The Library's Waiting for you (one view, 5 Dec 2026): the strip's totals, the Show choice and each row's
    # column all count what a passage's inspector calls Waiting for you.
    from kanava.contracts import ProjectCreate
    from kanava.library import browse

    services = Services(tmp_path / 'library')
    project = rhythm(services)
    pid = project['project']['project_id']
    other = services.projects.create(ProjectCreate(title='Nothing waits', text='བོད།'), 'nothing-waits')[
        'project'
    ]['project_id']
    listed = desk.waiting(services)
    assert (listed['passages'], listed['projects']) == (2, 1)
    page = browse(services, show='waiting')
    assert [entry['project_id'] for entry in page['entries']] == [pid]
    assert page['counts']['waiting'] == 1 and page['total'] == 1
    assert 'waiting' not in browse(services)['counts']
    overview = desk.desk(services, [pid, other], overview=True)['projects']
    assert overview[pid]['overview']['waiting'] == 2
    assert sorted((e['waiting']['count'], e['waiting']['first']) for e in overview[pid]['editions']) == [
        (1, 9),
        (1, 9),
    ]
    assert overview[other]['overview']['waiting'] == 0
    services.editor.ready(
        sorted(e['translation_edition_id'] for e in project['editions'])[0],
        9,
        ReadyInput(revision=1, acknowledge_findings=True),
        'library-waiting-ready',
    )
    assert desk.desk(services, [pid], overview=True)['projects'][pid]['overview']['waiting'] == 1


def test_status_text_revision_follows_phonetics_and_passage_styles(library):
    """#345: an idle Reader's poll sees another window's phonetic and style edits, which change no count."""
    from kanava.contracts import FormattingInput, PhoneticEdit

    s, p = library
    pid = p['project']['project_id']
    source_id, version = (
        p['source_edition']['source_edition_id'],
        p['source_edition']['active_text_version_id'],
    )

    def revision():
        return desk.status(s, pid, version)['text_revision']

    start = revision()
    s.editor.formatting(
        version,
        1,
        FormattingInput(
            operation_id='style',
            expected_revision=0,
            old_formatting='body',
            new_formatting='h1',
            reason='Title',
        ),
    )
    styled = revision()
    assert styled > start
    initial = s.phonetics.generate(source_id, 1)
    generated = revision()
    s.phonetics.edit(
        source_id,
        1,
        PhoneticEdit(
            operation_id='phonetic', expected_revision=initial.revision, text='Bö yik.', reason='Name.'
        ),
        text_version_id=version,
    )
    assert revision() > generated >= styled
    assert 'text_revision' not in desk.status(s, pid)
