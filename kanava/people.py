(
    """Who did something in a project other people can open too, named for the person asking (#400).\n"""
    "\n"
    "Hosted Kanava keeps the account every event was made under (storage.Repository.event). A shared "
    "project's screens name\n"
    "another person by username and keep \"You\" for the person asking, so an answer gains a `<role>"
    "_username` field only\n"
    "where some other person acted: their username, or null once that person can no longer open the project. "
    "Local Kanava,\n"
    "the asker's own work and the work of an agent, the AI or an import gain nothing. An agent's reopening "
    "of a passage is\n"
    "the agent's, named by the label of its hosted grant (`agent_label`) while that grant's account can open "
    "the project\n"
    "(#399). No account id, and nothing about an account but the username of someone who can open the "
    "project and the\n"
    "labels of their agents, leaves this module."
)

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from contextlib import contextmanager

from .integrity import digest, json_bytes
from .storage import AUDIT_ACCOUNT, KANAVA_AUTOMATION

PERSON = (
    'local-user'  # The actor of a person's own request; agents, workers and imports act under other names.
)
_EDITION_KINDS = (
    'draft.saved',
    'translation.accepted',
    'points.decided',
    'proposal.accepted',
    'proposal.declined',
)
_EDITIONS = 64  # Editions whose people one library keeps in memory at a time.
_lock = threading.Lock()
_EVENT = 'SELECT a.content FROM events e JOIN artifacts a ON a.hash=e.artifact_ref WHERE '


def _subjects(kind, data):
    """
    What an event saved or decided, each with whether it was decided (a withdrawn point decision was not).
    """
    if kind == 'draft.saved':
        return [(('draft', data.get('segment_id'), data.get('sequence')), True)]
    if kind == 'translation.accepted':
        return [(('pair', data.get('pair_revision_id')), True)]
    if kind == 'points.decided':
        return [
            (('point', data.get('segment_id'), change.get('point_id')), change.get('decision') is not None)
            for change in data.get('changes', [])
        ]
    return [(('proposal', data.get('proposal_id')), True)]


