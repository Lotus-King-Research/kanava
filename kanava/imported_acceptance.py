"""Accept imported English: fixed source words, phonetics, model word alignment, then exact commits.

A completed-package import keeps its English as drafts without an accepted head, so no passage can be
marked Ready and Final publication is impossible. This operation never changes a character of that
English. It tokenizes the fixed source, generates phonetics, asks the catalogue's alignment model to map
each unchanged imported draft (several passages per call), and commits every draft whose mapping
validates. Passages whose mapping cannot validate stay drafts, each with its reason.

When the owner has switched word matching off for the project, no model is asked: each unchanged imported
draft is committed as it stands, without word links, right after the local word grouping and phonetics.

Provenance stays truthful. Each accepted revision names the imported package and its source commit as
the English's origin and the model execution as the mapping's. The commit is an agent's, never a native
AI translation or a human decision: human Ready is untouched and no AI review is queued.
"""

from __future__ import annotations

import json
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from .batch_processing import AlignmentBatchResponse, BatchProcessing, compact_context, passage_of
from .completed_contracts import ImportedAcceptanceStart
from .contracts import AlignmentResponse, DraftCommit, DraftSave, ExecutionProfile, Mark, SourceEdition
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import SHARED_PROJECT, automated_editor, editor_actor, identity, now

