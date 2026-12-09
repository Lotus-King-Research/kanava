from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_backups import completed, upload
from test_policy_drafts import action, content, save
from test_policy_drafts import library as library

from kanava.api import Services
from kanava.backups import audit_database
from kanava.contracts import GlossaryEntry, Guidelines, PolicyDraftMerge, PolicyInput, Reference

TEXT = '🪷 e\u0301 བོད་\r\n\n'
MARK = {'start': 0, 'end': 1, 'kind': 'bold', 'href': None}


@pytest.mark.parametrize(
    'mark',
    [
        {**MARK, 'end': 100},
        {**MARK, 'start': -1},
        {**MARK, 'end': 0},
        {**MARK, 'kind': 'link', 'href': 'javascript:alert(1)'},
        {**MARK, 'href': 'https://example.org'},
    ],
)
def test_prose_marks_reject_invalid_ranges_and_unsafe_links(mark):
    with pytest.raises(ValidationError):
        Guidelines(style=TEXT, prose_marks={'style': [mark]})
    with pytest.raises(ValidationError):
        Reference(title='Reference', passage=TEXT, passage_marks=[mark])


def test_exact_unicode_prose_and_legacy_serialization():
    value = Guidelines(style=TEXT, prose_marks={'style': [MARK]})
    assert Guidelines.model_validate_json(value.model_dump_json()) == value
    assert value.style.encode('utf-8') == TEXT.encode('utf-8')
    assert 'prose_marks' not in Guidelines().model_dump()
    assert 'passage_marks' not in Reference(title='Old reference').model_dump()
    with pytest.raises(ValidationError):
        GlossaryEntry(entry_id='t', headword='བོད་', preferred='Tibetan', prose_marks={'headword': [MARK]})


def test_rich_draft_backup_and_formatting_only_policy_freshness(library, tmp_path):
    s, pid, eid = library
    entry = {
        'entry_id': 'term',
        'headword': 'བོད་',
        'preferred': 'Tibetan',
        'definition': TEXT,
        'references': [{'title': 'Retained note', 'passage': TEXT}],
    }
    s.policies.save(
        'policy',
        PolicyInput(
            name='Terminology', scope='project', scope_id=pid, entries=[entry], guidelines={'style': TEXT}
        ),
        'base',
    )
    before = s.policies.context(eid)['effective']
    rich = deepcopy(entry)
    rich['prose_marks'] = {'definition': [MARK]}
    rich['references'][0]['passage_marks'] = [MARK]
    draft = content(
        pid, revision=1, entries=[rich], guidelines={'style': TEXT, 'prose_marks': {'style': [MARK]}}
    )
    save(s, pid, eid, draft)
    assert Services(s.workspace.repo.directory).policy_drafts.get('draft').policy == draft
    task = completed(s.backups, s.backups.enqueue('rich-backup'))
    target = tmp_path / 'restored-rich'
    completed(
        s.backups,
        s.backups.enqueue(
            'rich-restore', upload_id=upload(s.backups, task['archive_path']), destination=str(target)
        ),
    )
    restored = Services(target)
    assert restored.policy_drafts.get('draft').policy == draft
    audit_database(restored.workspace.repo.path)
    s.policy_drafts.action('draft', action(), 'apply-rich', 'apply')
    after = s.policies.context(eid)['effective']
    assert s.policies.fingerprint(before, 'བོད་') == s.policies.fingerprint(after, 'བོད་')
    assert after['guidelines'][0]['sections']['style'] == TEXT


@pytest.mark.parametrize('choice', ['local', 'current'])
@pytest.mark.parametrize('location', ['guideline', 'term'])
def test_text_and_marks_are_one_explicit_merge_choice(library, choice, location):
    s, pid, eid = library
    entry = {'entry_id': 'term', 'headword': 'བོད་', 'preferred': 'Tibetan', 'definition': 'First wording'}
    s.policies.save(
        'policy',
        PolicyInput(
            name='Terminology',
            scope='project',
            scope_id=pid,
            entries=[entry],
            guidelines={'style': 'First wording'},
        ),
        'base',
    )
    local_entry, current_entry = deepcopy(entry), deepcopy(entry)
    local_guides = {'style': 'First wording', 'context': 'Independent local context'}
    current_guides = {'style': 'First wording', 'translation': 'Independent saved instruction'}
    if location == 'guideline':
        local_guides['prose_marks'] = {'style': [MARK]}
        current_guides['style'] = 'Other wording'
        expected_path = ['guidelines', 'style', '__prose__']
    else:
        local_entry['prose_marks'] = {'definition': [MARK]}
        current_entry['definition'] = 'Other wording'
        expected_path = ['entries', 'term', 'definition', '__prose__']
    save(s, pid, eid, content(pid, revision=1, entries=[local_entry], guidelines=local_guides))
    s.policies.save(
        'policy',
        PolicyInput(
            name='Terminology',
            scope='project',
            scope_id=pid,
            expected_revision=1,
            entries=[current_entry],
            guidelines=current_guides,
        ),
        'other-window',
    )
    preview = s.policy_drafts.compare('draft', action(), 'compare')
    assert [item['path'] for item in preview['conflicts']] == [expected_path]
    conflict = preview['conflicts'][0]
    assert conflict['local'] == {'text': 'First wording', 'marks': [MARK]}
    assert conflict['current'] == {'text': 'Other wording', 'marks': []}
    merged = s.policy_drafts.merge(
        'draft',
        PolicyDraftMerge(
            **action().model_dump(),
            preview_id=preview['preview_id'],
            choices={conflict['conflict_id']: choice},
        ),
        'merge',
    )['policy']
    container = merged['guidelines'] if location == 'guideline' else merged['entries'][0]
    key = 'style' if location == 'guideline' else 'definition'
    assert container[key] == ('First wording' if choice == 'local' else 'Other wording')
    assert container.get('prose_marks', {}).get(key, []) == ([MARK] if choice == 'local' else [])
    assert merged['guidelines']['context'] == 'Independent local context'
    assert merged['guidelines']['translation'] == 'Independent saved instruction'
    assert s.policy_drafts.get('draft').state == 'active'