class People:
    """The people one request may see named in one project, read through one connection."""

    def __init__(self, repo, db, project_id):
        self.repo, self.db = repo, db
        # An event with no account is the library owner's; a library without one (local Kanava) names nobody
        # by it.
        self.asker, self.owner = AUDIT_ACCOUNT.get(), getattr(repo, 'account_id', None)
        self.members = repo.project_people(project_id)

    def name(self, item, role, account):
        """
        Name the person of `account` in item[role + '_username'], unless that is the asker, who stays You.
        """
        if account and account != self.asker:
            item[role + '_username'] = self.members.get(account)
        return item

    def mark(self, item, role, event):
        """Name whoever made `event`, when a person made it."""
        if event and event.get('actor') == PERSON:
            self.name(item, role, event.get('account_id') or self.owner)
        return item

    def _event(self, sql, args):
        row = self.db.execute(_EVENT + sql, args).fetchone()
        return json.loads(row[0]) if row else None

    def edition(self, edition_id):
        (
            """Whose each draft save, accepted revision, point decision and suggestion decision of an """
            "edition is. Saves and\n"
            "revisions are kept only where someone other than the library's owner made them; decisions keep "
            "their account,\n"
            "or None where no person made them. Read once, then only what was added since; a library "
            "replaced since (a\n"
            "restore) is read anew."
        )
        cache = self.repo.__dict__.setdefault('_edition_people', OrderedDict())
        with _lock:
            last, last_id, marks = cache.pop(edition_id, None) or (0, None, {})
            if last:
                row = self.db.execute('SELECT event_id FROM events WHERE sequence=?', (last,)).fetchone()
                if row is None or row[0] != last_id:
                    last, last_id, marks = 0, None, {}
            rows = self.db.execute(
                f'''SELECT e.sequence,e.event_id,e.kind,a.content FROM events e
                JOIN artifacts a ON a.hash=e.artifact_ref WHERE e.entity_id=? AND e.sequence>?
                AND e.kind IN ({','.join('?' * len(_EDITION_KINDS))}) ORDER BY e.sequence''',
                (edition_id, last, *_EDITION_KINDS),
            )
            for sequence, event_id, kind, content in rows:
                last, last_id, data = sequence, event_id, json.loads(content)
                person = data.get('account_id') or self.owner if data.get('actor') == PERSON else None
                for key, decided in _subjects(kind, data):
                    if key[0] in ('point', 'proposal'):
                        marks[key] = person if decided else None
                    elif person and person != self.owner:
                        marks[key] = person
                    else:
                        marks.pop(key, None)
            cache[edition_id] = (last, last_id, marks)
            while len(cache) > _EDITIONS:
                cache.popitem(last=False)
            return marks

    def note(self, note):
        """Who wrote a note or reply: the person whose request first saved it."""
        if note.get('actor') == PERSON:
            self.mark(
                note,
                'author',
                self._event(
                    "e.entity_id=? AND e.kind='annotation.saved' ORDER BY e.sequence LIMIT 1",
                    (note['annotation_id'],),
                ),
            )
        return note

    def reviews(self, reviews, pair_id):
        """Who made each person's review of a revision (Ready records one)."""
        for review in reviews:
            if review.get('reviewer_kind') == 'human':
                self.mark(
                    review,
                    'reviewer',
                    self._event(
                        "e.entity_id=? AND e.kind='review.created' "
                        "AND json_extract(a.content,'$.review_event_id')=?",
                        (pair_id, review.get('review_event_id')),
                    ),
                )
        return reviews

    def ready_events(self, events):
        (
            """Who marked a revision Ready or reopened it: another person by username, and an agent, never """
            "a person, by\n"
            "its grant's label where the grant's account can open the project (#399)."
        )
        grant = getattr(self.repo, 'agent_grant', None)
        for event in events:
            if event.get('by') == 'human':
                self.mark(event, 'by', self._event('e.event_id=?', (event['event_id'],)))
            elif event.get('by') == 'agent' and event.get('credential_id') and grant:
                found = grant(event['credential_id'])
                if found and found['account_id'] in self.members:
                    event['agent_label'] = found['label']
        return events

    def golden(self, preparation_id):
        """
        Whose each recorded reading, added reading and review of the choices of a Golden Edition preparation
        is: the account of the save that recorded that exact decision or added that reading, keyed
        ('decision', site, digest), ('reading', reading id, digest) or ('review', digest), or None where no
        person saved it. Read once, then only what was saved since; a
        library replaced since (a restore) is read anew.
        """
        cache = self.repo.__dict__.setdefault('_golden_people', OrderedDict())
        # A cold history must not hold up Translate or another library.
        with self.repo.__dict__.setdefault('_golden_people_lock', threading.Lock()):
            last, last_id, held, marks = cache.pop(preparation_id, None) or (0, None, {}, {})
            if last:
                row = self.db.execute('SELECT event_id FROM events WHERE sequence=?', (last,)).fetchone()
                if row is None or row[0] != last_id:
                    last, last_id, held, marks = 0, None, {}, {}
            rows = self.db.execute(
                '''SELECT e.sequence,e.event_id,a.content FROM events e
                JOIN artifacts a ON a.hash=e.artifact_ref WHERE e.entity_id=?
                AND e.kind='golden_preparation.saved' AND e.sequence>? ORDER BY e.sequence''',
                (preparation_id, last),
            )
            for sequence, event_id, content in rows:
                last, last_id, data = sequence, event_id, json.loads(content)
                person = data.get('account_id') or self.owner if data.get('actor') == PERSON else None
                draft = self.repo.load(self.db, data['record_id'])
                saved = {('decision', key): value for key, value in draft.get('decisions', {}).items()}
                # An added reading never changes: the save that first holds it added it.
                for reading in draft.get('added_readings', []):
                    saved[('reading', reading['reading_id'])] = reading['reading_id']
                if draft.get('review'):
                    saved[('review',)] = draft['review']
                # Each save repeats every earlier choice. Only a change needs a new attribution.
                for key, value in saved.items():
                    if held.get(key) != value:
                        marks[(*key, digest(json_bytes(value)))] = person
                held = saved
            cache[preparation_id] = (last, last_id, held, marks)
            while len(cache) > _EDITIONS:
                cache.popitem(last=False)
            return marks


@contextmanager
def people(services, project_id=None, edition_id=None):
    (
        """The project's people as this request may see them named, or None where Kanava names no one: """
        "local Kanava, whose\n"
        "library has no people, and a request no signed-in account made."
    )
    repo = services.workspace.repo
    if not (AUDIT_ACCOUNT.get() and getattr(repo, 'project_people', None)):
        yield None
        return
    with repo.connection() as db:
        if project_id is None:
            project_id = services.workspace.edition(db, edition_id).project_id
        yield People(repo, db, project_id)


def name_notes(services, project_id, notes):
    """Name who wrote each note of a thread list or a thread's replies."""
    with people(services, project_id=project_id) as found:
        for note in notes:
            if found:
                found.note(note)
            if note.get('actor') == KANAVA_AUTOMATION and 'Final edit' in note.get('tags', []):
                # The existing thread renderer uses this role with the Final edit tag to display Editor.
                note.update(actor='agent', audit_actor=KANAVA_AUTOMATION)
    return notes


