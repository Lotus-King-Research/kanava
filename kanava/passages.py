"""Edition-bound passage search and lightweight, attributed review status."""

from __future__ import annotations

import json
import threading
from collections import Counter, OrderedDict
from contextlib import nullcontext

from .case_folding import matcher
from .errors import fail
from .integrity import digest, json_bytes
from .passage_points import answered as answered_points
from .passage_points import open_count, to_review

FILTERS = ('untranslated', 'draft', 'ai_findings', 'policy_updates', 'not_ready', 'ready')
# Each edition's current policy reference by policy inputs, with each retained snapshot's verdict per passage.
# The bar polls Ready progress, so a large glossary is read and compared again only after a policy or
# selection changes. Verdicts, not the changed terms (possibly a whole glossary), are kept between requests.
CURRENT_POLICY: OrderedDict[str, dict] = OrderedDict()
CURRENT_POLICY_LIMIT = 32
# Request threads share the cache: one lock makes finding, inserting and evicting an entry one step, so two
# requests never both evict for the same overflow.
CURRENT_POLICY_LOCK = threading.Lock()
VERDICT_LIMIT = 25_000
DELTA_LIMIT = 64
# The points still open on a revision accepted while every word was linked, by the record that counted them
# then. That count includes the notes on the revision's word links, which are no longer points, so the points
# of such a passage are read again: once for each record, kept here between requests.
LINKED_OPEN: OrderedDict[tuple, int] = OrderedDict()
LINKED_OPEN_LIMIT = 20_000
LINKED_OPEN_LOCK = threading.Lock()


def changed_for(delta, source):
    """Whether a policy change (every passage, or these terms) applies to one passage's source."""
    every_passage, terms = delta
    return every_passage or any(term in source for term in terms)


SCOPES = {'all', 'source', 'target', 'annotations'}
# The latest AI review of one pair revision, for the passage filter and the editor's gutter.
AI_REVIEW = """SELECT ar.content FROM events ev
    JOIN artifacts ea ON ea.hash=ev.artifact_ref
    JOIN records rr ON rr.id=json_extract(ea.content,'$.review_event_id')
    JOIN artifacts ar ON ar.hash=rr.artifact_ref
    WHERE ev.entity_id={revision} AND ev.kind='review.created'
      AND json_extract(ar.content,'$.reviewer_kind')='ai'
    ORDER BY ev.sequence DESC LIMIT 1"""
# An unaccepted draft that differs from the accepted head: the editor's Draft, which withholds Ready.
DIRTY = (
    "(d.record_id IS NOT NULL AND (h.record_id IS NULL OR\n"
    "    json_extract(d.data,'$.text') IS NOT v.target_text OR\n"
    "    json_extract(d.data,'$.source_token_snapshot_id') IS NOT json_extract(ha.content,"
    "'$.source_token_snapshot_id') OR\n"
    "    COALESCE(json_extract(d.data,'$.marks'),'[]') != COALESCE(json_extract(ma.content,'$.marks'),'[]')))"
)
# The passages of one edition that carry a Ready mark on their current accepted revision.
READY_MARKS = (
    """
    SELECT s.segment_id,s.source_text,h.record_id AS head_id,h.revision,hr.artifact_ref AS head_ref,
      """
    + DIRTY
    + """ AS dirty,
      rd.revision AS ready_revision,rd.ready,rd.policy_ref AS ready_policy,
      re.kind AS ready_kind,re.entity_id AS ready_edition,re.created_at AS ready_at,ra.content AS ready_event
    FROM ready rd
    JOIN heads h ON h.edition_id=rd.edition_id AND h.segment_id=rd.segment_id AND h.revision=rd.revision
    JOIN segments s ON s.text_version_id=? AND s.segment_id=rd.segment_id
    LEFT JOIN revisions v ON v.id=h.record_id
    LEFT JOIN records hr ON hr.id=h.record_id
    LEFT JOIN artifacts ha ON ha.hash=hr.artifact_ref
    LEFT JOIN drafts d ON d.edition_id=rd.edition_id AND d.segment_id=rd.segment_id
    LEFT JOIN records mr ON mr.id=h.record_id||'_marks'
    LEFT JOIN artifacts ma ON ma.hash=mr.artifact_ref
    LEFT JOIN events re ON re.event_id=rd.event_id
    LEFT JOIN artifacts ra ON ra.hash=re.artifact_ref
    WHERE rd.edition_id=? AND rd.ready=1"""
)


