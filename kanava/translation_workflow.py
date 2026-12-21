"""Read-only completion evidence for an edition-to-reviewed-translation workflow."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, OrderedDict
from contextlib import nullcontext
from threading import Lock

from .contracts import PairRevision, Project, SourceEdition, TranslationEdition, ValidationRecord
from .errors import KanavaError
from .integrity import digest, json_bytes, validate_manifest
from .passage_points import answered
from .passages import Passages
from .signoff import passage_finding

_JOB_KINDS = {'pipeline', 'review', 'alignment', 'research', 'annotation', 'passage_fix'}
_UNFINISHED = {'queued', 'running', 'blocked', 'paused', 'failed'}
_FINAL_EDIT_FINISHED = {'final_edit_ready', 'final_edit_unchanged', 'final_edit_held'}


class StatusCache:
    """Reuse serialized status reports while the library snapshot stays current."""

    def __init__(self, services):
        self.services = services
        self.path = services.workspace.repo.path
        self.observer = None
        self.version = None
        self.responses = OrderedDict()
        self.lock = Lock()

    def _refresh(self):
        if self.observer is None:
            self.observer = sqlite3.connect(
                self.path.as_uri() + '?mode=ro', uri=True, check_same_thread=False
            )
        # SQLite compares data_version across reads of the same connection. It observes commits by every
        # writer, including a second workbench, even when a write did not create an audit event.
        version = self.observer.execute('PRAGMA data_version').fetchone()[0]
        if version != self.version:
            self.responses.clear()
            self.version = version
        return version

    def read(self, project_id):
        with self.lock:
            version = self._refresh()
            if project_id in self.responses:
                self.responses.move_to_end(project_id)
                return self.responses[project_id]

        body = json_bytes(status(self.services, project_id))
        with self.lock:
            # A report computed while a write was committing may have read the preceding snapshot.
            if version == self._refresh():
                self.responses[project_id] = body
                self.responses.move_to_end(project_id)
                if len(self.responses) > 8:
                    self.responses.popitem(last=False)
        return body

    def close(self):
        with self.lock:
            if self.observer is not None:
                self.observer.close()
                self.observer = None
            self.version = None
            self.responses.clear()


def status(services, project_id: str, *, db=None, for_approval=False) -> dict:
    """Report readiness for human review, never confer human editorial approval."""
    w, r, policies = services.workspace, services.workspace.repo, services.policies
    with r.connection() if db is None else nullcontext(db) as db:
        if not db.in_transaction:
            db.execute('BEGIN')
        project, _ = r.entity(db, project_id, Project, 'project')
        source, _ = r.entity(db, project.selected_source_edition_id, SourceEdition, 'source_edition')
        version_id = source.active_text_version_id
        editions = [
            TranslationEdition.model_validate({k: v for k, v in item.items() if k != 'entity_version'})
            for item in r.entities(db, 'translation_edition', project_id)
            if not item.get('archived')
            and item['source_edition_id'] == source.source_edition_id
            and item['text_version_id'] == version_id
        ]
        blockers, signoff_findings = [], []
        approval_checks = for_approval or bool(project.signoff_cycle)

        def block(code, message, *, edition_id=None, segment_ids=None, job_id=None):
            item = {'code': code, 'message': message}
            if edition_id is not None:
                item['translation_edition_id'] = edition_id
            if segment_ids is not None:
                item['segment_ids'] = segment_ids
            if job_id is not None:
                item['job_id'] = job_id
            blockers.append(item)

        if project.archived or source.archived:
            block('ARCHIVED', 'The project or selected source edition is archived.')
        if not editions:
            block('EDITIONS_MISSING', 'The selected source version has no active translation editions.')
        manifest, manifest_ref, segments = None, None, []
        try:
            manifest, manifest_ref = w.manifest(db, version_id)
            validate_manifest(w.version(db, version_id), manifest)
            segments = manifest.segments
        except KanavaError as exc:
            block(exc.code, str(exc))

        approval_editions = []
        if approval_checks and any(
            draft['state'] == 'editing'
            and draft['base_text_version_id'] == version_id
            and (draft.get('passages') or draft.get('join_after'))
            for draft in r.entities(db, 'source_draft', project_id)
        ):
            block('SOURCE_DRAFT_UNCOMMITTED', 'Finish or abandon the Tibetan source draft.')

        # Phonetics is shared by all translations of this exact source version.
        exceptions = services.phonetics.exceptions(db, project_id, source.source_edition_id)
        exceptions_ref, same_exceptions = digest(json_bytes(exceptions)), {}
        phonetics, unresolved, missing_phonetics = 0, 0, []
        for segment in segments:
            snapshot = w.latest_source_snapshot(db, version_id, segment.segment_id)
            current = services.phonetics.current(db, version_id, segment.segment_id)
            if (
                current
                and snapshot
                and current.profile_ref in w.phonetic_profiles
                and services.phonetics.made_from(
                    db,
                    current,
                    r.reference(db, snapshot.token_snapshot_id),
                    exceptions,
                    exceptions_ref,
                    same_exceptions,
                )
                and current.source_sha256 == segment.source_sha256
            ):
                phonetics += 1
                unresolved += len(current.unresolved_token_ids)
            else:
                missing_phonetics.append(segment.segment_id)
        if missing_phonetics:
            block(
                'PHONETICS_MISSING_OR_STALE',
                'Generate phonetics for the current source words and exceptions.',
                segment_ids=missing_phonetics,
            )

        # Cache retained policies: one current policy load per edition, no policy reload per passage.
        documents, editorial_notes_cache = {}, {}

        def document(ref):
            if ref not in documents:
                documents[ref] = r.document(db, ref)
            return documents[ref]

        results, current_head_ids = [], set()
        for edition in editions:
            eid = edition.translation_edition_id
            policy = policies.effective(db, edition)
            current_policy_ref = digest(json_bytes(policy))
            marks = Passages(services).ready_marks(db, edition) if approval_checks else {}
            ready_events = (
                dict(db.execute("SELECT segment_id,event_id FROM ready WHERE edition_id=?", (eid,)))
                if for_approval
                else {}
            )
            proposals = _open_proposals(r, db, eid) if approval_checks else {}
            point_answers = answered(db, eid)
            members = []
            counts = dict(
                total=len(segments),
                translated=0,
                reviewed=0,
                structurally_valid=0,
                phonetics=phonetics,
                uncommitted_drafts=0,
                review_findings=0,
                translation_issues=0,
                validation_findings=0,
                terminology_findings=0,
                unresolved_phonetic_tokens=unresolved,
            )
            outcomes, pending = Counter(), {}

            def pending_segment(code, message, segment_id, pending=pending):
                pending.setdefault(code, {'message': message, 'segment_ids': []})['segment_ids'].append(
                    segment_id
                )

            for segment in segments:
                sid = segment.segment_id
                head, draft = w.head(db, eid, sid), w.draft(db, eid, sid)
                if not head:
                    pending_segment('TRANSLATION_MISSING', 'Translate every source passage.', sid)
                    if draft:
                        counts['uncommitted_drafts'] += 1
                    continue
                current_head_ids.add(head['pair_revision_id'])
                counts['translated'] += int(bool(head['target_text'].strip()))
                validation = r.load(db, head['validation_record_id'], ValidationRecord, 'validation')
                valid = (
                    validation.result == 'pass'
                    and bool(head['target_text'].strip())
                    and head['text_version_id'] == version_id
                    and head['segment_id'] == sid
                    and head['source_edition_id'] == source.source_edition_id
                    and head['translation_edition_id'] == eid
                    and head['manifest_hash'] == manifest_ref
                    and head['source_sha256'] == segment.source_sha256
                )
                counts['structurally_valid'] += int(valid)
                if not valid:
                    pending_segment(
                        'TRANSLATION_INVALID', 'The accepted translation needs structural validation.', sid
                    )
                dirty = bool(
                    draft
                    and (
                        draft['text'] != head['target_text']
                        or not draft['alignment_valid']
                        or draft['source_token_snapshot_id'] != head['source_token_snapshot_id']
                        or draft['alignment'] != head['alignment']
                        or draft['marks'] != services.editor.retained_marks(db, head)
                    )
                )
                if dirty:
                    counts['uncommitted_drafts'] += 1
                    pending_segment(
                        'DRAFT_UNCOMMITTED', 'Accept or discard the differing translation draft.', sid
                    )
                issues = services.editor.unanswered_translation_issues(
                    db, edition, segment, head, point_answers, policy
                )
                counts['translation_issues'] += len(issues)
                counts['validation_findings'] += len(validation.diagnostics)
                terminology = policies.checks(policy, segment.source_text, head['target_text'])
                counts['terminology_findings'] += len(terminology)
                conflicts = [c for c in policy['conflicts'] if c['headword'] in segment.source_text]
                if conflicts:
                    pending_segment(
                        'POLICY_CONFLICT', 'Resolve conflicting applicable glossary instructions.', sid
                    )

                editorial_notes = services.annotations.review_notes(db, head, cache=editorial_notes_cache)
                retained, latest = services.pipeline.existing_review(
                    db, PairRevision.model_validate(head), policy, editorial_notes
                )
                reviewed = retained is not None
                latest = retained or latest
                if latest:
                    outcomes[latest['outcome']] += 1
                    counts['review_findings'] += len(latest['findings'])
                counts['reviewed'] += int(reviewed)
                ready_mark = marks.get(sid)
                acknowledged_at = (
                    ready_mark['ready_at']
                    if ready_mark and json.loads(ready_mark['ready_event']).get('acknowledge_findings')
                    else ''
                )
                acknowledged = bool(retained and acknowledged_at > retained['created_at'])
                open_thread = approval_checks and any(
                    note['type'] in {'editorial', 'research'}
                    and note['disposition']['thread_state'] == 'open'
                    for note in editorial_notes
                )
                open_wording = any(
                    proposal['base_revision'] == head['revision']
                    and proposal['created_at'] >= acknowledged_at
                    and proposal['base_draft_sequence'] == (draft['sequence'] if draft else 0)
                    and proposal['base_text_sha256']
                    == digest(draft['text'] if draft else head['target_text'])
                    for proposal in proposals.get(sid, ())
                )
                finding = None
                if not reviewed:
                    pending_segment(
                        'AI_REVIEW_MISSING_OR_STALE',
                        (
                            'Review the exact accepted revision under current instructions and attached '
                            'editorial notes.'
                        ),
                        sid,
                    )
                elif latest['outcome'] == 'changes_requested':
                    fix = services.pipeline.fixes.status(db, edition, sid, head, draft, policy)
                    capped = (
                        project.auto_fix
                        and project.auto_fix.enabled
                        and fix['state'] == 'completed'
                        and fix['stage'] in {'fix_limit', 'fix_unchanged'}
                    )
                    if (approval_checks and not acknowledged) or (not approval_checks and not capped):
                        pending_segment(
                            'AI_REVISION_REQUIRED',
                            (
                                'Resolve the material defects identified by the current AI review, then '
                                'review the revised translation.'
                            ),
                            sid,
                        )
                elif (
                    project.signoff_cycle
                    and not acknowledged
                    and valid
                    and not dirty
                    and not conflicts
                    and not open_thread
                    and not open_wording
                    and (latest['outcome'] != 'pass' or latest['findings'] or issues or terminology)
                ):

                    def same_policy(ref, source=segment.source_text, policy=policy):
                        try:
                            earlier = document(ref)
                        except KanavaError:
                            return False
                        return policies.currency(earlier, source) == policies.currency(policy, source)

                    finding = passage_finding(
                        r, db, head, retained, current_policy_ref, terminology, issues, same_policy
                    )
                    signoff_findings.append(finding)
                    if finding['state'] == 'pending':
                        pending_segment(
                            'SIGNOFF_PREPARATION_PENDING',
                            'The agent is preparing findings for project sign-off.',
                            sid,
                        )
                    elif finding['state'] == 'needs_work':
                        pending_segment(
                            'SIGNOFF_NEEDS_WORK', 'These findings need further editorial work.', sid
                        )
                if open_thread:
                    pending_segment(
                        'EDITORIAL_THREADS_OPEN',
                        'Resolve the open editorial comments and research references.',
                        sid,
                    )
                if open_wording:
                    pending_segment(
                        'WORDING_DECISIONS_OPEN', 'Decide on the outstanding wording suggestions.', sid
                    )
                if for_approval:
                    members.append(
                        {
                            'segment_id': sid,
                            'revision': head['revision'],
                            **(
                                {'signoff_decision': finding['decision']}
                                if finding and finding['state'] == 'keep'
                                else {}
                            ),
                            'pair_revision_ref': r.reference(db, head['pair_revision_id']),
                            'review_event_id': retained['review_event_id'] if retained else None,
                            'ready_event_id': ready_events.get(sid),
                            'already_ready': ready_mark is not None,
                        }
                    )
            for code, detail in pending.items():
                block(code, detail['message'], edition_id=eid, segment_ids=detail['segment_ids'])
            results.append(
                {
                    'translation_edition_id': eid,
                    'name': edition.name,
                    'target_language': edition.target_language,
                    'purpose': edition.purpose,
                    'policy_snapshot_ref': current_policy_ref,
                    **counts,
                    'review_outcomes': dict(outcomes),
                    'ready_for_review': bool(segments) and not pending and not missing_phonetics,
                }
            )
            if for_approval:
                approval_editions.append(
                    {
                        'translation_edition_id': eid,
                        'policy_snapshot_ref': current_policy_ref,
                        'passages': members,
                    }
                )

        edition_ids = {e.translation_edition_id for e in editions}
        # An enabled final edit is part of the work, for agents as for approval: pending or blocked, it is not
        # done.
        job_kinds = _JOB_KINDS | {'final_edit', 'signoff'}
        signoff_refs = {finding['input_ref'] for finding in signoff_findings}
        signoff_pending = {
            finding['input_ref'] for finding in signoff_findings if finding['state'] == 'pending'
        }
        final_edit_editions = set()
        jobs = []
        for row in db.execute(
            """SELECT j.*,e.data AS run_data FROM jobs j
                LEFT JOIN entities e ON e.id=j.run_id AND e.kind='pipeline_run'
                WHERE j.project_id=? ORDER BY j.created_at,j.id""",
            (project_id,),
        ):
            payload = json.loads(row['payload'])
            if row['kind'] == 'backfill':
                # Completed checks show their scope. Pending checks affect the editions their cursor has yet
                # to finish.
                after = payload.get('after') if row['state'] != 'completed' else None
                targets = edition_ids
                if 'editions' in payload:
                    targets = [entry['edition_id'] for entry in payload['editions']]
                elif 'edition_id' in payload:
                    targets = [payload['edition_id']]
                payload = {
                    **payload,
                    'edition_ids': sorted(
                        e
                        for e in targets
                        if e in edition_ids
                        and (not after or e > after[0] or (e == after[0] and after[1] is not None))
                    ),
                }
                if not payload['edition_ids']:
                    continue
            elif (
                row['kind'] not in job_kinds
                or payload.get('source_edition_id') != source.source_edition_id
                or payload.get('text_version_id') != version_id
                or not edition_ids.intersection(payload.get('edition_ids', []))
            ):
                continue
            if row['kind'] == 'final_edit' and payload.get('cycle') != project.final_edit_cycle:
                continue
            if row['kind'] == 'signoff' and (
                payload['cycle'] != project.signoff_cycle
                or not signoff_refs.issuperset(payload['input_refs'])
            ):
                continue
            if (
                row['kind'] == 'passage_fix'
                and payload.get('latest_pair_id', payload['initial_pair_id']) not in current_head_ids
            ):
                continue
            if payload.get('pair_revision_id') and payload['pair_revision_id'] not in current_head_ids:
                continue  # A review of a superseded revision does not block this edition.
            run = json.loads(row['run_data']) if row['run_data'] else {}
            if row['kind'] == 'final_edit' and (
                row['state'] in _UNFINISHED or run.get('current_stage') in _FINAL_EDIT_FINISHED
            ):
                final_edit_editions.update(payload['edition_ids'])
            jobs.append(
                {
                    'job_id': row['id'],
                    'kind': row['kind'],
                    'state': row['state'],
                    'edition_ids': payload['edition_ids'],
                    'current_stage': run.get('current_stage'),
                    'current_segment': run.get('current_segment'),
                    'completed_segments': run.get('completed_segments', 0),
                    'total_segments': run.get('total_segments', len(segments)),
                    'error': json.loads(row['error']) if row['error'] else None,
                }
            )
            if (
                row['kind'] == 'signoff'
                and row['state'] == 'cancelled'
                and not row['error']
                and signoff_pending.intersection(payload['input_refs'])
            ):
                block('JOB_CANCELLED', 'Sign-off preparation was cancelled.', job_id=row['id'])
            if row['state'] in _UNFINISHED:
                block(
                    'JOB_' + row['state'].upper(),
                    'Translation work failed.'
                    if row['state'] == 'failed'
                    else f"Translation work is {row['state']}.",
                    job_id=row['id'],
                )
                for item in results:
                    if item['translation_edition_id'] in payload['edition_ids']:
                        item['ready_for_review'] = False
        if project.final_edit_cycle:
            for edition in editions:
                if (
                    edition.purpose == 'readable'
                    and edition.target_language.lower().split('-')[0] == 'en'
                    and edition.translation_edition_id not in final_edit_editions
                ):
                    block(
                        'FINAL_EDIT_PENDING',
                        'Wait for the enabled final edit to finish.',
                        edition_id=edition.translation_edition_id,
                    )
                    for item in results:
                        if item['translation_edition_id'] == edition.translation_edition_id:
                            item['ready_for_review'] = False
        blocked = any(j['state'] in {'blocked', 'paused', 'failed'} for j in jobs)
        # Everything else done and the enabled final edit still to come: it starts on its own, so the run is
        # processing.
        next_stage_pending = bool(blockers) and all(
            item['code'] in {'FINAL_EDIT_PENDING', 'SIGNOFF_PREPARATION_PENDING'} for item in blockers
        )
        processing = any(j['state'] in {'queued', 'running'} for j in jobs) or next_stage_pending
        complete = bool(results and segments) and not blockers
        revision_required = any(item['code'] == 'AI_REVISION_REQUIRED' for item in blockers)
        state = (
            'ready_for_review'
            if complete
            else 'blocked'
            if blocked
            else 'processing'
            if processing
            else 'revision_required'
            if revision_required
            else 'incomplete'
        )
        report = {
            'project_id': project_id,
            'source_edition_id': source.source_edition_id,
            'text_version_id': version_id,
            'manifest_ref': manifest_ref,
            'state': state,
            'ready_for_review': complete,
            'total_segments': len(segments),
            'editions': results,
            'jobs': jobs,
            'blockers': blockers,
        }
        if project.signoff_cycle:
            report['signoff_findings'] = signoff_findings
            report['signoff_cycle'] = project.signoff_cycle
        if for_approval:
            report['approval_editions'] = approval_editions
        return report


def _open_proposals(repo, db, edition_id):
    by_passage = {}
    for row in db.execute(
        "SELECT segment_id,proposal_id FROM proposal_state WHERE edition_id=? "
        "AND state IN ('pending','conflicted')",
        (edition_id,),
    ):
        by_passage.setdefault(row['segment_id'], []).append(
            repo.load(db, row['proposal_id'], kind='proposal')
        )
    return by_passage