def name_state(services, edition_id, state):
    """Name who marked a passage Ready, kept the wording on its points and settled its suggestions."""
    with people(services, edition_id=edition_id) as found:
        if not found:
            return state
        segment_id = state['segment']['segment_id']
        if state.get('ready_at'):
            row = found.db.execute(
                'SELECT event_id FROM ready WHERE edition_id=? AND segment_id=?', (edition_id, segment_id)
            ).fetchone()
            found.mark(state, 'ready_by', found._event('e.event_id=?', (row[0],)) if row else None)  # noqa: SLF001
        settled = [
            p
            for p in state.get('proposals', [])
            if p.get('state') == 'declined' or p.get('state') == 'accepted' and p.get('decided_by') == 'human'
        ]
        decided = [p for p in state.get('points') or [] if (p.get('decision') or {}).get('actor') == PERSON]
        if settled or decided:
            marks = found.edition(edition_id)
            for proposal in settled:
                found.name(
                    proposal, 'decided_by', marks.get(('proposal', proposal['proposal_id']), found.owner)
                )
            for point in decided:
                # A copy: the decision is the points record's own (passage_points.py).
                point['decision'] = found.name(
                    {**point['decision']},
                    'actor',
                    marks.get(('point', segment_id, point['point_id']), found.owner),
                )
    return state


def name_history(services, edition_id, revisions):
    """Name who made each person's review and Ready decision among a passage's accepted revisions."""
    with people(services, edition_id=edition_id) as found:
        if found:
            for revision in revisions:
                found.reviews(revision.get('reviews', []), revision['pair_revision_id'])
                found.ready_events(revision.get('ready_events', []))
    return revisions


def name_versions(services, edition_id, segment_id, versions, written):
    """Name who wrote and who saved each version a person wrote or saved. A version that kept its text keeps
    the author of the version that wrote it (`written`); an accepted checkpoint was saved by whoever accepted
    the revision. A version is in the edition that held its passage then: others may have been split or merged
    since."""
    with people(services, edition_id=edition_id) as found:
        if not found or not any('reviewer' in (v['author'], v['saved_by']) for v in versions):
            return versions
        db = found.db

        def saver(place, record_id, kind, sequence, activity):
            marks = found.edition(place[0])
            if kind == 'accepted':
                return marks.get(('pair', record_id), found.owner)
            account = marks.get(('draft', place[1], sequence))
            if account is None and activity == 'Accepted checkpoint':
                base = found.repo.load(db, record_id).get('base_revision')
                pair = db.execute(
                    'SELECT id FROM revisions WHERE edition_id=? AND segment_id=? AND revision=?',
                    (*place, base),
                ).fetchone()
                account = marks.get(('pair', pair[0])) if pair else None
            return account or found.owner

        for version in versions:
            if version['saved_by'] == 'reviewer':
                found.name(
                    version,
                    'saved_by',
                    saver(
                        (version['translation_edition_id'], version['segment_id']),
                        version['record_id'],
                        version['kind'],
                        version['draft_sequence'],
                        version['activity'],
                    ),
                )
            if version['author'] != 'reviewer':
                continue
            if version['text_changed'] and version['saved_by'] == 'reviewer':
                if 'saved_by_username' in version:
                    version['author_username'] = version['saved_by_username']
                continue
            row = written(db, edition_id, segment_id, version['cursor'])
            if row is None:
                continue
            record = found.repo.load(db, row['record_id'])
            found.name(
                version,
                'author',
                saver(
                    (row['edition_id'], row['segment_id']),
                    row['record_id'],
                    'accepted' if 'target_text' in record else 'draft',
                    record.get('sequence'),
                    row['activity'],
                ),
            )
    return versions


def name_golden(services, project_id, preparation_id, decisions, review=None, readings=()):
    """
    Name who recorded each Golden Edition reading ({site: decision or None}), who added each of `readings`
    (an added reading's `added`) and who confirmed the review of the choices, where a person did: another
    person of a shared project by username (`actor_username`, null once they can no longer open the
    project), never the person asking, who stays You. The person is the account of the save that recorded
    that exact decision or added that reading, as its event keeps it; no account id leaves here.
    """
    items = {('decision', key): (item, item) for key, item in decisions.items() if item}
    if review:
        items[('review',)] = (review, review)
    for item in readings:
        items[('reading', item['reading_id'])] = (item, item['reading_id'])
    items = {key: pair for key, pair in items.items() if pair[0].get('actor') == PERSON}
    if not (items and project_id):
        return decisions
    with people(services, project_id=project_id) as found:
        if found:
            marks = found.golden(preparation_id)
            for key, (item, signed) in items.items():
                found.name(item, 'actor', marks.get((*key, digest(json_bytes(signed)))) or found.owner)
    return decisions