# What Ready asks a person to acknowledge on a revision, counted where the passage is marked (coherence review
# V5): the glossary and guideline checks retained when it was reviewed. A check against a glossary that
# changed since is the passage's policy update, which the policy_updates flag carries.
TERM_FINDINGS = """(SELECT COALESCE(json_array_length(json_extract(pa.content,'$.findings')),0)
    FROM records pr JOIN artifacts pa ON pa.hash=pr.artifact_ref WHERE pr.id='policy_check_'||{revision})"""


def finding_count(issues, review, checks=0):
    (
        """Findings on a revision: its translation issues, the latest AI review's findings, and `checks`, """
        "its retained\n"
        "glossary checks. A review that did not pass without naming a finding still counts as one."
    )
    if not review:
        return issues + checks
    return (
        issues
        + checks
        + len(review['findings'])
        + int(review['outcome'] != 'pass' and not review['findings'])
    )


def ai_findings(db, head, answered=None):
    (
        """The finding count for one head revision, as the passage filter, the gutter and Contents count """
        "it: everything\n"
        "Ready asks to acknowledge as a finding, and once someone answered the passage's points, those still "
        "open."
    )
    if not head:
        return 0
    review = db.execute(AI_REVIEW.format(revision='?'), (head['pair_revision_id'],)).fetchone()
    review = json.loads(review[0]) if review else None
    terms = (
        db.execute('SELECT ' + TERM_FINDINGS.format(revision='?'), (head['pair_revision_id'],)).fetchone()[0]
        or 0
    )
    counted = finding_count(len(head.get('translation_issues') or []), review, terms)
    if not answered or head['segment_id'] not in answered:
        return counted
    head_ref = db.execute(
        'SELECT artifact_ref FROM records WHERE id=?', (head['pair_revision_id'],)
    ).fetchone()[0]
    return to_review(answered, head['segment_id'], head_ref, review, counted)


def _count_waiting(waiting, row, authority):
    """A finding waits on an accepted passage until human Ready covers the wording on screen.

    A later policy change is a separate obligation, even when it withholds Ready in the index.
    """
    if row['head_id'] and (not authority or row['dirty']):
        waiting['count'] += 1
        if waiting['first'] is None:
            waiting['first'] = row['segment_id']


def human_ready(row, edition_id):
    """Whether a passage's Ready mark is a person's approval of its current accepted revision in this
    edition, retained with the policy it was given under. Agent work never counts as human Ready."""
    event = json.loads(row['ready_event']) if row['ready_event'] else {}
    return bool(
        row['ready']
        and row['head_id']
        and row['ready_revision'] == row['revision']
        and row['ready_kind'] == 'ready.changed'
        and row['ready_edition'] == edition_id
        and event.get('actor') == 'local-user'
        and event.get('ready') is True
        and event.get('segment_id') == row['segment_id']
        and event.get('revision') == row['revision']
        and event.get('pair_revision_ref') == row['head_ref']
        and event.get('policy_snapshot_ref') == row['ready_policy']
    )


