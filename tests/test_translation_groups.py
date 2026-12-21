"""Translation groups: the segmenting agent marks the passages that belong together, and every agent turn
sends one group (or, in Whole text mode, the whole text)."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava.api import Services, create_app
from kanava.batch_processing import GROUP_PASSAGES, group_members, processing_groups
from kanava.contracts import (
    PipelineRun,
    ProcessingSettings,
    Project,
    ProjectCreate,
    RetainedProcessing,
    current_processing,
)
from kanava.pipeline import LINE_STYLE_PROMPT, SEGMENT_PROMPT, SEGMENT_WINDOW_PROMPT, Pipeline
from kanava.segmentation import (
    IndexedSegmentationResponse,
    SourceLineStyles,
    proposals_from_indices,
    proposals_from_line_styles,
)


def passages(*groups):
    return [SimpleNamespace(segment_id=i, group_id=g) for i, g in enumerate(groups, 1)]


def ids(groups):
    return [[s.segment_id for s in group] for group in groups]


def test_groups_are_consecutive_runs_and_unmarked_passages_stand_alone():
    segments = passages('1', '1', '3', None, None, '6', '6', '6', '1')
    assert ids(processing_groups(segments, None)) == [[1, 2], [3], [4], [5], [6, 7, 8], [9]]
    assert ids(processing_groups(segments, ProcessingSettings(mode='group'))) == ids(
        processing_groups(segments, None)
    )
    assert ids(processing_groups(segments, ProcessingSettings(mode='whole'))) == [list(range(1, 10))]
    assert processing_groups([], None) == []


def test_a_group_longer_than_the_limit_is_split_into_balanced_parts():
    groups = processing_groups(passages(*['1'] * (GROUP_PASSAGES + 1)), None)
    assert [len(group) for group in groups] == [16, 15]


@pytest.mark.parametrize(
    ('retained', 'mode'),
    [
        ({'mode': 'segment'}, 'group'),
        ({'mode': 'segment', 'batch_size': 1}, 'group'),
        ({'mode': 'batch', 'batch_size': 8}, 'group'),
        ({'batch_size': 30}, 'group'),
        ({'mode': 'whole', 'batch_size': 31}, 'whole'),
        ({'mode': 'whole'}, 'whole'),
        ({}, 'group'),
    ],
)
def test_former_modes_load_as_groups(retained, mode):
    assert ProcessingSettings.model_validate(retained).model_dump() == {'mode': mode}


@pytest.mark.parametrize(
    ('stored', 'mode'),
    [
        ({'mode': 'batch', 'batch_size': 5}, 'group'),
        ({'mode': 'segment', 'batch_size': 30}, 'group'),
        ({'mode': 'whole', 'batch_size': 30}, 'whole'),
    ],
)
def test_projects_and_runs_saved_before_groups_still_open_and_work_by_group(tmp_path, stored, mode):
    """Reading a project or run checks it against its retained revision, so a setting saved before translation
    groups must load exactly as saved; the work it starts runs by the current mode."""
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver'])
    services = app.state.services
    created = services.projects.create(
        ProjectCreate(title='Saved before groups', text='བོད་ ཡིག།', include_word_translation=False), 'former'
    )
    project_id = created['project']['project_id']
    worker = Pipeline(services, FixtureCli(services))
    while worker.run_next():
        pass
    repo = services.workspace.repo
    with repo.connection() as db:
        # What a library holds from before: the project's and its run's records as they were saved.
        project, version = repo.entity(db, project_id)
        repo.put_entity(db, project_id, 'project', {**project, 'processing': stored}, version, project_id)
        [listed] = repo.entities(db, 'pipeline_run', project_id)
        run_id = listed['pipeline_run_id']
        run, version = repo.entity(db, run_id)
        repo.put_entity(db, run_id, 'pipeline_run', {**run, 'processing': stored}, version, project_id)

    with TestClient(app, headers={'X-Kanava-Client': 'groups-test'}) as client:
        opened = client.get(f'/api/projects/{project_id}')
        assert opened.status_code == 200, opened.text
        assert opened.json()['project']['processing'] == stored
    with repo.connection() as db:
        project, _ = repo.entity(db, project_id, Project, 'project')
        run, _ = repo.entity(db, run_id, PipelineRun, 'pipeline_run')
        assert project.processing == run.processing == RetainedProcessing.model_validate(stored)
        assert current_processing(project.processing) == ProcessingSettings(mode=mode)
        job_id = services.projects.enqueue_processing_in(
            db,
            project_id,
            created['editions'][0]['source_edition_id'],
            [created['editions'][0]['translation_edition_id']],
            auto_process=False,
        )
        payload = json.loads(db.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()[0])
    assert payload['processing'] == {'mode': mode}


def test_former_modes_are_not_offered():
    with pytest.raises(ValueError):
        ProcessingSettings.model_validate({'mode': 'passage'})
    assert ProcessingSettings.model_json_schema()['properties']['mode']['enum'] == ['group', 'whole']


def segment(first, last, **extra):
    return {
        'first_atom': first,
        'last_atom': last,
        'type': 'verse',
        'formatting': 'body',
        'list_item_id': None,
        'boundary_uncertain': False,
        'boundary_reason': None,
        **extra,
    }


def test_the_segmenting_agent_must_mark_groups_and_proposals_keep_them():
    schema = IndexedSegmentationResponse.model_json_schema()
    assert 'group_id' in schema['$defs']['IndexedSegmentProposal']['required']
    assert 'group_id' in SourceLineStyles.model_json_schema()['$defs']['SourceLineStyle']['required']
    for prompt in (SEGMENT_PROMPT, SEGMENT_WINDOW_PROMPT, LINE_STYLE_PROMPT):
        assert 'Set group_id on every' in prompt and f'never exceeds {GROUP_PASSAGES}' in prompt
    assert 'reuse its group_id if its translation group continues' in SEGMENT_WINDOW_PROMPT

    text = 'བོད་ ཡིག། ཆོས།'
    marked = IndexedSegmentationResponse(segments=[segment(1, 3, group_id='1'), segment(4, 5, group_id='1')])
    assert [p.group_id for p in proposals_from_indices(text, marked)] == ['1', '1']
    # A segmentation answer retained before groups existed still loads; its passages stand alone.
    retained = IndexedSegmentationResponse.model_validate({'segments': [segment(1, 3), segment(4, 5)]})
    assert [p.group_id for p in proposals_from_indices(text, retained)] == [None, None]
    assert 'group_id' not in proposals_from_indices(text, retained)[0].model_dump()

    lines = [(1, 'བོད་ ཡིག།'), (2, 'ཆོས།')]
    styles = SourceLineStyles.model_validate(
        {
            'lines': [
                {'line': 1, 'type': 'verse', 'formatting': 'body', 'list_item_id': None, 'group_id': '1'},
                {'line': 2, 'type': 'verse', 'formatting': 'body', 'list_item_id': None, 'group_id': '1'},
            ]
        }
    )
    assert [p.group_id for p in proposals_from_line_styles(lines, styles)] == ['1', '1']


def prompt_segments(operation, prompt):
    context = prompt['context']
    if 'items' in context:
        if operation == 'translation':
            return [item['target_segment_id'] for item in context['items']]
        return [{**context['shared'], **item['context']}['pair']['segment_id'] for item in context['items']]
    if operation == 'translation':
        return [prompt['request']['target_segment_id']]
    return [context['pair']['segment_id']]


@pytest.mark.parametrize('mode', ['group', 'whole'])
def test_translation_and_review_send_one_group_per_turn(tmp_path, mode):
    services = Services(tmp_path)
    project = services.projects.create(
        ProjectCreate(
            title='Groups',
            text='\n\n'.join(['བོད་ ཡིག།'] * 5),
            processing={'mode': mode},
            include_word_translation=False,
        ),
        'groups',
    )
    fixture = FixtureCli(services)
    fixture.group_size = 2
    worker = Pipeline(services, fixture)
    assert worker.run_next()
    assert worker.detail(project['job_id'])['job']['state'] == 'completed'

    version = project['source_edition']['active_text_version_id']
    with services.workspace.repo.connection() as db:
        manifest, _ = services.workspace.manifest(db, version)
        assert [s.group_id for s in manifest.segments] == ['1', '1', '2', '2', '3']
        assert [group_members(db, version, sid) for sid in range(1, 6)] == [
            [1, 2],
            [1, 2],
            [3, 4],
            [3, 4],
            [5],
        ]
        stored, _ = services.workspace.repo.entity(db, project['project']['project_id'], Project, 'project')
        assert stored.processing == ProcessingSettings(mode=mode)

    expected = [[1, 2], [3, 4], [5]] if mode == 'group' else [[1, 2, 3, 4, 5]]
    for operation in ('translation', 'review'):
        turns = [prompt_segments(op, prompt) for op, prompt in fixture.calls if op == operation]
        assert turns == expected
    batches = [prompt for op, prompt in fixture.calls if op == 'translation' and 'items' in prompt['context']]
    assert batches and all('they belong together' in prompt['instructions'] for prompt in batches)


def test_queued_reviews_join_only_their_own_group(tmp_path):
    from kanava.contracts import ProjectPipelineUpdate

    services = Services(tmp_path)
    project = services.projects.create(
        ProjectCreate(title='Queued', text='\n\n'.join(['བོད་ ཡིག།'] * 5), auto_review=False), 'queued'
    )
    fixture = FixtureCli(services)
    fixture.group_size = 2
    fixture.review_outcome = 'pass'
    worker = Pipeline(services, fixture)
    assert worker.run_next()
    assert not [op for op, _ in fixture.calls if op == 'review']
    services.management.update_pipeline(
        project['project']['project_id'],
        ProjectPipelineUpdate(operation_id='enable-reviews', stage='auto_review', enabled=True),
    )
    for _ in range(20):
        if not worker.run_next():
            break
    turns = [prompt_segments(op, prompt) for op, prompt in fixture.calls if op == 'review']
    assert sorted(map(sorted, turns)) == [[1, 2], [3, 4], [5]]
    eid = project['editions'][0]['translation_edition_id']
    assert all(len(services.editor.state(eid, sid)['reviews']) == 1 for sid in range(1, 6))