CLIENT = 'imported-acceptance'
ACTIVE = ('queued', 'running', 'paused', 'blocked', 'failed')
WINDOW = 2  # Exact neighbouring source passages on each side of every passage.
# A batch is split when its prompt would not fit the alignment model's context by the CLI's own budget rule
# (which may use the model's extended window). Without model metadata (fixtures), this many context bytes.
CONTEXT_BUDGET = 400_000
PROMPT_OVERHEAD = 24_000  # Instructions, request identity and room for repair diagnostics around the context.
STOP_CODES = {'PROPOSAL_STALE', 'DRAFT_CONFLICT', 'IMPORTED_CHANGED'}
REASON = 'Accept the imported English unchanged, with its model word alignment.'
REASON_UNLINKED = 'Accept the imported English unchanged; word matching is off for this project.'
PROGRESS_EVERY = 50  # Passages accepted between progress updates when no model is asked.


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
        """Whether an unfinished run is responsible for mapping this edition's imported drafts."""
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
            'failed_segments': run.get('failed_segments', 0),
            'batch_size': settings['batch_size'],
            'parallel': settings.get('parallel', 1),
            'operation_id': settings['operation_id'],
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        }

    def _failures(self, db, edition_id, job_id):
        rows = db.execute(
            """SELECT data FROM entities WHERE kind='alignment_request'
            AND json_extract(data,'$.translation_edition_id')=? AND json_extract(data,'$.job_id')=?
            AND json_extract(data,'$.state')='failed'""",
            (edition_id, job_id),
        ).fetchall()
        return {item['segment_id']: item['failure'] for item in map(lambda row: json.loads(row[0]), rows)}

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
            failures = self._failures(db, edition_id, job['job_id']) if job else {}
            counts = dict.fromkeys(
                (
                    'accepted',
                    'accepted_unchanged',
                    'pending',
                    'failed',
                    'changed',
                    'empty',
                    'missing',
                    'words',
                    'phonetics',
                ),
                0,
            )
            failed, changed = [], []
            for segment in manifest.segments:
                mapping = mappings[segment.segment_id]
                state, _, head = self._passage(db, edition, mapping)
                if state == 'accepted':
                    counts['accepted'] += 1
                    counts['accepted_unchanged'] += int(
                        digest(head['target_text']) == mapping['payload_sha256']
                    )
                elif state == 'pending' and segment.segment_id in failures:
                    counts['failed'] += 1
                    failed.append(
                        {
                            'segment_id': segment.segment_id,
                            'pair_id': mapping['pair_id'],
                            **failures[segment.segment_id],
                        }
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
                'failures': failed,
                'changed_passages': changed,
                'job': job,
                'running': self.owns(db, edition_id),
                # Off: the run accepts the English as it stands, with no model call and no word links.
                'word_matching': self.w.word_matching(db, edition.project_id),
                # Starting a run is the owner's: a shared project exposes only this status.
                'can_start': not SHARED_PROJECT.get(),
                'ready_possible': counts['accepted'] > 0,
                'ai_review': 'not started by this operation',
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
                    'Only an imported English edition can be aligned and accepted this way.',
                    409,
                )
            source, _ = self.r.entity(db, edition.source_edition_id, SourceEdition, 'source_edition')
            if edition.archived or source.archived:
                fail('EDITION_ARCHIVED', 'Restore the edition before aligning its imported English.', 409)
            if source.active_text_version_id != edition.text_version_id:
                fail('TARGET_STALE', 'The imported English belongs to an earlier source version.', 409)
            if self.owns(db, edition_id):
                fail(
                    'ALREADY_RUNNING',
                    (
                        'This imported English is already being aligned. Resume or cancel that run in '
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
                    'batch_size': request.batch_size,
                    'parallel': request.parallel,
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
                    'batch_size': request.batch_size,
                    'parallel': request.parallel,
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
                fail(
                    'NOT_IMPORTED',
                    'Only an imported English edition can be aligned and accepted this way.',
                    409,
                )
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
            'profile': profile,
            'preflight': preflight,
            'pipeline': pipeline,
        }
        if not self._word_matching(context):
            context['run'] = run = pipeline.update_run(run, current_stage='acceptance')
            for index, segment_id in enumerate(segment_ids, 1):
                if cancel.is_set():
                    raise Interrupted()
                if not self._accept_unlinked(context, segment_id):
                    break  # Matching is back on. The alignment path picks up pending passages.
                if index % PROGRESS_EVERY == 0:
                    context['run'] = run = pipeline.update_run(run, **self._progress(context))
            else:
                return self._finish(context, segment_ids)
        context['run'] = run = pipeline.update_run(run, current_stage='alignment')
        with self.r.connection() as db:
            steps = [
                step
                for step in self.r.entities(db, 'run_step', run.pipeline_run_id)
                if step['key'].startswith('alignment:')
            ]
            settled = {
                step['key']: self.r.document(db, step['result_ref'])
                for step in steps
                if step['state'] == 'completed' and step['key'].startswith('alignment:batch:')
            }
        for key in sorted(step['key'] for step in steps if step['state'] != 'completed'):
            target = key.split(':')[1]  # An interrupted call resumes before any new grouping.
            if target == 'batch':
                self._batch(context, key, None)
            else:
                self._single(context, self._request_id(context, int(target)), None)
        for _key, result in sorted(
            settled.items()
        ):  # A batch recorded before its repairs ran: repair those alone.
            for request_id in result.get('failed_members', {}):
                self._single(context, request_id, result.get('batch_error'))
        groups = self._groups(context, segment_ids)
        width = max(1, min(settings.get('parallel', 1), len(groups)))
        with ThreadPoolExecutor(max_workers=width, thread_name_prefix='kanava-imported') as pool:
            active, failure = {}, None
            while groups or active:
                while groups and len(active) < width and failure is None:
                    if cancel.is_set():
                        raise Interrupted()
                    group = groups.pop(0)
                    active[pool.submit(self._group, context, group)] = group
                if not active:
                    break
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    active.pop(future)
                    try:
                        future.result()
                    except Exception as exc:  # Let siblings finish their retained calls, then stop.
                        failure = failure or exc
                run = pipeline.update_run(run, **self._progress(context))
                if failure is None and groups and self._interactive_waiting():
                    # Research and thread replies take their turn; this run resumes from saved progress.
                    groups.clear()
                    failure = Interrupted()
            if failure is not None:
                if isinstance(failure, Interrupted) and not cancel.is_set():
                    pipeline.update_run(run, state='queued')
                raise failure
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

    def _word_matching(self, context):
        with self.r.connection() as db:
            return self.w.word_matching(db, context['edition'].project_id)

    def _interactive_waiting(self):
        with self.r.connection() as db:
            return (
                db.execute(
                    "SELECT 1 FROM jobs WHERE state='queued' AND kind IN ('research','annotation') LIMIT 1"
                ).fetchone()
                is not None
            )

    def _progress(self, context):
        edition, job_id = context['edition'], context['run'].job_id
        with self.r.connection() as db:
            accepted = db.execute(
                'SELECT count(*) FROM heads WHERE edition_id=?', (edition.translation_edition_id,)
            ).fetchone()[0]
            failed = len(self._failures(db, edition.translation_edition_id, job_id))
        return {'completed_segments': accepted, 'failed_segments': failed}

    def _groups(self, context, segment_ids):
        """
        Unchanged imported drafts in fixed blocks of ``batch_size`` consecutive passages, so a batch's source
        window stays bounded even when only scattered passages still wait.
        """
        edition, mappings, size = context['edition'], context['mappings'], context['settings']['batch_size']
        blocks = {}
        with self.r.connection() as db:
            for sid in segment_ids:
                if self._passage(db, edition, mappings[sid])[0] == 'pending' and not self._handled(
                    db, context, sid
                ):
                    blocks.setdefault((sid - 1) // size, []).append(sid)
        return list(blocks.values())

    def _handled(self, db, context, segment_id):
        """This run already settled the passage (accepted or failed) or answered it in a batch."""
        request_id = self._request_id(context, segment_id)
        row = db.execute(
            "SELECT json_extract(data,'$.state') FROM entities WHERE id=?", (request_id,)
        ).fetchone()
        return bool(row and row[0] in {'accepted', 'failed'})

    @staticmethod
    def _request_id(context, segment_id):
        return 'alignment_' + digest(f"{context['run'].job_id}:{segment_id}")[:32]

    def _members(self, context, group):
        (
            """One retained mapping request per passage that still holds the imported English, owned by """
            "this run.\n"
            "Each carries its own exact source neighbourhood, so a split batch or a single-passage repair "
            "never carries\n"
            "another passage's window. A draft an editor changed since grouping is never sent to the model."
        )
        edition, run, mappings = context['edition'], context['run'], context['mappings']
        with self.r.connection() as db:
            count = db.execute(
                'SELECT segment_count FROM manifests WHERE text_version_id=?', (edition.text_version_id,)
            ).fetchone()[0]
        members = []
        with self.r.transaction() as db:
            context['pipeline'].guard(run.job_id)(db)
            profile_ref = self.r.artifact(db, self._alignment_profile(db, run))
            for segment_id in group:
                if self._passage(db, edition, mappings[segment_id])[0] != 'pending':
                    continue
                request_id = self._request_id(context, segment_id)
                if not db.execute('SELECT 1 FROM entities WHERE id=?', (request_id,)).fetchone():
                    self.s.realignment.queue_in(
                        db,
                        edition,
                        segment_id,
                        automatic=False,
                        owner={
                            'job_id': run.job_id,
                            'request_id': request_id,
                            'execution_profile_ref': profile_ref,
                            'source_window': {
                                'first': max(1, segment_id - WINDOW),
                                'last': min(count, segment_id + WINDOW),
                            },
                        },
                    )
                members.append(request_id)
        return members

    def _alignment_profile(self, db, run):
        from . import model_catalog

        base = ExecutionProfile.from_retained(self.r.document(db, run.execution_profile_ref))
        return model_catalog.resolve(self.r, db, 'alignment', base)

    def _group(self, context, group):
        if not self._word_matching(context):
            group = [segment_id for segment_id in group if not self._accept_unlinked(context, segment_id)]
        if not group:
            return
        requests = [
            self.s.realignment.model_request(request_id) for request_id in self._members(context, group)
        ]
        for part in self._fit(context, requests) if requests else []:
            first, last = part[0].segment_id, part[-1].segment_id
            self._batch(context, f'alignment:batch:{first}-{last}', part)

    def _fit(self, context, requests):
        """Split a group whose exact batch prompt would not fit the alignment model's context."""
        if len(requests) == 1 or self._fits(context, requests):
            return [requests]
        middle = len(requests) // 2
        return self._fit(context, requests[:middle]) + self._fit(context, requests[middle:])

    def _fits(self, context, requests):
        size = self._context_bytes(requests) + PROMPT_OVERHEAD
        checked, profile = self._checked(context)
        if not isinstance(checked, dict) or not checked.get('effective_context_window'):
            return size <= CONTEXT_BUDGET + PROMPT_OVERHEAD
        from .cli import Cli

        try:
            Cli.budget(bytes(size), json_bytes(AlignmentBatchResponse.model_json_schema()), checked, profile)
        except KanavaError:
            return False
        return True

    def _checked(self, context):
        """The alignment model's retained preflight for this run (its context window), once per run."""
        if 'checked' not in context:
            with self.r.connection() as db:
                profile = self._alignment_profile(db, context['run'])
            preflight = context['preflight']
            try:
                checked = preflight(profile) if callable(preflight) else preflight
            except KanavaError:
                checked = None  # The call itself reports an unavailable model or sign-in.
            context['checked'] = (checked, profile)
        return context['checked']

    def _context_bytes(self, requests):
        with self.r.connection() as db:
            contexts = []
            for request in requests:
                value = self.r.document(db, request.context_ref)
                value['policy'] = self.s.policies.model_context(value['policy'])
                contexts.append({'request_id': request.request_id, 'context': value})
        return len(json_bytes(self.s.realignment.model_context(compact_context(contexts))))

    def _batch(self, context, key, requests):
        """One model call for several passages, then a single-passage call for any it could not settle."""
        pipeline, run = context['pipeline'], context['run']
        batch = BatchProcessing(pipeline, run, context['profile'], context['preflight'])
        errors = {}  # Each passage's own validation error, for its single-passage repair.

        def stop(db, member_id, exc):
            if self._stop(db, member_id, exc):
                return True
            errors[member_id] = exc.payload()
            return False

        def request():
            if requests is None:
                fail('ARTIFACT_DEPENDENCY_MISSING', 'The interrupted batch request is no longer retained.')
            from .realignment import INSTRUCTIONS, WINDOW_NOTE

            return batch.prepare(
                'alignment', INSTRUCTIONS + WINDOW_NOTE, requests, AlignmentBatchResponse, role='alignment'
            )

        def apply(value, execution):
            return batch.apply(
                'alignment',
                value,
                execution,
                apply_member=lambda db, response, child: self._accept(db, context, response, child),
                stop_member=lambda db, member_id, exc, _child: stop(db, member_id, exc),
            )

        def without_model(batch_context):
            if not self._word_matching(context):
                return {
                    'failed_members': {
                        item['request_id']: {}
                        for item in batch_context['items']
                        if not self._accept_unlinked(context, passage_of(item, batch_context))
                    }
                }

        try:
            result = pipeline.run_step(
                run,
                key,
                request,
                AlignmentBatchResponse,
                context['profile'],
                context['preflight'],
                apply,
                without_model=without_model,
            )
            batch_error = result.get('batch_error')
            remaining = list(result.get('failed_members', {}))
        except KanavaError as exc:
            if not self._retryable(exc):
                raise
            batch_error = exc.payload()  # The passages still get their own calls.
            if requests is not None:
                remaining = [request.request_id for request in requests]
            else:
                with self.r.connection() as db:
                    step, _ = self.r.entity(db, pipeline.step_id(run, key), kind='run_step')
                    parent = self.r.load(db, step['request_id'], kind='model_request')
                    remaining = [
                        item['request_id'] for item in self.r.document(db, parent['context_ref'])['items']
                    ]
        for request_id in remaining:
            self._single(context, request_id, errors.get(request_id, batch_error))

    @staticmethod
    def _retryable(exc):
        from .pipeline import BLOCKING, RETRYABLE

        return exc.code in RETRYABLE and exc.code not in BLOCKING

    def _single(self, context, request_id, batch_error):
        pipeline, run = context['pipeline'], context['run']
        with self.r.connection() as db:
            if db.execute('SELECT 1 FROM operations WHERE idempotency_key=?', (request_id,)).fetchone():
                return
            item, _ = self.r.entity(db, request_id, kind='alignment_request')
            if item['state'] in {'accepted', 'failed', 'superseded'}:
                return

        def apply(value, execution):
            with self.r.transaction() as db:
                pipeline.guard(run.job_id)(db)
                return self._accept(db, context, value, execution)

        def without_model(_):
            if not self._word_matching(context) and self._accept_unlinked(context, item['segment_id']):
                return {'word_matching': False}

        repair = (
            {
                'error': batch_error,
                'candidate': None,
                'instruction': 'The batch did not supply a valid unique alignment for this passage. Return '
                'only this '
                'passage alignment using its exact retained context and response schema.',
            }
            if batch_error
            else None
        )
        try:
            pipeline.run_step(
                run,
                f"alignment:{item['segment_id']}",
                lambda: self.s.realignment.model_request(request_id),
                AlignmentResponse,
                context['profile'],
                context['preflight'],
                apply,
                initial_repair=repair,
                without_model=without_model,
            )
        except KanavaError as exc:
            if exc.code not in STOP_CODES and not self._retryable(exc):
                raise
            with self.r.transaction() as db:
                self._fail(db, request_id, exc.payload())

    def _stop(self, db, request_id, exc):
        if exc.code not in STOP_CODES:
            return False
        self._fail(db, request_id, exc.payload())
        return True

    def _fail(self, db, request_id, error):
        item, version = self.r.entity(db, request_id, kind='alignment_request')
        if item['state'] == 'accepted':
            return
        item['state'] = 'failed'
        item['failure'] = {
            'code': error['code'],
            'message': error['message'],
            'diagnostics': error.get('diagnostics', [])[:8],
        }
        self.r.put_entity(db, request_id, 'alignment_request', item, version, item['project_id'])
        self.w.audit(
            db,
            item['job_id'],
            'imported_acceptance.passage_failed',
            {'request_id': request_id, 'segment_id': item['segment_id'], 'error': item['failure']},
        )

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

    def _accept_unlinked(self, context, segment_id):
        """Settle an unchanged import locally. Return False if it still needs model alignment."""
        edition, mapping, run = context['edition'], context['mappings'][segment_id], context['run']
        with automated_editor():
            with self.r.transaction() as db:
                context['pipeline'].guard(run.job_id)(db)
                state, draft, _ = self._passage(db, edition, mapping)
                if state != 'pending':
                    return True
                if self.w.word_matching(db, edition.project_id):
                    return False
                key = digest(f'{run.job_id}:{segment_id}')[:32]
                provenance = self.r.artifact(
                    db,
                    {
                        **self._provenance(context, mapping),
                        'kind': 'imported_english_acceptance',
                        'word_matching': 'off',
                    },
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
                        alignment=None,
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
                        reason=REASON_UNLINKED,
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
                        'word_matching': False,
                    },
                )
                return True

    def _accept(self, db, context, response, execution):
        """Keep the mapping, then commit the unchanged imported English with it, in one transaction."""
        request_id = response.request_id
        with automated_editor():
            result = self.s.realignment.retain(db, request_id, response, execution)
            item, version = self.r.entity(db, request_id, kind='alignment_request')
            if item['state'] != 'pending':
                fail(
                    'PROPOSAL_STALE', 'The English, word grouping or glossary changed during alignment.', 409
                )
            edition, segment_id = context['edition'], item['segment_id']
            mapping = context['mappings'][segment_id]
            state, draft, _ = self._passage(db, edition, mapping)
            if state != 'pending':
                fail(
                    'IMPORTED_CHANGED', 'The English changed after import, so it is left for the editor.', 409
                )
            attempt = self.r.load(db, execution.attempt_id, kind='execution')
            provenance = self.r.artifact(
                db,
                {
                    **self._provenance(context, mapping),
                    'kind': 'imported_english_alignment',
                    'alignment': {
                        'request_id': request_id,
                        'result_ref': item['result_ref'],
                        'execution_ref': self.r.reference(db, execution.attempt_id),
                        'batch_execution_ref': attempt.get('batch_execution_ref'),
                        'transport': attempt['transport'],
                        'requested_model': attempt['requested_model'],
                        'requested_reasoning': attempt['requested_reasoning'],
                        'effective_model': attempt['effective_model'],
                        'effective_reasoning': attempt['effective_reasoning'],
                    },
                },
            )
            saved = self.s.editor.save_in(
                db,
                edition.translation_edition_id,
                segment_id,
                DraftSave(
                    client_id=CLIENT,
                    operation_id='imported_save_' + digest(request_id)[:32],
                    expected_sequence=item['base']['sequence'],
                    expected_parent_revision=item['base']['revision'],
                    text=draft['text'],
                    source_token_snapshot_id=item['base']['source_snapshot_id'],
                    alignment=response.alignment,
                    marks=[Mark.model_validate(mark) for mark in draft['marks']],
                    origin='agent',
                    provenance_ref=provenance,
                ),
            )
            if not saved.alignment_valid:
                raise KanavaError(
                    'VALIDATION_FAILED',
                    'The proposed alignment did not pass the current checks.',
                    diagnostics=saved.diagnostics,
                )
            pair = self.s.editor.commit_in(
                db,
                edition.translation_edition_id,
                segment_id,
                DraftCommit(
                    operation_id='imported_commit_' + digest(request_id)[:32],
                    expected_sequence=saved.sequence,
                    expected_parent_revision=item['base']['revision'],
                    reason=REASON,
                ),
                queue_review=False,
            )
            if digest(pair.target_text) != mapping['payload_sha256'] or pair.target_text != draft['text']:
                fail('IMPORTED_CHANGED', 'The accepted text differs from the imported English.', 409)
            item, version = self.r.entity(db, request_id, kind='alignment_request')
            item['state'] = 'accepted'
            self.r.put_entity(db, request_id, 'alignment_request', item, version, item['project_id'])
            self.w.audit(
                db,
                edition.translation_edition_id,
                'alignment.accepted',
                {
                    'request_id': request_id,
                    'result_ref': item['result_ref'],
                    'operation_id': context['settings']['operation_id'],
                    'draft_sequence': saved.sequence,
                    'pair_revision_id': pair.pair_revision_id,
                    'imported_english': True,
                },
            )
            self.r.finish_operation(
                db,
                request_id,
                {
                    'request_id': request_id,
                    'attempt_id': execution.attempt_id,
                    'response': response.model_dump(),
                },
                result,
            )
            return result


def imported_revision(repo, db, revision):
    """For history views: the imported package behind an accepted revision, when it has one."""
    change = repo.document(db, revision['change_record_ref'])
    lineage = repo.document(db, change['lineage_ref']) if change.get('lineage_ref') else {}
    if lineage.get('kind') not in {'imported_english_alignment', 'imported_english_acceptance'}:
        return None
    return {
        'package_id': lineage['package_id'],
        'source_revision': lineage['source_revision'],
        'source_pair_id': lineage['source_pair_id'],
        'alignment_model': lineage['alignment']['requested_model'] if 'alignment' in lineage else None,
    }


def routes(app, services):
    @app.get('/api/editions/{edition_id}/imported-acceptance')
    def imported_status(edition_id: str):
        return services.imported_acceptance.status(edition_id)

    @app.post('/api/editions/{edition_id}/imported-acceptance')
    def imported_start(edition_id: str, body: ImportedAcceptanceStart):
        return services.imported_acceptance.start(edition_id, body)
