import pytest

from kanava.contracts import GlossaryEntry, Guidelines, PhoneticEdit, PolicyInput
from kanava.errors import KanavaError
from kanava.integrity import digest, json_bytes
from kanava.phonetics import Phonetics, word


@pytest.mark.parametrize(
    'source,expected',
    [('ཡུལ', 'yul'), ('བྱེད', 'je'), ('རྡོ་རྗེ', 'dorje'), ('པདྨ', 'padma'), ('སེང་གེ', 'senkge'), ('བོད', 'bö')],
)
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
        assert profile['commit'] == 'e04afca70f20a5ccfa1959f5de2f4b6fe452add9'
        assert any(resource['path'] == 'lkt.py' for resource in profile['resources'])
        assert all(
            w.repo.content(db, resource['artifact_ref']) is not None for resource in profile['resources']
        )


def test_legacy_phonetic_profile_references_remain_accepted(work):
    workspace, *_ = work
    assert {
        '9ddc33e78cdabfc6b2b24c4f39e0d94596e97bb6f95a2764ad9e6c98b6d5b43b',
        '51393357c8fa9b7129c2ce2283fad637be383e567e0069835cdfa8968f9351e8',
    } <= workspace.phonetic_profiles


def test_multiword_exception_wins_and_human_correction_is_never_overwritten(work, segmented):
    w, _, policies, _ = work
    phonetics = Phonetics(w)
    source_id = segmented['source_edition']['source_edition_id']
    project_id = segmented['project']['project_id']
    entry = GlossaryEntry(entry_id='e1', headword='བོད་ ཡིག', preferred='Tibetan text', phonetic='Böyik')
    policies.save(
        'p1', PolicyInput(name='Names', scope='project', scope_id=project_id, entries=[entry]), 'policy1'
    )
    generated = phonetics.generate(source_id, 1)
    assert generated.output_text == 'Böyik.'
    corrected = phonetics.edit(
        source_id,
        1,
        PhoneticEdit(
            operation_id='edit1',
            expected_revision=generated.revision,
            text='Bö Yik.',
            reason='Editorial phonetic correction',
        ),
        text_version_id=generated.text_version_id,
    )
    entry.phonetic = 'Another rendering'
    policies.save(
        'p1',
        PolicyInput(name='Names', scope='project', scope_id=project_id, expected_revision=1, entries=[entry]),
        'policy2',
    )
    candidate = phonetics.generate(source_id, 1)
    assert candidate.output_text == 'Another rendering.'
    with w.repo.connection() as db:
        assert phonetics.current(db, generated.text_version_id, 1).output_text == corrected['output_text']
    assert candidate.revision > corrected['revision']


def test_equal_priority_phonetic_conflict_is_explicit(work, segmented):
    w, _, policies, _ = work
    for i, rendering in enumerate(['one', 'two']):
        policies.save(
            f'policy{i}',
            PolicyInput(
                name='Names',
                scope='global',
                entries=[
                    GlossaryEntry(entry_id=f'e{i}', headword='བོད་', preferred='Tibetan', phonetic=rendering)
                ],
            ),
            f'op{i}',
        )
    with pytest.raises(KanavaError) as exc:
        Phonetics(w).generate(segmented['source_edition']['source_edition_id'], 1)
    assert exc.value.code == 'POLICY_CONFLICT'


