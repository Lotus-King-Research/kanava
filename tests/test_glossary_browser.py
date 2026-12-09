import pytest

from kanava.api import Services
from kanava.contracts import (
    GlossaryEntry,
    PolicyDraftAction,
    PolicyDraftContent,
    PolicyDraftSave,
    PolicyInput,
)
from kanava.errors import KanavaError
from kanava.glossary_browser import GlossarySelection, choose, overview, search
from kanava.glossary_tables import TablePatch, TableSave, read, save
from scripts.serve_test import seed


@pytest.fixture
def glossary(tmp_path):
    s = Services(tmp_path)
    project = seed(s)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    for name in ['first', 'second']:
        s.policies.save(
            name,
            PolicyInput(
                name=name,
                scope='project',
                scope_id=pid,
                entries=[
                    GlossaryEntry(entry_id=name, headword='བོད་', preferred=name, definition='Exact café é')
                ],
            ),
            name,
        )
    return s, pid, eid


def test_collection_choice_is_project_authority_but_keeps_guidelines(glossary):
    s, pid, eid = glossary
    before = overview(s, pid, eid)
    assert len([c for c in before['collections'] if c['kind'] == 'padma']) == 21
    choose(s, pid, GlossarySelection(expected_version=0, collection_id='first'), 'choose-first')
    assert [e['preferred'] for e in s.policies.context(eid)['effective']['entries']] == ['first']
    choose(s, pid, GlossarySelection(expected_version=1, collection_id='second'), 'choose-second')
    assert overview(s, pid, eid)['selected_id'] == 'second'
    assert [e['preferred'] for e in s.policies.context(eid)['effective']['entries']] == ['second']


def test_literal_search_covers_incomplete_rows_and_other_collections(glossary):
    s, pid, eid = glossary
    save(
        s,
        'first',
        TableSave(
            operation_id='partial',
            client_id='test',
            patches=[
                TablePatch(
                    entry_id='partial', before=None, after=['Unfinished', '', 'marmalade', '', '', '', '', '']
                )
            ],
        ),
    )
    assert search(s, pid, eid, 'MARMALADE', 'first')['total'] == 1
    assert search(s, pid, eid, 'café', 'all')['total'] == 2
    assert search(s, pid, eid, '[not a pattern].*', 'all')['total'] == 0
    a = search(s, pid, eid, 'café', 'all', limit=1)
    b = search(s, pid, eid, 'café', 'all', offset=a['next_offset'], limit=1)
    assert a['entries'][0]['entry_id'] != b['entries'][0]['entry_id']
    assert len(a['unavailable']) == 21


def test_blank_draft_rows_can_continue_in_table_without_blocking_valid_terms(glossary):
    s, pid, eid = glossary
    policy = s.policies.revision('first', 1)['policy']
    content = {key: policy[key] for key in PolicyDraftContent.model_fields if key in policy}
    content['entries'] += [
        {'entry_id': 'blank', 'headword': '', 'preferred': '', 'definition': 'Keep this unfinished note.'}
    ]
    draft = s.policy_drafts.save(
        'draft',
        PolicyDraftSave(
            client_id='test',
            project_id=pid,
            translation_edition_id=eid,
            expected_sequence=0,
            policy=PolicyDraftContent.model_validate(content),
        ),
        'save-draft',
    )
    applied = s.policy_drafts.action(
        'draft',
        PolicyDraftAction(client_id='test', expected_sequence=draft['sequence']),
        'apply-draft',
        'apply',
    )
    assert applied['policy']['revision'] == 2
    assert len(applied['policy']['entries']) == 1
    table = read(s, 'first')
    assert len(table['rows']) == 2 and table['incomplete'] == 1
    assert table['rows'][1]['cells'][2] == 'Keep this unfinished note.'


