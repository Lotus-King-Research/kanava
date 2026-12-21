from copy import deepcopy
from random import Random

from test_research_memory import library as library

from kanava.contracts import GlossaryEntry, PolicyInput, ReadyInput, ReviewResponse
from kanava.policy_matching import PolicyMatcher


def sample_snapshot():
    words = ['a', 'ab', 'aba', 'ba', '[a]', 'a+b', 'བོད་', 'e\u0301', '🪷']
    rng = Random(1729)
    words += [''.join(rng.choices('abcབོད་🪷', k=rng.randint(1, 8))) for _ in range(140)]
    entries = [
        {
            **GlossaryEntry(
                entry_id=f'term-{i}', headword=word, preferred=f'Rendering {i}', aliases=['', word + 'x']
            ).model_dump(),
            'precedence': i % 3,
            'collection_id': 'retained',
            'collection_revision': 1,
        }
        for i, word in enumerate(words)
    ]
    return {
        'entries': entries,
        'baseline': {'fidelity': 'exact'},
        'target_language': 'en',
        'guidelines': [{'precedence': 0, 'sections': {'style': 'A retained style'}}],
    }


def test_compiled_and_fallback_matchers_equal_literal_policy_contract(library):
    s, _, _, _ = library
    snapshot = sample_snapshot()
    matcher, fallback = PolicyMatcher(snapshot), PolicyMatcher(snapshot)
    fallback.gate = None
    rng = Random(821)
    sources = ['ababa [a] a+b 🪷 e\u0301 བོད་', '', 'does not match these Tibetan terms']
    sources += [''.join(rng.choices('abcd[]+བོད་🪷e\u0301 ', k=100)) for _ in range(300)]
    for source in sources:
        expected = s.policies.applicable(snapshot, source)
        assert matcher.applicable(source) == expected
        assert fallback.applicable(source) == expected
        assert matcher.fingerprint(source) == s.policies.fingerprint(snapshot, source)
        assert fallback.fingerprint(source) == s.policies.fingerprint(snapshot, source)


def test_compiled_snapshot_is_independent_of_later_mutations_and_cache_keys(library):
    s, _, _, _ = library
    snapshot = sample_snapshot()
    retained = deepcopy(snapshot)
    compiled = s.memory.compile_policy(snapshot)
    snapshot['entries'][0]['headword'] = 'Replacement'
    snapshot['guidelines'][0]['sections']['style'] = 'Changed style'
    later = s.memory.compile_policy(snapshot)
    assert later is not compiled
    assert compiled.fingerprint('ababa') == s.policies.fingerprint(retained, 'ababa')
    assert later.fingerprint('ababa') == s.policies.fingerprint(snapshot, 'ababa')
    assert not compiled.equivalent(later, 'ababa')


def test_warm_policy_and_similarity_caches_never_cache_ready_or_review_state(library, person_actor):
    s, p, eid, pair = library
    policy = s.policies.context(eid)['effective']
    before = s.memory.search('Tibetan', approximate=True, policy=policy)['entries'][0]
    assert not before['ready'] and not before['reviewed']
    s.editor.review(pair['pair_revision_id'], ReviewResponse(outcome='pass', findings=[]), 'human')
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'fixture-ready')
    reviewed = s.memory.search('Tibetan', approximate=True, policy=policy)['entries'][0]
    assert reviewed['ready'] and reviewed['reviewed'] and reviewed['was_ready']
    s.policies.save(
        'changed-style',
        PolicyInput(
            name='Changed policy fixture',
            scope='project',
            scope_id=p['project']['project_id'],
            guidelines={'style': 'Different current instructions'},
        ),
        'change',
    )
    outdated = s.memory.search('Tibetan', approximate=True, policy=policy)['entries'][0]
    assert not outdated['ready'] and outdated['was_ready'] and outdated['compatible_policy']
    current = s.policies.context(eid)['effective']
    fresh = s.memory.search('Tibetan', approximate=True, policy=current)['entries'][0]
    assert not fresh['compatible_policy'] and not fresh['ready']


def test_policy_cache_is_bounded_without_truncating_matching():
    matcher = PolicyMatcher({'entries': [], 'baseline': {}, 'target_language': 'en', 'guidelines': []})
    expected = matcher.fingerprint('initial')
    for number in range(33000):
        assert matcher.fingerprint(str(number)) == expected
    assert len(matcher.sources) == 32768
    assert matcher.fingerprint('initial') == expected


def test_glossary_checks_name_their_rendering_only_when_asked(library):
    (
        """The Review tab asks which rendering a check is about; model requests and retained records keep """
        "their shape (#393)."
    )
    s, _, _, _ = library
    entries = [
        {
            **GlossaryEntry(
                entry_id='term-text',
                headword='ཡིག',
                preferred='text',
                allowed=['script'],
                discouraged=['texts'],
            ).model_dump(),
            'precedence': 0,
            'collection_id': 'retained',
            'collection_revision': 1,
        }
    ]
    snapshot = {
        'entries': entries,
        'baseline': {'fidelity': 'exact'},
        'target_language': 'en',
        'guidelines': [],
    }
    plain = s.policies.checks(snapshot, 'བོད་ཡིག', 'Tibetan texts.')
    assert [check['code'] for check in plain] == ['TERMINOLOGY_REVIEW', 'DISCOURAGED_RENDERING']
    assert all('form' not in check for check in plain)
    named = s.policies.checks(snapshot, 'བོད་ཡིག', 'Tibetan texts.', forms=True)
    assert [check['form'] for check in named] == ['text', 'texts']
    assert [{key: value for key, value in check.items() if key != 'form'} for check in named] == plain
    # An allowed rendering satisfies the entry, with or without forms.
    assert s.policies.checks(snapshot, 'བོད་ཡིག', 'Tibetan script.') == []
    assert s.policies.checks(snapshot, 'བོད་ཡིག', 'Tibetan script.', forms=True) == []