def test_unmapped_tibetan_sign_is_source_linked_and_never_disappears(work):
    from kanava.contracts import ProjectCreate, SegmentProposal

    w, projects, *_ = work
    result = projects.create(ProjectCreate(text='ྀཨཚ།'), 'unknown-import')
    version = result['source_edition']['active_text_version_id']
    with w.repo.transaction() as db:
        provenance = w.repo.artifact(db, {'schema_version': 1, 'actor': 'fixture'})
    projects.segment(
        version,
        [
            SegmentProposal(
                text='ྀཨཚ།',
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        provenance,
    )
    projects.tokenize(version, 1, ['ྀཨཚ', '།'], provenance)
    phonetic = Phonetics(w).generate(result['source_edition']['source_edition_id'], 1)
    assert phonetic.unresolved_token_ids == [1]
    assert 'ྀཨཚ' in phonetic.output_text and 'unresolved' in phonetic.output_text
    assert phonetic.units[0].unresolved


@pytest.mark.parametrize(
    ('source', 'expected'),
    [
        ('བཛྲ་སཏྭ', 'vajra sattva'),
        ('སརྦ་', 'sarva'),
        ('ཨོཾ་ཨཱཿཧཱུྃ', 'om ah hum'),
        ('ཧཱུྂ', 'hum'),
        ('བྷྱོ', 'bhyo'),
        ('རཀྟའི', 'rakte'),
        ('བཻ་ཌཱུ་རྱ', 'vaidurya'),
        ('རྒྱས་འདེབས', 'gyendeb'),
        ('ཀྵ', 'ksa'),
        ('ཙཀ', 'cak'),
        ('རཀ', 'rak'),
        ('ཏདྱ་ཐཱ', 'tadyatha'),
        ('ཅིཏ་ཏའི', 'citte'),
        ('ཕཏ', 'phat'),
        ('སཏྱ', 'satya'),
        ('ཤཱཀྱ', 'sakya'),
        ('རིག་འཛིན', 'rindzin'),
    ],
)
def test_corpus_readings(source, expected):
    assert word(source) == expected


def test_layout_marker_remains_source_linked_with_no_phonetic_output(work):
    from kanava.contracts import ProjectCreate, SegmentProposal

    workspace, projects, *_ = work
    text = 'ྈྈ ྈ༔ བོད།'
    imported = projects.create(ProjectCreate(text=text), 'layout-marker-import')
    source = imported['source_edition']
    version_id = source['active_text_version_id']
    with workspace.repo.transaction() as db:
        provenance = workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'fixture'})
    projects.segment(
        version_id,
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        provenance,
    )
    projects.tokenize(version_id, 1, ['ྈྈ', 'ྈ༔', 'བོད', '།'], provenance)

    phonetic = Phonetics(workspace).generate(source['source_edition_id'], 1)
    mark = phonetic.units[0]
    assert (mark.origin, mark.source_start, mark.source_end) == ('punctuation', 0, 2)
    assert mark.output_start == mark.output_end == 0
    assert phonetic.output_text == ' : bö.'
    assert phonetic.unresolved_token_ids == []


def test_an_unselected_shared_glossary_never_governs_phonetics(work, segmented):
    """A selected-only library collection the project has not chosen is absent from its policy, so its
    exceptions neither change phonetics nor make retained phonetics outdated (#119)."""
    w, _, policies, _ = work
    phonetics = Phonetics(w)
    source_id = segmented['source_edition']['source_edition_id']
    project_id = segmented['project']['project_id']
    eid = segmented['editions'][0]['translation_edition_id']
    engine = phonetics.generate(source_id, 1)
    assert engine.output_text == 'bö yik.'
    hidden = GlossaryEntry(entry_id='hidden', headword='བོད་ ཡིག', preferred='Tibetan text', phonetic='HIDDEN')
    policies.save(
        'policy_hidden',
        PolicyInput(name='Library names', scope='global', selected_only=True, entries=[hidden]),
        'hidden-1',
    )
    assert policies.context(eid)['effective']['entries'] == []
    with w.repo.connection() as db:
        assert phonetics.exceptions(db, project_id, source_id)['entries'] == []
    assert phonetics.generate(source_id, 1) == engine
    # Changing the unselected collection leaves the retained phonetics current.
    policies.save(
        'policy_hidden',
        PolicyInput(
            name='Library names',
            scope='global',
            selected_only=True,
            expected_revision=1,
            entries=[hidden.model_copy(update={'phonetic': 'STILL HIDDEN'})],
        ),
        'hidden-2',
    )
    assert phonetics.generate(source_id, 1) == engine
    # Once the project selects it, it governs translation and phonetics alike.
    policies.select_shared(project_id, ['policy_hidden'], 0, 'select-hidden')
    assert [entry['entry_id'] for entry in policies.context(eid)['effective']['entries']] == ['hidden']
    assert phonetics.generate(source_id, 1).output_text == 'STILL HIDDEN.'


