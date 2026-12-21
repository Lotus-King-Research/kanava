"""A review runs for a new translation and after that only when asked. A person's own edit starts none, and
neither does a change of guideline text, which also leaves reviews and Ready marks as they are; a passage's
review is asked for in the passage, an edition's with Review again."""

from uuid import uuid4

import pytest

from tests.test_policy_backfill import TERMS, change, checking, finish, policy_reviews, project
from tests.test_policy_notice import index, review_again
from tests.test_switch_backfill import app as app
from tests.test_switch_backfill import jobs, settle, toggle

AGENT = {'X-Kanava-Client': 'agent-cli'}


def state(client, edition_id, segment=1):
    return client.get(f'/api/editions/{edition_id}/segments/{segment}').raise_for_status().json()


def edit(client, services, edition_id, text, *, headers=None, segment=1):
    """Save and accept new wording through the API: as a person, or as an agent when the headers say so."""
    passage = f'/api/editions/{edition_id}/segments/{segment}'
    before = state(client, edition_id, segment)
    saved = client.put(
        passage + '/draft',
        headers=headers,
        json={
            'operation_id': str(uuid4()),
            'client_id': 'test',
            'expected_sequence': before['draft']['sequence'] if before['draft'] else 0,
            'expected_parent_revision': before['head']['revision'],
            'text': text,
            'alignment': before['head']['alignment'],
        },
    )
    assert saved.status_code == 200, saved.text
    accepted = client.post(
        passage + '/commit',
        headers=headers,
        json={
            'operation_id': str(uuid4()),
            'expected_sequence': saved.json()['sequence'],
            'expected_parent_revision': before['head']['revision'],
            'reason': 'Revised.',
        },
    )
    assert accepted.status_code == 200, accepted.text
    return accepted.json()['revision']


def ask(client, edition_id, segment=1, operation=None):
    return client.post(
        f'/api/editions/{edition_id}/segments/{segment}/review',
        headers={'X-Operation-Id': operation or str(uuid4())},
    )


def reviews_of(services, project_id, pair):
    return [
        job
        for job in jobs(services, project_id, 'review')
        if job['payload']['pair_revision_id'] == pair['pair_revision_id']
    ]


def test_a_persons_edit_starts_no_review_and_asking_reviews_that_passage(app):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    first = state(client, eid)
    assert first['reviews'] and first['review_request'] is None, 'The fixture reviews each translation.'

    revised = edit(client, services, eid, 'Tibetan words.')
    assert reviews_of(services, pid, revised) == []
    settle(services.pipeline)
    edited = state(client, eid)
    assert edited['head']['revision'] == 2 and edited['reviews'] == []
    assert edited['review_request'] == 'available'
    # The other passage keeps its review and offers nothing.
    assert state(client, eid, 2)['review_request'] is None

    operation = str(uuid4())
    asked = ask(client, eid, operation=operation)
    assert asked.status_code == 200 and asked.json() == {'queued': True}, asked.text
    assert ask(client, eid, operation=operation).json() == {'queued': True}
    assert [job['state'] for job in reviews_of(services, pid, revised)] == ['queued']
    assert state(client, eid)['review_request'] == 'waiting'
    # Asked again while it waits, it queues nothing twice.
    assert ask(client, eid).json() == {'queued': False}
    assert len(reviews_of(services, pid, revised)) == 1

    settle(services.pipeline)
    reviewed = state(client, eid)
    assert [review['reviewer_kind'] for review in reviewed['reviews']] == ['ai']
    assert reviewed['review_request'] is None
    # It has its review now: asking once more reuses it.
    assert ask(client, eid).json() == {'queued': False}
    assert len(reviews_of(services, pid, revised)) == 1


def test_wording_an_agent_accepts_is_still_reviewed(app):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    revised = edit(client, services, eid, 'Tibetan words.', headers=AGENT)
    assert [job['state'] for job in reviews_of(services, pid, revised)] == ['queued']
    assert state(client, eid)['review_request'] == 'waiting'
    settle(services.pipeline)
    assert [review['reviewer_kind'] for review in state(client, eid)['reviews']] == ['ai']