def glossary_snapshot(*rows):
    return {
        'entries': [
            {
                **GlossaryEntry(entry_id=f'term-{i}', headword=headword, preferred=preferred).model_dump(),
                'precedence': 0,
                'collection_id': 'retained',
                'collection_revision': 1,
            }
            for i, (headword, preferred) in enumerate(rows)
        ],
        'baseline': {'fidelity': 'exact'},
        'target_language': 'en',
        'guidelines': [],
    }


def flagged(s, snapshot, source, target):
    return [check['headword'] for check in s.policies.checks(snapshot, source, target)]


def test_a_whole_expression_governs_its_own_occurrence(library):
    s, _, _, _ = library
    snapshot = glossary_snapshot(('སེམས་', 'ordinary mind'), ('རླུང་', 'wind'), ('རླུང་སེམས་', 'wind-mind'))
    assert flagged(s, snapshot, 'རླུང་སེམས་ནི།', 'This is wind-mind.') == []
    # Its parts do not stand in for it.
    assert flagged(s, snapshot, 'རླུང་སེམས་ནི།', 'The ordinary mind of wind.') == ['རླུང་སེམས་']
    # A part that also stands alone is still checked.
    assert flagged(s, snapshot, 'སེམས་དང་རླུང་སེམས་', 'Mind and wind-mind.') == ['སེམས་']
    assert flagged(s, snapshot, 'སེམས་དང་རླུང་སེམས་', 'Ordinary mind and wind-mind.') == []
    # Matching still feeds the policy fingerprint and the listed glossary entries unchanged.
    assert [e['headword'] for e in s.policies.applicable(snapshot, 'རླུང་སེམས་')] == ['སེམས་', 'རླུང་', 'རླུང་སེམས་']


def test_crossing_terms_are_read_the_way_the_translation_reads_them(library):
    s, _, _, _ = library
    snapshot = glossary_snapshot(
        ('ཀྱེ་', 'O'), ('ཀྱེ་མ་', 'Ah'), ('རིག་པ་', 'awareness'), ('མ་རིག་པ་', 'ignorance')
    )
    assert flagged(s, snapshot, 'ཀྱེ་མ་རིག་པ་', 'Ah, awareness!') == []
    assert flagged(s, snapshot, 'ཀྱེ་མ་རིག་པ་', 'O ignorance!') == []
    # Neither reading is met: the leftmost longest is reported.
    assert flagged(s, snapshot, 'ཀྱེ་མ་རིག་པ་', 'Listen to knowing.') == ['ཀྱེ་མ་', 'རིག་པ་']
    # A shorter term is not chosen where the longer one has room to stand.
    assert flagged(s, snapshot, 'ཀྱེ་མ་རིག་པ་', 'O awareness!') == ['ཀྱེ་མ་']


def test_literal_matching_still_meets_prefixed_stems_and_particles(library):
    s, _, _, _ = library
    snapshot = glossary_snapshot(('སྒོམ་', 'meditation'), ('བླ་མ', 'lama'))
    assert flagged(s, snapshot, 'བསྒོམ་པའི་ཤེས་རབ།', 'The discerning knowing of cultivation.') == ['སྒོམ་']
    assert flagged(s, snapshot, 'བླ་མའི་ཐུགས།', "The teacher's mind.") == ['བླ་མ']
    # A term that is only a tsheg has no span to compare and stays checked.
    assert flagged(s, glossary_snapshot(('་', 'mark')), 'བླ་མའི་ཐུགས།', 'Nothing.') == ['་']


def test_entries_sharing_a_headword_are_each_checked(library):
    s, _, _, _ = library
    snapshot = glossary_snapshot(('ལྟ་སྟངས་', 'gaze'), ('ལྟ་སྟངས་', 'way of looking'))
    assert flagged(s, snapshot, 'ལྟ་སྟངས་ནི།', 'The gaze.') == ['ལྟ་སྟངས་']
    assert [c['entry_id'] for c in s.policies.checks(snapshot, 'ལྟ་སྟངས་ནི།', 'Nothing.')] == [
        'term-0',
        'term-1',
    ]


def test_a_long_run_of_crossing_terms_falls_back_to_longest_first(library):
    s, _, _, _ = library
    syllables = [f'{chr(0x0F40 + i)}་' for i in range(16)]
    snapshot = glossary_snapshot(
        *((a + b, f'pair{i}') for i, (a, b) in enumerate(zip(syllables, syllables[1:], strict=False)))
    )
    source = ''.join(syllables)
    assert flagged(s, snapshot, source, 'Nothing.') == [
        a + b for a, b in zip(syllables[::2], syllables[1::2], strict=True)
    ]
    target = ' '.join(f'pair{i}' for i in range(0, 15, 2))
    assert flagged(s, snapshot, source, target) == []
