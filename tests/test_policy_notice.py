(
    """Weak spots T6: a change of instructions is said once for the edition, with the way to review its """
    "passages again;\n"
    "a passage says it only when its own glossary terms changed. The rule for when a review is current is "
    "unchanged."
)

from uuid import uuid4

from kanava.passages import changed_terms, policy_change, policy_delta, policy_parts
from tests.test_policy_backfill import TERMS, checking, finish, project
from tests.test_switch_backfill import app as app
from tests.test_switch_backfill import settle, toggle


def entry(headword, preferred='Term'):
    return {
        'entry_id': 'term',
        'collection_id': 'collection',
        'collection_revision': 1,
        'headword': headword,
        'aliases': [],
        'preferred': preferred,
    }


def policy(**changes):
    return {
        'baseline': 'Preserve the meaning.',
        'target_language': 'en',
        'reference_dictionaries': None,
        'guidelines': [],
        'entries': [entry('བོད')],
        **changes,
    }


def index(client, edition_id):
    response = client.get(f'/api/editions/{edition_id}/reading-index')
    assert response.status_code == 200, response.text
    return response.json()


def review_again(client, edition_id, operation=None):
    return client.post(
        f'/api/editions/{edition_id}/review-again', headers={'X-Operation-Id': operation or str(uuid4())}
    )


def test_what_changed_tells_a_passage_its_own_terms_apart_from_the_instructions_for_every_passage():
    before = policy()
    assert policy_parts(before, policy()) == [] and policy_delta(before, policy()) == (False, ())
    dictionaries = policy(reference_dictionaries={'instruction': 'Use the glossary.'})
    assert policy_parts(before, dictionaries) == ['dictionaries'] and policy_delta(before, dictionaries) == (
        True,
        (),
    )
    guidelines = policy(guidelines=[{'precedence': 1, 'sections': {'style': 'Plain.'}}])
    assert policy_parts(before, guidelines) == ['guidelines']
    glossary = policy(entries=[entry('བོད', preferred='Tibet')])
    assert policy_parts(before, glossary) == [] and changed_terms(before, glossary) == ('བོད',)
    assert policy_delta(before, glossary) == (False, ('བོད',))
    # A passage hears of the terms in its own Tibetan; a change for every passage is the edition's to say.
    assert policy_change(before, glossary, 'བོད་ ཡིག།') == {'parts': [], 'terms': ['བོད']}
    assert policy_change(before, glossary, 'ཆོས་ ཡིག།') == {'parts': [], 'terms': []}
    both = policy(
        entries=[entry('བོད', preferred='Tibet')], reference_dictionaries={'instruction': 'Use the glossary.'}
    )
    assert policy_change(before, both, 'བོད་ ཡིག།') == {'parts': ['dictionaries'], 'terms': ['བོད']}


def test_instructions_changed_without_a_save_are_told_once_and_review_again_takes_them_up(app, monkeypatch):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    assert services.editor.state(eid, 1)['reviews'], 'The fixture reviews each translated passage.'
    assert (index(client, eid)['reviewed_before'], index(client, eid)['policy_changes']) == (0, [])
    # A new default changes the instructions for every passage, and no save starts a check of its own: the
    # case the weak spots review found, where every passage showed the same warning and none could be sent
    # back.
    monkeypatch.setattr('kanava.policies.BASELINE', 'Preserve the meaning; prefer plain English.')
    seen = index(client, eid)
    assert (seen['reviewed_before'], seen['policy_changes']) == (2, ['baseline'])
    # Contents reads the count again on its own after a change, without the passages.
    counts = client.get(f'/api/editions/{eid}/reading-index', params={'items': 'false'}).json()
    assert counts['items'] == [] and (
        counts['reviewed_before'],
        counts['policy_changes'],
        counts['counts'],
    ) == (2, ['baseline'], seen['counts'])
    review = services.editor.state(eid, 1)['reviews'][-1]
    assert review['policy_outdated'] and review['policy_change'] == {'parts': ['baseline'], 'terms': []}
    # Review again starts the same check a glossary or guidelines save does; asked twice, it queues nothing
    # twice.
    operation = str(uuid4())
    first = review_again(client, eid, operation)
    assert first.status_code == 200, first.text
    assert review_again(client, eid, operation).json() == first.json()
    assert [job['id'] for job in checking(services, pid)] == [first.json()['job_id']]
    finish(services.pipeline.backfills)
    settle(services.pipeline)
    seen = index(client, eid)
    assert (seen['reviewed_before'], seen['policy_changes']) == (0, [])
    assert services.editor.state(eid, 1)['reviews'][-1]['policy_outdated'] is False


def test_review_again_follows_auto_review(app, monkeypatch):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    toggle(client, pid, 'auto_review', False)
    monkeypatch.setattr('kanava.policies.BASELINE', 'Preserve the meaning; prefer plain English.')
    refused = review_again(client, eid)
    assert refused.status_code >= 400 and refused.json()['code'] == 'AUTO_REVIEW_OFF', refused.text
    assert checking(services, pid) == []
    assert index(client, eid)['reviewed_before'] == 2