# What a policy says to every passage, as Policies.fingerprint compares it; the glossary is compared term by
# term. Policies.currency leaves the guidelines out (policy_delta).
COMMON_PARTS = {
    'baseline': lambda value: value['baseline'],
    'language': lambda value: value['target_language'],
    'dictionaries': lambda value: value.get('reference_dictionaries'),
    'guidelines': lambda value: [
        {'precedence': g['precedence'], 'sections': g['sections']} for g in value['guidelines']
    ],
}
# How an edition's notice names what changed (weak spots T6), in the order it names them.
CHANGE_ORDER = ('glossary', 'guidelines', 'dictionaries', 'baseline', 'language')


def policy_parts(before, after):
    (
        """Which instructions for every passage differ between two policies: the baseline rules, the """
        "target language, the\n"
        "reference dictionaries or the guidelines."
    )
    return [
        part for part, value in COMMON_PARTS.items() if json_bytes(value(before)) != json_bytes(value(after))
    ]


def changed_terms(before, after):
    """The glossary terms (headwords and aliases) of the entries that differ between two policies."""
    entries = {}

    def counts(value):
        result = Counter()
        for entry in value['entries']:
            normalized = {
                k: v
                for k, v in entry.items()
                if k not in {'collection_revision', 'collection_id', 'entry_id'}
            }
            key = json_bytes(normalized)
            entries[key] = normalized
            result[key] += 1
        return result

    old, new = counts(before), counts(after)
    changed = [entries[key] for key in old.keys() | new.keys() if old[key] != new[key]]
    return tuple({term for entry in changed for term in [entry['headword'], *entry['aliases']] if term})


def policy_delta(before, after):
    """Compile the same applicable-policy difference as Policies.currency: what puts a decision out of date.
    Guideline wording does not, so it is no part of the difference."""
    if any(part != 'guidelines' for part in policy_parts(before, after)):
        return True, ()
    return False, changed_terms(before, after)


def policy_change(before, after, source):
    (
        """What changed for one passage between the policy a decision was made under and the current one """
        "(weak spots T6):\n"
        "the instructions for every passage, and the changed glossary terms that occur in its Tibetan. Only "
        "the terms are\n"
        "the passage's own; the rest is the same for every passage of the edition, which says it once."
    )
    return {
        'parts': policy_parts(before, after),
        'terms': sorted(term for term in changed_terms(before, after) if term in source),
    }


