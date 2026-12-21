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
        assert matcher.currency(source) == s.policies.currency(snapshot, source)
        assert fallback.currency(source) == s.policies.currency(snapshot, source)


def test_compiled_snapshot_is_independent_of_later_mutations_and_cache_keys(library):
    s, _, _, _ = library
    snapshot = sample_snapshot()
    retained = deepcopy(snapshot)
    compiled = s.memory.compile_policy(snapshot)
    snapshot['entries'][0]['headword'] = 'Replacement'
    snapshot['guidelines'][0]['sections']['style'] = 'Changed style'
    later = s.memory.compile_policy(snapshot)
    assert later is not compiled
    assert compiled.currency('ababa') == s.policies.currency(retained, 'ababa')
    assert later.currency('ababa') == s.policies.currency(snapshot, 'ababa')
    assert not compiled.equivalent(later, 'ababa')
    # Reworded guidelines leave a compiled policy equivalent: only the exact comparison tells them apart.
    reworded = deepcopy(retained)
    reworded['guidelines'][0]['sections']['style'] = 'Changed style'
    assert compiled.equivalent(s.memory.compile_policy(reworded), 'ababa')
    assert s.policies.fingerprint(reworded, 'ababa') != s.policies.fingerprint(retained, 'ababa')


def test_warm_policy_and_similarity_caches_never_cache_ready_or_review_state(library, person_actor):
    s, p, eid, pair = library
    policy = s.policies.context(eid)['effective']
    before = s.memory.search('Tibetan', approximate=True, policy=policy)['entries'][0]
    assert not before['ready'] and not before['reviewed']
    s.editor.review(pair['pair_revision_id'], ReviewResponse(outcome='pass', findings=[]), 'human')
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'fixture-ready')
    reviewed = s.memory.search('Tibetan', approximate=True, policy=policy)['entries'][0]
    assert reviewed['ready'] and reviewed['reviewed'] and reviewed['was_ready']
    project_id = p['project']['project_id']
    reworded = PolicyInput(
        name='Changed policy fixture',
        scope='project',
        scope_id=project_id,
        guidelines={'style': 'Different current instructions'},
    )
    s.policies.save('changed-style', reworded, 'reword')
    # Reworded guidelines leave the Ready mark and the remembered translation as they were.
    kept = s.memory.search('Tibetan', approximate=True, policy=s.policies.context(eid)['effective'])
    assert kept['entries'][0]['ready'] and kept['entries'][0]['compatible_policy']
    source = s.editor.state(eid, 1)['segment']['source_text']
    s.policies.save(
        'changed-style',
        reworded.model_copy(
            update={
                'expected_revision': 1,
                'entries': [GlossaryEntry(entry_id='term', headword=source[:3], preferred='term')],
            }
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
    expected = matcher.currency('initial')
    for number in range(33000):
        assert matcher.currency(str(number)) == expected
    assert len(matcher.sources) == 32768
    assert matcher.currency('initial') == expected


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
    assert [check['code'] for check in plain] == ['DISCOURAGED_RENDERING']
    assert all('form' not in check for check in plain)
    named = s.policies.checks(snapshot, 'བོད་ཡིག', 'Tibetan texts.', forms=True)
    assert [check['form'] for check in named] == ['texts']
    assert [{key: value for key, value in check.items() if key != 'form'} for check in named] == plain
    # The entry's own rendering is never required: a plural, an allowed form or another wording raises
    # nothing, with or without forms. Only a rendering the entry discourages does.
    for english in ('Tibetan script.', 'Tibetan writings.', 'The letters of Tibet.'):
        assert s.policies.checks(snapshot, 'བོད་ཡིག', english) == []
        assert s.policies.checks(snapshot, 'བོད་ཡིག', english, forms=True) == []