def test_asking_follows_auto_review_and_needs_an_accepted_translation(app):
    client, services = app
    pid, eid = project(client, TERMS)
    missing = ask(client, eid)
    assert missing.status_code >= 400 and missing.json()['code'] == 'TRANSLATION_MISSING', missing.text
    settle(services.pipeline)
    edit(client, services, eid, 'Tibetan words.')
    toggle(client, pid, 'auto_review', False)
    assert state(client, eid)['review_request'] is None
    refused = ask(client, eid)
    assert refused.status_code >= 400 and refused.json()['code'] == 'AUTO_REVIEW_OFF', refused.text
    assert [job for job in jobs(services, pid, 'review') if job['state'] == 'queued'] == []


def mark_ready(client, edition_id, segment=1):
    done = client.post(
        f'/api/editions/{edition_id}/segments/{segment}/ready',
        headers={'X-Operation-Id': str(uuid4())},
        json={
            'revision': state(client, edition_id, segment)['head']['revision'],
            'acknowledge_findings': True,
        },
    )
    assert done.status_code == 200, done.text


def test_rewording_the_guidelines_leaves_reviews_and_ready_marks_as_they_are(app):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    mark_ready(client, eid)
    before = index(client, eid)
    assert state(client, eid)['ready'] and before['counts']['ready'] == 1

    change(client, pid, style='Use plain English.')
    # Nothing is reviewed, and nothing went out of date: the Ready mark, the accepted wording, its review.
    assert checking(services, pid) == [] and policy_reviews(services, pid) == []
    settle(services.pipeline)
    marked = state(client, eid)
    assert marked['ready'] and not marked['needs_policy_review']
    assert marked['policy']['outdated'] is False
    review = marked['reviews'][-1]
    assert (review['policy_outdated'], review['policy_reworded'], review['policy_change']) == (
        False,
        True,
        None,
    )
    seen = index(client, eid)
    assert (seen['reviewed_before'], seen['policy_changes']) == (0, [])
    assert seen['counts'] == before['counts']
    workflow = client.get(f'/api/projects/{pid}/translation-workflow').raise_for_status().json()
    assert not any(b['code'] == 'AI_REVIEW_MISSING_OR_STALE' for b in workflow['blockers'])


def test_after_a_rewording_a_review_under_the_new_text_runs_for_the_passage_or_the_edition_that_asks(app):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    change(client, pid, style='Use plain English.')
    settle(services.pipeline)
    # Each passage can ask, because its review was made before the rewording.
    assert state(client, eid, 2)['review_request'] == 'available'
    assert ask(client, eid, 2).json() == {'queued': True}
    settle(services.pipeline)
    asked = state(client, eid, 2)
    assert asked['reviews'][-1]['policy_reworded'] is False and asked['review_request'] is None
    assert len(asked['reviews']) == 2, 'A new review was made, not the earlier one kept.'
    assert ask(client, eid, 2).json() == {'queued': False}

    # Review again reviews the rest of the edition under the new text and keeps the review just made.
    again = review_again(client, eid)
    assert again.status_code == 200, again.text
    finish(services.pipeline.backfills)
    assert len(policy_reviews(services, pid)) == 1
    settle(services.pipeline)
    assert state(client, eid)['reviews'][-1]['policy_reworded'] is False
    assert state(client, eid)['review_request'] is None
    assert review_again(client, eid).status_code == 200
    finish(services.pipeline.backfills)
    assert len(policy_reviews(services, pid)) == 1


@pytest.mark.parametrize('with_guidelines', [False, True])
def test_a_glossary_term_still_reviews_its_own_passages_whatever_the_guidelines_say(app, with_guidelines):
    client, services = app
    pid, eid = project(client, TERMS)
    settle(services.pipeline)
    change(client, pid, style='Use plain English.' if with_guidelines else '', terms=['བོད'])
    (check,) = checking(services, pid)
    (entry,) = check['payload']['editions']
    (changed,) = entry['changes']
    assert (entry['edition_id'], changed['global'], changed['terms']) == (eid, False, ['བོད'])
    finish(services.pipeline.backfills)
    # Only the passage whose Tibetan has the term is reviewed.
    queued = policy_reviews(services, pid)
    assert len(queued) == 1
    settle(services.pipeline)
    assert state(client, eid)['reviews'][-1]['policy_outdated'] is False
    # The other passage's review stays current: the guideline wording puts nothing out of date.
    assert index(client, eid)['reviewed_before'] == 0
    assert state(client, eid, 2)['reviews'][-1]['policy_reworded'] is with_guidelines