def test_padma_is_selectable_reference_and_search_keeps_its_provenance(glossary):
    s, pid, eid = glossary
    path = s.dictionaries.files.temporary()
    path.write_text('Tibetan\tDescription\nབོད་\tTibetan reference, literal [x].\n', encoding='utf-8')
    sha, _ = s.dictionaries.files.put(path)
    catalog = s.dictionaries.overview()['catalog']['catalog_id']
    resource = s.dictionaries.install(catalog, 'mahavyutpatti', 0, raw_import_sha=sha, filename='fixture.tsv')
    collection = next(c for c in overview(s, pid, eid)['collections'] if c['id'] == 'padma:mahavyutpatti')
    assert collection['installed'] and not collection['editable']
    matches = search(s, pid, eid, 'TIBETAN', 'padma:mahavyutpatti')
    assert matches['total'] == 1
    assert matches['entries'][0]['resource_id'] == resource.resource_id
    assert matches['entries'][0]['data_sha256'] == sha
    assert search(s, pid, eid, 'bod', 'padma:mahavyutpatti')['total'] == 1
    with pytest.raises(KanavaError):
        choose(
            s,
            pid,
            GlossarySelection(expected_version=0, collection_id='padma:mahavyutpatti'),
            'no-dictionary-authority',
        )


@pytest.mark.parametrize('query', ['bad\x00query', '\ud800', 'x' * 1001])
def test_invalid_query_has_an_attributed_error(glossary, query):
    s, pid, eid = glossary
    with pytest.raises(KanavaError):
        search(s, pid, eid, query)


def test_explicit_shared_glossary_choice_does_not_enable_excluded_shared_instructions(glossary):
    s, pid, eid = glossary
    s.policies.save(
        'shared',
        PolicyInput(
            name='Shared terms',
            scope='global',
            entries=[GlossaryEntry(entry_id='shared-word', headword='ཆོས་', preferred='Dharma')],
            guidelines={'style': 'An unrelated shared style.'},
        ),
        'create-shared',
    )
    s.policies.select_shared(pid, [], 0, 'exclude-shared')
    before = s.policies.context(eid)['effective']['guidelines']
    choose(s, pid, GlossarySelection(expected_version=0, collection_id='shared'), 'use-shared')
    effective = s.policies.context(eid)['effective']
    assert [e['preferred'] for e in effective['entries']] == ['Dharma']
    assert effective['guidelines'] == before


def test_a_stale_project_choice_cannot_replace_a_newer_choice(glossary):
    s, pid, eid = glossary
    request = GlossarySelection(expected_version=0, collection_id='first')
    result = choose(s, pid, request, 'pick')
    assert choose(s, pid, request, 'pick') == result
    with pytest.raises(KanavaError):
        choose(s, pid, GlossarySelection(expected_version=0, collection_id='second'), 'stale-pick')
    assert overview(s, pid, eid)['selected_id'] == 'first'


def test_duplicate_and_selection_are_atomic_with_incomplete_rows_and_stable_replay(glossary):
    from kanava.glossary_browser import GlossaryCreate, create_collection

    s, pid, eid = glossary
    save(
        s,
        'first',
        TableSave(
            operation_id='partial-copy',
            client_id='test',
            patches=[
                TablePatch(
                    entry_id='unfinished', before=None, after=['', '', 'Retain me', '', '', '', '', '']
                )
            ],
        ),
    )
    request = GlossaryCreate(name='A complete copy', source_id='first', expected_selection_version=0)
    result = create_collection(s, pid, request, 'copy-once')
    assert create_collection(s, pid, request, 'copy-once') == result
    assert read(s, result['selected_id'])['rows'] == read(s, 'first')['rows']
    assert overview(s, pid, eid)['selected_id'] == result['selected_id']
    before = {p['policy_id'] for p in s.policies.list()}
    with pytest.raises(KanavaError):
        create_collection(
            s,
            pid,
            GlossaryCreate(name='Stale copy', source_id='first', expected_selection_version=0),
            'stale-copy',
        )
    assert {p['policy_id'] for p in s.policies.list()} == before
