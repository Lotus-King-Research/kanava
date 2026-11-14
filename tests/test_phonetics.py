import pytest

from kanava.contracts import GlossaryEntry, PhoneticEdit, PolicyInput
from kanava.errors import KanavaError
from kanava.phonetics import Phonetics, word


@pytest.mark.parametrize('source,expected', [('ཡུལ','yul'), ('བྱེད','jé'), ('རྡོ་རྗེ','dorjé'), ('པདྨ','padma'), ('སེང་གེ','senkgé')])
def test_pinned_lkt_conventions(source, expected):
    assert word(source) == expected


def test_all_source_tokens_have_phonetic_spans_and_exact_replay(work, segmented):
    w, *_ = work
    phonetics = Phonetics(w)
    source_id = segmented['source_edition']['source_edition_id']
    result = phonetics.generate(source_id, 1)
    assert result.output_text
    assert result.unresolved_token_ids == []
    assert ''.join(unit.output_text for unit in result.units) == result.output_text
    assert phonetics.generate(source_id, 1) == result
    with w.repo.connection() as db:
        profile = w.repo.document(db, result.profile_ref)
        assert profile['schema'] == 'LKT' and result.actor == 'lkt-engine'
        assert any(resource['path'] == 'data/exceptions-lkt.csv' for resource in profile['resources'])
        assert all(w.repo.content(db, resource['artifact_ref']) is not None for resource in profile['resources'])


def test_multiword_exception_wins_and_human_correction_is_never_overwritten(work, segmented):
    w, _, policies, _ = work
    phonetics = Phonetics(w)
    source_id = segmented['source_edition']['source_edition_id']
    project_id = segmented['project']['project_id']
    entry = GlossaryEntry(entry_id='e1', headword='བོད་ ཡིག', preferred='Tibetan text', phonetic='Böyik')
    policies.save('p1', PolicyInput(name='Names', scope='project', scope_id=project_id, entries=[entry]), 'policy1')
    generated = phonetics.generate(source_id, 1)
    assert generated.output_text == 'Böyik.'
    corrected = phonetics.edit(source_id, 1, PhoneticEdit(operation_id='edit1', expected_revision=generated.revision, text='Bö Yik.', reason='Editorial phonetic correction'))
    entry.phonetic = 'Another rendering'
    policies.save('p1', PolicyInput(name='Names', scope='project', scope_id=project_id, expected_revision=1, entries=[entry]), 'policy2')
    candidate = phonetics.generate(source_id, 1)
    assert candidate.output_text == 'Another rendering.'
    with w.repo.connection() as db:
        assert phonetics.current(db, generated.text_version_id, 1).output_text == corrected['output_text']
    assert candidate.revision > corrected['revision']


def test_equal_priority_phonetic_conflict_is_explicit(work, segmented):
    w, _, policies, _ = work
    for i, rendering in enumerate(['one', 'two']):
        policies.save(f'policy{i}', PolicyInput(name='Names', scope='global', entries=[GlossaryEntry(entry_id=f'e{i}', headword='བོད་', preferred='Tibetan', phonetic=rendering)]), f'op{i}')
    with pytest.raises(KanavaError) as exc:
        Phonetics(w).generate(segmented['source_edition']['source_edition_id'], 1)
    assert exc.value.code == 'POLICY_CONFLICT'


def test_unknown_sanskrit_is_source_linked_and_never_disappears(work):
    from kanava.contracts import ProjectCreate, SegmentProposal
    w, projects, *_ = work
    result = projects.create(ProjectCreate(text='ཀྵ།'), 'unknown-import')
    version = result['source_edition']['active_text_version_id']
    with w.repo.transaction() as db:
        provenance = w.repo.artifact(db, {'schema_version': 1, 'actor': 'fixture'})
    projects.segment(version, [SegmentProposal(text='ཀྵ།', type='prose', formatting='body', list_item_id=None, boundary_uncertain=False, boundary_reason=None)], provenance)
    projects.tokenize(version, 1, ['ཀྵ', '།'], provenance)
    phonetic = Phonetics(w).generate(result['source_edition']['source_edition_id'], 1)
    assert phonetic.unresolved_token_ids == [1]
    assert 'ཀྵ' in phonetic.output_text and 'unresolved' in phonetic.output_text
    assert phonetic.units[0].unresolved