def test_a_chosen_glossary_alone_supplies_project_phonetics(work, segmented):
    (
        """Once a project chooses its glossary, other collections' entries govern neither its translation """
        "nor its phonetics."
    )
    w, _, policies, _ = work
    phonetics = Phonetics(w)
    source_id = segmented['source_edition']['source_edition_id']
    project_id = segmented['project']['project_id']
    eid = segmented['editions'][0]['translation_edition_id']
    names = GlossaryEntry(entry_id='shared', headword='བོད་ ཡིག', preferred='Tibetan text', phonetic='Shared')
    policies.save(
        'policy_shared', PolicyInput(name='Shared names', scope='global', entries=[names]), 'shared-1'
    )
    policies.save(
        'policy_own',
        PolicyInput(
            name='Own glossary',
            scope='project',
            scope_id=project_id,
            entries=[GlossaryEntry(entry_id='own', headword='ཆོས', preferred='Dharma', phonetic='Chö')],
        ),
        'own-1',
    )
    assert phonetics.generate(source_id, 1).output_text == 'Shared.'
    with w.repo.transaction() as db:
        w.repo.save_setting(
            db, project_id, 'glossary_selection', {'schema_version': 1, 'collection_id': 'policy_own'}, 0
        )
    assert [entry['entry_id'] for entry in policies.context(eid)['effective']['entries']] == ['own']
    with w.repo.connection() as db:
        assert [
            entry['entry_id'] for entry in phonetics.exceptions(db, project_id, source_id)['entries']
        ] == ['own']
    assert phonetics.generate(source_id, 1).output_text == 'bö yik.'


def test_saving_a_collection_again_leaves_phonetics_current_until_a_phonetic_row_changes(work, segmented):
    w, _, policies, _ = work
    phonetics = Phonetics(w)
    source_id = segmented['source_edition']['source_edition_id']
    project_id = segmented['project']['project_id']
    entry = GlossaryEntry(entry_id='e1', headword='བོད་ ཡིག', preferred='Tibetan text', phonetic='Böyik')

    def save(revision, **changes):
        value = PolicyInput(
            name='Names',
            scope='project',
            scope_id=project_id,
            expected_revision=revision,
            entries=[entry],
            **changes,
        )
        policies.save('p1', value, f'policy{revision}')

    save(0)
    generated = phonetics.generate(source_id, 1)
    assert generated.output_text == 'Böyik.'
    # Reworded guidelines raise the collection's revision; its phonetic row says what it said.
    save(1, guidelines=Guidelines(style='Prefer plain words.'))
    with w.repo.connection() as db:
        exceptions = phonetics.exceptions(db, project_id, source_id)
        snapshot = w.latest_source_snapshot(db, generated.text_version_id, 1)
        snapshot_ref = w.repo.reference(db, snapshot.token_snapshot_id)
        assert exceptions['entries'][0]['policy_revision'] == 2
        assert digest(json_bytes(exceptions)) != generated.exceptions_ref
        assert phonetics.made_from(db, generated, snapshot_ref, exceptions, digest(json_bytes(exceptions)))
    assert phonetics.generate(source_id, 1) == generated
    entry.phonetic = 'Another rendering'
    save(2)
    with w.repo.connection() as db:
        exceptions = phonetics.exceptions(db, project_id, source_id)
        assert not phonetics.made_from(
            db, generated, snapshot_ref, exceptions, digest(json_bytes(exceptions))
        )
    assert phonetics.generate(source_id, 1).output_text == 'Another rendering.'