class Passages:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def index(
        self,
        edition_id,
        query='',
        scope='all',
        status='all',
        *,
        db=None,
        include_items=True,
        include_waiting=False,
    ):
        if scope not in SCOPES or status not in {'all', *FILTERS}:
            fail('SCHEMA_INVALID', 'Choose an available search scope and passage status.')
        with nullcontext(db) if db is not None else self.r.connection() as db:
            # Policy, heads, drafts, annotations and review events describe one read snapshot.
            if not db.in_transaction:
                db.execute('BEGIN')
            edition = self.w.edition(db, edition_id)
            outdated = self._outdated(db, edition)
            answered = self.answered(db, edition)
            # English matches in any case, Tibetan exactly (#404): each text is read for the needle as `read`
            # gives it.
            needle, read = matcher(query)

            note_matches = set()
            if scope == 'annotations' or query and scope == 'all':
                for note in self.r.entities(db, 'annotation', edition.project_id):
                    if (
                        note['text_version_id'] != edition.text_version_id
                        or note['translation_edition_id'] not in {None, edition_id}
                        or note['segment_id'] is None
                    ):
                        continue
                    fields = [
                        note['body'],
                        note['raw_apparatus'],
                        note['lemma'],
                        note['original_marker'],
                        *note['tags'],
                    ]
                    fields += [str(v) for variant in note['variants'] for v in variant.values()]
                    fields += [str(v) for v in (note['reference'] or {}).values() if v is not None]
                    if not query or any(needle in read(field) for field in fields):
                        note_matches.add(note['segment_id'])
                        note_matches.update(note.get('additional_segments', []))

            rows = db.execute(
                (
                    "\n"
                    "                SELECT s.segment_id,s.source_text, json_extract(s.data,'$.type') AS "
                    "type,\n"
                    "                  json_extract(s.data,'$.list_item_id') AS list_item_id,\n"
                    "                  json_extract(s.data,'$.source_content') AS source_content,\n"
                    "                  COALESCE(json_extract(f.data,'$.formatting'),json_extract(s.data,"
                    "'$.initial_formatting')) AS formatting,\n"
                    "                  COALESCE(json_extract(d.data,'$.text'),v.target_text,'') AS "
                    "target_text,\n"
                    "                  h.record_id AS head_id,h.revision,hr.artifact_ref AS head_ref,"
                    "v.policy_ref AS head_policy,\n"
                    "                  COALESCE(json_array_length(json_extract(ha.content,"
                    "'$.translation_issues')),0) AS translation_findings,\n"
                    "                  COALESCE("
                )
                + TERM_FINDINGS.format(revision='h.record_id')
                + """,0) AS check_findings,
                  json_extract(d.data,'$.policy_snapshot_ref') AS draft_policy,
                  """
                + DIRTY
                + (
                    " AS dirty,\n"
                    "                  rd.revision AS ready_revision,rd.ready,rd.policy_ref AS ready_policy,"
                    "\n"
                    "                  re.kind AS ready_kind,re.entity_id AS ready_edition,ra.content AS "
                    "ready_event,\n"
                    "                  ("
                )
                + AI_REVIEW.format(revision='h.record_id')
                + """) AS ai_review
                FROM segments s
                LEFT JOIN heads h ON h.edition_id=? AND h.segment_id=s.segment_id
                LEFT JOIN revisions v ON v.id=h.record_id
                LEFT JOIN records hr ON hr.id=h.record_id
                LEFT JOIN artifacts ha ON ha.hash=hr.artifact_ref
                LEFT JOIN drafts d ON d.edition_id=? AND d.segment_id=s.segment_id
                LEFT JOIN records mr ON mr.id=h.record_id||'_marks'
                LEFT JOIN artifacts ma ON ma.hash=mr.artifact_ref
                LEFT JOIN ready rd ON rd.edition_id=h.edition_id AND rd.segment_id=s.segment_id
                LEFT JOIN events re ON re.event_id=rd.event_id
                LEFT JOIN artifacts ra ON ra.hash=re.artifact_ref
                LEFT JOIN settings f ON f.scope=s.text_version_id AND f.key='formatting:'||s.segment_id
                WHERE s.text_version_id=? ORDER BY s.segment_id
            """,
                (edition_id, edition_id, edition.text_version_id),
            ).fetchall()
            counts = dict.fromkeys(FILTERS, 0)
            waiting = {'count': 0, 'first': None}
            items, reviewed_before = [], 0
            for row in rows:
                source, target = row['source_text'], row['target_text']
                read_source = read(source) if query and scope in {'all', 'source'} else source
                read_target = read(target) if query and scope in {'all', 'target'} else target
                if query:
                    matched = (
                        (scope in {'all', 'source'} and needle in read_source)
                        or (scope in {'all', 'target'} and needle in read_target)
                        or (scope in {'all', 'annotations'} and row['segment_id'] in note_matches)
                    )
                    if not matched:
                        continue
                elif scope == 'annotations' and row['segment_id'] not in note_matches:
                    continue
                authority = human_ready(row, edition_id)
                baseline = (
                    row['draft_policy']
                    if row['dirty']
                    else row['ready_policy']
                    if authority
                    else row['head_policy']
                )
                policy_changed = outdated(
                    baseline, row['segment_id'], source, ready=bool(authority and not row['dirty'])
                )
                ready = authority and not row['dirty'] and not policy_changed
                review = json.loads(row['ai_review']) if row['ai_review'] else None
                # A latest review made under earlier instructions, which the edition says once (weak spots
                # T6). A review recorded before reviews kept their own policy was made under its revision's,
                # as a translation run's is.
                reviewed_before += bool(review) and outdated(
                    review.get('policy_snapshot_ref') or row['head_policy'],
                    row['segment_id'],
                    source,
                    told=True,
                )
                flags = dict(
                    untranslated=not bool(target.strip()),
                    draft=bool(row['dirty']),
                    ai_findings=bool(
                        to_review(
                            answered,
                            row['segment_id'],
                            row['head_ref'],
                            review,
                            finding_count(row['translation_findings'], review, row['check_findings'] or 0),
                        )
                    ),
                    policy_updates=policy_changed,
                    not_ready=not ready,
                    ready=ready,
                )
                if include_waiting and flags['ai_findings']:
                    _count_waiting(waiting, row, authority)
                for key, value in flags.items():
                    counts[key] += int(value)
                if not include_items or status != 'all' and not flags[status]:
                    continue
                content = json.loads(row['source_content']) if row['source_content'] else None
                # Where Find's words occur in the passage, for its marks and its "n of N" (coherence review
                # W2): the Tibetan's occurrences first, then the translation's, as the editor marks them.
                matches = (
                    (
                        (read_source.count(needle) if scope in {'all', 'source'} else 0)
                        + (read_target.count(needle) if scope in {'all', 'target'} else 0)
                    )
                    if query
                    else 0
                )
                items.append(
                    {
                        'segment_id': row['segment_id'],
                        'source_length': len(source),
                        'target_length': len(target),
                        **({'matches': matches} if query else {}),
                        'type': row['type'],
                        'formatting': row['formatting'],
                        'list_item_id': row['list_item_id'],
                        'heading': (target or source)[:180] if row['formatting'].startswith('h') else '',
                        **({'source_content': content} if content else {}),
                        'statuses': [key for key, value in flags.items() if value],
                    }
                )
            # The passages whose latest review was made under earlier instructions, and what changed since,
            # said once for the edition (weak spots T6).
            return {
                'text_version_id': edition.text_version_id,
                'total': len(rows),
                'items': items,
                'counts': counts,
                **({'waiting': waiting} if include_waiting else {}),
                'reviewed_before': reviewed_before,
                'policy_changes': outdated.changes() if reviewed_before else [],
                'query': query,
                'scope': scope,
                'status': status,
            }

    def answered(self, db, edition):
        (
            """The passages of an edition whose points someone answered, with how many are still open """
            "(passage_points.answered). A record made on a revision that carries word-link notes counted "
            "those among its open\n"
            "points; its count is taken from the passage's points as they are now (LINKED_OPEN)."
        )
        edition_id = edition.translation_edition_id
        found = answered_points(db, edition_id)
        pending = [segment_id for segment_id, entry in found.items() if entry['open']]
        if not pending:
            return found
        rows = db.execute(
            "SELECT h.segment_id,hr.artifact_ref FROM heads h "
            "JOIN records hr ON hr.id=h.record_id JOIN artifacts ha ON ha.hash=hr.artifact_ref "
            "JOIN records vr ON vr.id=json_extract(ha.content,'$.validation_record_id') "
            "JOIN artifacts va ON va.hash=vr.artifact_ref "
            "WHERE h.edition_id=? AND h.segment_id IN (SELECT value FROM json_each(?)) "
            "AND COALESCE(json_array_length(json_extract(va.content,'$.diagnostics')),0)>0",
            (edition_id, json.dumps(pending)),
        ).fetchall()
        for segment_id, head_ref in rows:
            entry = found[segment_id]
            if entry['pair_revision_ref'] != head_ref:
                continue
            key = (edition_id, segment_id, digest(json_bytes(entry)))
            with LINKED_OPEN_LOCK:
                still = LINKED_OPEN.get(key)
            if still is None:
                head = self.w.head(db, edition_id, segment_id)
                still = open_count(self.s.editor.points_in(db, edition, segment_id, head))
                with LINKED_OPEN_LOCK:
                    LINKED_OPEN[key] = still
                    while len(LINKED_OPEN) > LINKED_OPEN_LIMIT:
                        LINKED_OPEN.popitem(last=False)
            found[segment_id] = {**entry, 'open': still}
        return found

    def waiting(self, edition_id, db):
        (
            """Waiting for you on one edition (coherence review W4): its passages with findings and no """
            "Ready mark on the\n"
            "version shown, which is what a passage's inspector foot calls Waiting for you (a passage marked "
            "Ready stays Ready\n"
            "there after a glossary or guideline change: that is its policy update, not a finding). Findings "
            "live on accepted\n"
            "revisions, so only those are read: an untranslated text costs nothing, and no glossary is "
            "compared."
        )
        rows = db.execute(
            (
                "\n"
                "            SELECT h.segment_id,h.record_id AS head_id,h.revision,hr.artifact_ref AS "
                "head_ref,\n"
                "              COALESCE(json_array_length(json_extract(ha.content,'$.translation_issues')),0)"
                " AS translation_findings,\n"
                "              COALESCE("
            )
            + TERM_FINDINGS.format(revision='h.record_id')
            + """,0) AS check_findings,
              """
            + DIRTY
            + """ AS dirty,
              rd.revision AS ready_revision,rd.ready,rd.policy_ref AS ready_policy,
              re.kind AS ready_kind,re.entity_id AS ready_edition,ra.content AS ready_event,
              ("""
            + AI_REVIEW.format(revision='h.record_id')
            + """) AS ai_review
            FROM heads h
            LEFT JOIN revisions v ON v.id=h.record_id
            LEFT JOIN records hr ON hr.id=h.record_id
            LEFT JOIN artifacts ha ON ha.hash=hr.artifact_ref
            LEFT JOIN drafts d ON d.edition_id=h.edition_id AND d.segment_id=h.segment_id
            LEFT JOIN records mr ON mr.id=h.record_id||'_marks'
            LEFT JOIN artifacts ma ON ma.hash=mr.artifact_ref
            LEFT JOIN ready rd ON rd.edition_id=h.edition_id AND rd.segment_id=h.segment_id
            LEFT JOIN events re ON re.event_id=rd.event_id
            LEFT JOIN artifacts ra ON ra.hash=re.artifact_ref
            WHERE h.edition_id=? ORDER BY h.segment_id""",
            (edition_id,),
        )
        waiting = {'count': 0, 'first': None}
        answered = self.answered(db, self.w.edition(db, edition_id))
        for row in rows:
            review = json.loads(row['ai_review']) if row['ai_review'] else None
            if not to_review(
                answered,
                row['segment_id'],
                row['head_ref'],
                review,
                finding_count(row['translation_findings'], review, row['check_findings'] or 0),
            ):
                continue
            _count_waiting(waiting, row, human_ready(row, edition_id))
        return waiting

    def _outdated(self, db, edition):
        """Whether the policy a decision was retained under differs, for one passage's source, from the
        edition's current applicable policy."""
        key = self.s.policies.inputs(db, edition)
        current, policy = CURRENT_POLICY.get(key), None
        if current is None:
            policy = self.s.policies.effective(db, edition)
            current = {
                'ref': digest(json_bytes(policy)),
                'verdicts': {},
                'ready': {},
                'deltas': OrderedDict(),
            }
        with CURRENT_POLICY_LOCK:
            current = CURRENT_POLICY.setdefault(key, current)
            CURRENT_POLICY.move_to_end(key)
            while len(CURRENT_POLICY) > CURRENT_POLICY_LIMIT:
                CURRENT_POLICY.popitem(last=False)

        # This scan's own changes, unbounded for its lifetime: however many snapshots interleave, each is read
        # and compared once per scan, even when the shared cache has evicted it. The reviews it finds made
        # under earlier instructions, with their passages' Tibetan, tell the edition's notice what changed.
        scanned, flagged = {}, {}

        def outdated(ref, segment_id, source, ready=False, told=False):
            # A passage's source and a retained snapshot never change, so their verdict is kept for these
            # inputs. Ready marks keep theirs apart, so a scan of every passage's drafts and heads cannot
            # crowd them out of the status poll; each snapshot's change against the current policy is kept
            # too, so even a verdict that does not fit never reloads the policies.
            nonlocal policy
            if not ref or ref == current['ref']:
                return False
            verdicts = current['ready' if ready else 'verdicts']
            verdict = verdicts.get((ref, segment_id))
            if verdict is None:
                delta = scanned.get(ref) or current['deltas'].get(ref)
                if delta is None:
                    policy = policy or self.s.policies.effective(db, edition)
                    delta = policy_delta(self.r.document(db, ref), policy)
                    with CURRENT_POLICY_LOCK:
                        current['deltas'][ref] = delta
                        while len(current['deltas']) > DELTA_LIMIT:
                            current['deltas'].popitem(last=False)
                scanned[ref] = delta
                verdict = changed_for(delta, source)
                if len(verdicts) < VERDICT_LIMIT:
                    verdicts[(ref, segment_id)] = verdict
            if verdict and told:
                flagged.setdefault(ref, []).append(source)
            return verdict

        def changes():
            (
                """What changed since the reviews this scan was told about, in CHANGE_ORDER: the """
                "instructions for every\n"
                "passage, and the glossary where changed terms occur in those passages."
            )
            nonlocal policy
            found = set()
            for ref, sources in flagged.items():
                change = current.setdefault('changes', OrderedDict()).get(ref)
                if change is None:
                    policy = policy or self.s.policies.effective(db, edition)
                    retained = self.r.document(db, ref)
                    change = policy_parts(retained, policy), changed_terms(retained, policy)
                    with CURRENT_POLICY_LOCK:
                        current['changes'][ref] = change
                        while len(current['changes']) > DELTA_LIMIT:
                            current['changes'].popitem(last=False)
                parts, terms = change
                found.update(parts)
                if terms and any(term in source for source in sources for term in terms):
                    found.add('glossary')
            return [part for part in CHANGE_ORDER if part in found]

        outdated.changes = changes
        return outdated

    def ready_count(self, edition_id, *, db):
        """The index's Ready count without reading every passage: human Ready on the current accepted
        revision, with no differing draft, and no glossary or guideline change since that applies."""
        return len(self.ready_marks(db, self.w.edition(db, edition_id)))

    def ready_marks(self, db, edition):
        eid = edition.translation_edition_id
        marked = [
            row
            for row in db.execute(READY_MARKS, (edition.text_version_id, eid))
            if human_ready(row, eid) and not row['dirty']
        ]
        if not marked:
            return {}
        outdated = self._outdated(db, edition)
        return {
            row['segment_id']: row
            for row in marked
            if not outdated(row['ready_policy'], row['segment_id'], row['source_text'], ready=True)
        }

    def unresolved(
        self,
        edition_id,
        after,
        direction,
        query='',
        scope='all',
        status='all',
        *,
        wrap=False,
        include_index=False,
    ):
        if direction not in {-1, 1} or after < 0:
            fail('SCHEMA_INVALID', 'Choose the previous or next unresolved passage.')
        result = self.index(edition_id, query, scope, status)
        unresolved = [item['segment_id'] for item in result['items'] if 'not_ready' in item['statuses']]
        candidates = [segment_id for segment_id in unresolved if (segment_id - after) * direction > 0]
        if wrap and not candidates:
            candidates = unresolved
        return {
            'text_version_id': result['text_version_id'],
            'segment_id': (min(candidates) if direction == 1 else max(candidates)) if candidates else None,
            'remaining': len(unresolved),
            'direction': direction,
            **({'index': result} if include_index else {}),
        }
