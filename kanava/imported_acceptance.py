"""Accept imported English: fixed source words, phonetics, then exact commits.

A completed-package import keeps its English as drafts without an accepted head, so no passage can be
marked Ready and Final publication is impossible. This operation never changes a character of that
English. It groups the fixed source into words, generates phonetics, and commits every unchanged imported
draft as it stands. No model is asked.

Provenance stays truthful. Each accepted revision names the imported package and its source commit as
the English's origin. The commit is an agent's, never a native AI translation or a human decision: human
Ready is untouched and no AI review is queued.
"""

from __future__ import annotations

import json

from .completed_contracts import ImportedAcceptanceStart
from .contracts import DraftCommit, DraftSave, ExecutionProfile, Mark, SourceEdition
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import SHARED_PROJECT, automated_editor, editor_actor, identity, now

CLIENT = 'imported-acceptance'
ACTIVE = ('queued', 'running', 'paused', 'blocked', 'failed')
REASON = 'Accept the imported English unchanged.'
PROGRESS_EVERY = 50  # Passages accepted between progress updates.


class ImportedAcceptance:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo
        self._editions = {}  # Immutable completed-package record artifact -> the edition it imported.

    # Which editions hold imported English.

    def _imports(self, db):
        found = {}
        for record_id, ref in db.execute(
            "SELECT id,artifact_ref FROM records WHERE kind='completed_package'"
        ).fetchall():
            if ref not in self._editions:
                self._editions[ref] = self.r.load(db, record_id, kind='completed_package')['result'][
                    'edition_id'
                ]
            found[self._editions[ref]] = record_id
        return found

    def imported(self, db, edition_ids):
        """The editions among ``edition_ids`` whose English came from a completed-package import."""
        found = self._imports(db)
        return [edition_id for edition_id in edition_ids if edition_id in found]

    def package(self, db, edition_id):
        record_id = self._imports(db).get(edition_id)
        return (
            (record_id, self.r.load(db, record_id, kind='completed_package')) if record_id else (None, None)
        )

    def owns(self, db, edition_id):
        """Whether an unfinished run is responsible for accepting this edition's imported drafts."""
        marks = ','.join('?' * len(ACTIVE))
        return (
            db.execute(
                f"""SELECT 1 FROM jobs WHERE kind='alignment' AND state IN ({marks})
            AND json_extract(payload,'$.imported_acceptance') IS NOT NULL
            AND EXISTS(SELECT 1 FROM json_each(payload,'$.edition_ids') WHERE value=?) LIMIT 1""",
                (*ACTIVE, edition_id),
            ).fetchone()
            is not None
        )

    # Passage states.

    def _unchanged(self, db, draft, mapping):
        """The draft still holds exactly the imported English and its marks."""
        if digest(draft['text']) != mapping['payload_sha256']:
            return False
        if (
            draft['client_id'] == 'completed-package-import'
            and draft['sequence'] == 1
            and draft['provenance_ref'] == mapping['baseline_ref']
        ):
            return True
        payload = self.r.document(db, mapping['baseline_ref'])['extracted_payload']
        return draft['text'] == payload['text'] and draft['marks'] == payload['marks']

    def _passage(self, db, edition, mapping):
        edition_id, segment_id = edition.translation_edition_id, mapping['segment_id']
        draft, head = self.w.draft(db, edition_id, segment_id), self.w.head(db, edition_id, segment_id)
        if head:
            return 'accepted', draft, head
        if not draft:
            return 'missing', None, None
        if not self._unchanged(db, draft, mapping):
            return 'changed', draft, None
        return ('pending' if draft['text'].strip() else 'empty'), draft, None

    def _latest_job(self, db, edition_id):
        row = db.execute(
            """SELECT j.id,j.state,j.payload,j.error,j.created_at,j.updated_at,e.data AS run FROM jobs j
            LEFT JOIN entities e ON e.id=j.run_id AND e.kind='pipeline_run'
            WHERE j.kind='alignment' AND json_extract(j.payload,'$.imported_acceptance') IS NOT NULL
              AND EXISTS(SELECT 1 FROM json_each(j.payload,'$.edition_ids') WHERE value=?)
            ORDER BY j.created_at DESC,j.rowid DESC LIMIT 1""",
            (edition_id,),
        ).fetchone()
        if not row:
            return None
        run, settings = (
            json.loads(row['run']) if row['run'] else {},
            json.loads(row['payload'])['imported_acceptance'],
        )
        return {
            'job_id': row['id'],
            'state': row['state'],
            'error': json.loads(row['error']) if row['error'] else None,
            'current_stage': run.get('current_stage'),
            'total_segments': run.get('total_segments', 0),
            'completed_segments': run.get('completed_segments', 0),
            'operation_id': settings['operation_id'],
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        }

    def status(self, edition_id):
        """What an imported English edition still needs, without changing it."""
        with self.r.connection() as db:
            db.execute('BEGIN')
            edition = self.w.edition(db, edition_id)
            package_id, package = self.package(db, edition_id)
            if package is None:
                return {'edition_id': edition_id, 'imported': False}
            manifest, _ = self.w.manifest(db, edition.text_version_id)
            mappings = {m['segment_id']: m for m in package['result']['mappings']}
            job = self._latest_job(db, edition_id)
            counts = dict.fromkeys(
                (
                    'accepted',
                    'accepted_unchanged',
                    'pending',
                    'changed',
                    'empty',
                    'missing',
                    'words',
                    'phonetics',
                ),
                0,
            )
            changed = []
            for segment in manifest.segments:
                mapping = mappings[segment.segment_id]
                state, _, head = self._passage(db, edition, mapping)
                if state == 'accepted':
                    counts['accepted'] += 1
                    counts['accepted_unchanged'] += int(
                        digest(head['target_text']) == mapping['payload_sha256']
                    )
                else:
                    counts[state] += 1
                    if state == 'changed':
                        changed.append({'segment_id': segment.segment_id, 'pair_id': mapping['pair_id']})
                counts['words'] += int(
                    self.w.latest_source_snapshot(db, edition.text_version_id, segment.segment_id) is not None
                )
                counts['phonetics'] += int(
                    self.s.phonetics.current(db, edition.text_version_id, segment.segment_id) is not None
                )
            manifest_record = package['manifest']
            return {
                'edition_id': edition_id,
                'project_id': edition.project_id,
                'imported': True,
                'package': {
                    'package_id': package_id,
                    'title': manifest_record['title'],
                    'source_revision': manifest_record['source_revision'],
                    'package_sha256': package['package_sha256'],
                },
                'total': len(manifest.segments),
                **counts,
                'changed_passages': changed,
                'job': job,
                'running': self.owns(db, edition_id),
                # Starting a run is the owner's: a shared project exposes only this status.
                'can_start': not SHARED_PROJECT.get(),
                'ready_possible': counts['accepted'] > 0,
                'ai_review': 'not started by this operation',
                # A window opened before word links were removed still reads these three.
                'word_matching': False,
                'failed': 0,
                'failures': [],
            }

    # Starting a run.

    def start(self, edition_id, request: ImportedAcceptanceStart):
        payload = {'edition_id': edition_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            edition = self.w.edition(db, edition_id)
            package_id, package = self.package(db, edition_id)
            if package is None:
                fail(
                    'NOT_IMPORTED',
                    'Only an imported English edition can be accepted this way.',
                    409,
                )
            source, _ = self.r.entity(db, edition.source_edition_id, SourceEdition, 'source_edition')
            if edition.archived or source.archived:
                fail('EDITION_ARCHIVED', 'Restore the edition before accepting its imported English.', 409)
            if source.active_text_version_id != edition.text_version_id:
                fail('TARGET_STALE', 'The imported English belongs to an earlier source version.', 409)
            if self.owns(db, edition_id):
                fail(
                    'ALREADY_RUNNING',
                    (
                        'This imported English is already being accepted. Resume or cancel that run in '
                        'Processing.'
                    ),
                    409,
                )
            settings, _ = self.r.setting(db, 'global', 'execution', {})
            job_id = identity('job_')
            job = {
                'schema_version': 1,
                'source_edition_id': edition.source_edition_id,
                'text_version_id': edition.text_version_id,
                'edition_ids': [edition_id],
                'execution_profile_ref': self.r.artifact(db, ExecutionProfile.from_retained(settings)),
                'available_at': now(),
                'automatic': False,
                'imported_acceptance': {
                    'package_id': package_id,
                    'operation_id': request.operation_id,
                    'started_by': editor_actor(),
                },
            }
            db.execute(
                'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
                (
                    job_id,
                    edition.project_id,
                    identity('run_'),
                    'alignment',
                    json_bytes(job).decode(),
                    'queued',
                    None,
                    None,
                    now(),
                    now(),
                ),
            )
            self.w.audit(
                db,
                edition_id,
                'imported_acceptance.queued',
                {
                    'job_id': job_id,
                    'package_id': package_id,
                    'operation_id': request.operation_id,
                },
            )
            result = {'job_id': job_id, 'state': 'queued', 'edition_id': edition_id, 'package_id': package_id}
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.s.pipeline.wake.set()
        return result

    # The worker.

    def process(self, pipeline, run, profile, preflight, payload):
        from .pipeline import Interrupted, JobCancellation

        settings, edition_id = payload['imported_acceptance'], payload['edition_ids'][0]
        guard, cancel = pipeline.guard(run.job_id), JobCancellation(pipeline, run.job_id)
        with self.r.connection() as db:
            edition = self.w.edition(db, edition_id)
            _, package = self.package(db, edition_id)
            if package is None:
                fail('NOT_IMPORTED', 'Only an imported English edition can be accepted this way.', 409)
            manifest, _ = self.w.manifest(db, edition.text_version_id)
        segment_ids = [segment.segment_id for segment in manifest.segments]
        mappings = {m['segment_id']: m for m in package['result']['mappings']}
        run = pipeline.update_run(
            run, current_stage='tokenization', total_segments=len(segment_ids), current_segment=0
        )
        for segment_id in segment_ids:  # Fixed source words: local and idempotent.
            if cancel.is_set():
                raise Interrupted()
            self.s.projects.ensure_words(edition.text_version_id, segment_id, guard=guard)
        run = pipeline.update_run(run, current_stage='phonetics')
        for (
            segment_id
        ) in segment_ids:  # Deterministic phonetics; a conflicting exception never blocks acceptance.
            if cancel.is_set():
                raise Interrupted()
            try:
                self.s.phonetics.generate(
                    edition.source_edition_id,
                    segment_id,
                    text_version_id=edition.text_version_id,
                    guard=guard,
                )
            except KanavaError as exc:
                if exc.code not in {'POLICY_CONFLICT', 'TOKEN_SNAPSHOT_INVALID'}:
                    raise
                with self.r.transaction() as db:
                    self.w.audit(
                        db,
                        run.job_id,
                        'imported_acceptance.phonetics_failed',
                        {'segment_id': segment_id, 'error': exc.payload()},
                    )
        context = {
            'run': run,
            'edition': edition,
            'package': package,
            'mappings': mappings,
            'settings': settings,
            'pipeline': pipeline,
        }
        context['run'] = run = pipeline.update_run(run, current_stage='acceptance')
        for index, segment_id in enumerate(segment_ids, 1):
            if cancel.is_set():
                raise Interrupted()
            self._accept(context, segment_id)
            if index % PROGRESS_EVERY == 0:
                context['run'] = run = pipeline.update_run(run, **self._progress(context))
        self._finish(context, segment_ids)

    def _finish(self, context, segment_ids):
        progress, edition, mappings = self._progress(context), context['edition'], context['mappings']
        with self.r.connection() as db:
            remaining = any(self._passage(db, edition, mappings[sid])[0] != 'accepted' for sid in segment_ids)
        context['pipeline'].update_run(
            context['run'],
            state='completed',
            error=None,
            **progress,
            current_stage='imported_drafts_remain' if remaining else 'imported_accepted',
        )

    def _progress(self, context):
        with self.r.connection() as db:
            accepted = db.execute(
                'SELECT count(*) FROM heads WHERE edition_id=?', (context['edition'].translation_edition_id,)
            ).fetchone()[0]
        return {'completed_segments': accepted}

    def _provenance(self, context, mapping):
        package = context['package']
        return {
            'schema_version': 1,
            'english': 'imported package text, unchanged',
            'package_id': package['result']['package_id'],
            'package_ref': package['provenance_ref'],
            'package_sha256': package['package_sha256'],
            'source_revision': package['manifest']['source_revision'],
            'source_pair_id': mapping['pair_id'],
            'baseline_ref': mapping['baseline_ref'],
            'imported_text_sha256': mapping['payload_sha256'],
            'acceptance': {
                'job_id': context['run'].job_id,
                'operation_id': context['settings']['operation_id'],
                'started_by': context['settings']['started_by'],
            },
            'ai_review': 'not performed',
            'human_ready': False,
            'external_review': 'delivered evidence only',
        }

    def _accept(self, context, segment_id):
        """Commit one unchanged imported draft as it stands. A passage in any other state is left alone."""
        edition, mapping, run = context['edition'], context['mappings'][segment_id], context['run']
        with automated_editor():
            with self.r.transaction() as db:
                context['pipeline'].guard(run.job_id)(db)
                state, draft, _ = self._passage(db, edition, mapping)
                if state != 'pending':
                    return
                key = digest(f'{run.job_id}:{segment_id}')[:32]
                provenance = self.r.artifact(
                    db, {**self._provenance(context, mapping), 'kind': 'imported_english_acceptance'}
                )
                snapshot = self.w.latest_source_snapshot(db, edition.text_version_id, segment_id)
                saved = self.s.editor.save_in(
                    db,
                    edition.translation_edition_id,
                    segment_id,
                    DraftSave(
                        client_id=CLIENT,
                        operation_id='imported_save_' + key,
                        expected_sequence=draft['sequence'],
                        expected_parent_revision=0,
                        text=draft['text'],
                        source_token_snapshot_id=snapshot.token_snapshot_id if snapshot else None,
                        marks=[Mark.model_validate(mark) for mark in draft['marks']],
                        origin='agent',
                        provenance_ref=provenance,
                    ),
                )
                pair = self.s.editor.commit_in(
                    db,
                    edition.translation_edition_id,
                    segment_id,
                    DraftCommit(
                        operation_id='imported_commit_' + key,
                        expected_sequence=saved.sequence,
                        expected_parent_revision=0,
                        reason=REASON,
                    ),
                    queue_review=False,
                )
                if digest(pair.target_text) != mapping['payload_sha256'] or pair.target_text != draft['text']:
                    fail('IMPORTED_CHANGED', 'The accepted text differs from the imported English.', 409)
                self.w.audit(
                    db,
                    edition.translation_edition_id,
                    'imported_acceptance.accepted',
                    {
                        'segment_id': segment_id,
                        'pair_revision_id': pair.pair_revision_id,
                        'operation_id': context['settings']['operation_id'],
                    },
                )


def imported_revision(repo, db, revision):
    """For history views: the imported package behind an accepted revision, when it has one."""
    change = repo.document(db, revision['change_record_ref'])
    lineage = repo.document(db, change['lineage_ref']) if change.get('lineage_ref') else {}
    if lineage.get('continues'):
        # Its passage was numbered again since. The record it goes on from names what was imported.
        return imported_revision(repo, db, repo.load(db, lineage['memory_record_id']))
    if lineage.get('kind') not in {'imported_english_alignment', 'imported_english_acceptance'}:
        return None
    return {
        'package_id': lineage['package_id'],
        'source_revision': lineage['source_revision'],
        'source_pair_id': lineage['source_pair_id'],
    }


def routes(app, services):
    @app.get('/api/editions/{edition_id}/imported-acceptance')
    def imported_status(edition_id: str):
        return services.imported_acceptance.status(edition_id)

    @app.post('/api/editions/{edition_id}/imported-acceptance')
    def imported_start(edition_id: str, body: ImportedAcceptanceStart):
        return services.imported_acceptance.start(edition_id, body)
