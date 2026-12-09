"""Install a project's native policy file before its translation job can run."""

from __future__ import annotations

import json

from .contracts import Hash, Model, PolicyImportInput, ProcessInput, Project, ProjectCreate, SourceEdition
from .errors import fail
from .glossary_browser import GlossarySelection, choose
from .integrity import digest, json_bytes


class PolicyFile(Model):
    text: str
    filename: str


class ProjectPolicyImport(Model):
    project: ProjectCreate
    policy: PolicyFile
    start: bool = False


class ProjectPolicyStart(Model):
    process: ProcessInput
    policy: PolicyFile
    job_guard: Hash


def operation_key(operation_id, step):
    return 'agent_' + digest(f'{operation_id}:{step}')


class ProjectPolicy:
    def __init__(self, services):
        self.s = services
        self.r = services.workspace.repo

    def _receipt(self, db, operation_id, step):
        row = db.execute(
            'SELECT result_ref FROM operations WHERE idempotency_key=?', (operation_key(operation_id, step),)
        ).fetchone()
        return self.r.document(db, row[0]) if row else None

    def _install(self, db, project_id, file, candidate, rows, operation_id):
        source = self.s.policy_imports.retain_project_source(
            db,
            PolicyImportInput(format='json', **file.model_dump()),
            candidate,
            rows,
            operation_key(operation_id, 'policy-source'),
        )
        policy_id = 'policy_agent_' + digest(project_id)[:32]
        prior = self._receipt(db, operation_id, 'policy-save')
        if prior is not None:
            if prior['policy']['policy_id'] != policy_id:
                fail('IDEMPOTENCY_CONFLICT', 'This operation ID belongs to another project.', 409)
            revision = prior['policy']['revision'] - 1
        else:
            current = db.execute('SELECT version FROM entities WHERE id=?', (policy_id,)).fetchone()
            revision = current[0] if current else 0
        request = candidate.model_copy(update={'scope_id': project_id, 'expected_revision': revision})
        saved = self.s.policies.save(
            policy_id,
            request,
            operation_key(operation_id, 'policy-save'),
            db=db,
            source_ref=self.r.reference(db, source['source_id']),
        )
        return {
            'policy_id': policy_id,
            'policy_revision': saved['policy']['revision'],
            'policy_source_id': source['source_id'],
        }

    def _select(self, db, project_id, policy_id, operation_id, *, importing=False):
        for step, setting, wanted in (
            ('glossary-selection', 'glossary_selection', policy_id),
            ('shared-policies', 'shared_policies', []),
        ):
            if importing:
                version = 0
            else:
                value, version = self.r.setting(db, project_id, setting)
                if setting == 'glossary_selection':
                    value = (value or {}).get('collection_id')
                if value == wanted:
                    continue
                if self._receipt(db, operation_id, step) is not None:
                    fail(
                        'POLICY_SELECTION_CHANGED',
                        'The project’s selected collections changed after this operation prepared them. '
                        'Use a new operation ID to start with the supplied glossary and guidelines.',
                        409,
                    )
            key = operation_key(operation_id, step)
            if setting == 'glossary_selection':
                choose(
                    self.s,
                    project_id,
                    GlossarySelection(collection_id=policy_id, expected_version=version),
                    key,
                    db=db,
                )
            else:
                self.s.policies.select_shared(project_id, wanted, version, key, db=db)

    def create(self, body: ProjectPolicyImport, operation_id):
        candidate, rows = self.s.policy_imports.project_candidate(body.policy.text)

        def finish_setup(db, project):
            project_id, job_id = project['project']['project_id'], project['job_id']
            installed = self._install(db, project_id, body.policy, candidate, rows, operation_id)
            self._select(db, project_id, installed['policy_id'], operation_id, importing=True)
            state = db.execute('SELECT state FROM jobs WHERE id=?', (job_id,)).fetchone()[0]
            key, payload = operation_key(operation_id, 'setup'), {'job_id': job_id}
            if self.r.operation(db, key, payload) is None:
                # Older imports can be missing a setup receipt. Respect any controls already applied to their
                # job.
                controlled = db.execute(
                    "SELECT 1 FROM events WHERE entity_id=? AND kind IN "
                    "('pipeline.controlled', 'pipeline.automation_changed') LIMIT 1",
                    (job_id,),
                ).fetchone()
                if body.start and state in {'paused', 'interrupted'} and not controlled:
                    state = self.s.pipeline.control(job_id, 'resume', db=db)['state']
                self.r.finish_operation(db, key, payload, {})
            return {
                'project_id': project_id,
                'source_edition_id': project['source_edition']['source_edition_id'],
                'edition_ids': [e['translation_edition_id'] for e in project['editions']],
                'job_id': job_id,
                'job_state': state,
                **installed,
            }

        request = body.project.model_copy(update={'auto_process': False})
        return self.s.projects.create(
            request, operation_key(operation_id, 'import'), finish_setup=finish_setup
        )

    def context(self, project_id):
        with self.r.connection() as db:
            db.execute('BEGIN')
            return self._context(db, project_id)

    def _context(self, db, project_id):
        project, _ = self.r.entity(db, project_id, Project, 'project')
        source_id = project.selected_source_edition_id
        source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
        if project.archived or source.archived:
            fail('PROJECT_NOT_ACTIVE', 'Start requires an active project and selected source edition.', 409)
        version_id = source.active_text_version_id
        edition_ids = sorted(
            edition['translation_edition_id']
            for edition in self.r.entities(db, 'translation_edition', project_id)
            if not edition['archived']
            and edition['source_edition_id'] == source_id
            and edition['text_version_id'] == version_id
        )
        if not edition_ids:
            fail('NO_ACTIVE_EDITIONS', 'The selected source has no active translation editions.', 409)
        # A run can resume, make progress, then return to the same job state.
        jobs = db.execute(
            """SELECT j.id, j.state, e.version FROM jobs j LEFT JOIN entities e ON e.id=j.run_id
            WHERE j.project_id=? AND j.kind='pipeline' AND json_extract(j.payload,'$.source_edition_id')=?
            ORDER BY j.id""",
            (project_id, source_id),
        ).fetchall()
        return {
            'source_edition_id': source_id,
            'text_version_id': version_id,
            'edition_ids': edition_ids,
            'job_guard': digest(
                json_bytes([source_id, version_id, edition_ids, [tuple(job) for job in jobs]])
            ),
            'active_job_id': next((job['id'] for job in jobs if job['state'] in {'queued', 'running'}), None),
        }

    def start(self, project_id, body: ProjectPolicyStart, operation_id):
        candidate, rows = self.s.policy_imports.project_candidate(body.policy.text)
        request = body.process
        with self.r.transaction() as db:
            prior = self._receipt(db, operation_id, 'process')
            context = self._context(db, project_id)
            if prior is None:
                if job_id := context['active_job_id']:
                    fail(
                        'PROJECT_PROCESSING',
                        f'Pause the active job with `kanava agent control {job_id} pause`, '
                        'then retry start to install the glossary and guidelines before processing.',
                        409,
                    )
                if (
                    body.job_guard != context['job_guard']
                    or request.source_edition_id != context['source_edition_id']
                    or request.edition_ids != context['edition_ids']
                ):
                    fail(
                        'REVISION_CONFLICT',
                        'The source or its processing jobs changed during setup. Retry start.',
                        409,
                    )
            installed = self._install(db, project_id, body.policy, candidate, rows, operation_id)
            if prior is None:
                self._select(db, project_id, installed['policy_id'], operation_id)
            result = self.s.pipeline.enqueue(
                project_id, request, operation_key(operation_id, 'process'), db=db
            )
            job_id = result['job_id']
            job = db.execute('SELECT state, created_at FROM jobs WHERE id=?', (job_id,)).fetchone()
            key, payload = operation_key(operation_id, 'start-setup'), {'job_id': job_id}
            if self.r.operation(db, key, payload) is None:
                self._cancel_superseded(db, project_id, job_id, job['created_at'], context)
                self.r.finish_operation(db, key, payload, {})
            return {
                'project_id': project_id,
                'source_edition_id': request.source_edition_id,
                'edition_ids': request.edition_ids,
                'job_id': job_id,
                'job_state': job['state'],
                **installed,
            }

    def _cancel_superseded(self, db, project_id, job_id, created_at, context):
        covered = set(context['edition_ids'])
        for other in db.execute(
            (
                "SELECT id, payload FROM jobs WHERE project_id=? AND id!=? AND kind='pipeline'\n"
                "                AND state IN ('paused','blocked','failed','interrupted') AND created_at<=?\n"
                "                AND json_extract(payload,'$.source_edition_id')=? AND json_extract(payload,"
                "'$.text_version_id')=?"
            ),
            (project_id, job_id, created_at, context['source_edition_id'], context['text_version_id']),
        ).fetchall():
            editions = json.loads(other['payload']).get('edition_ids')
            if editions and set(editions) <= covered:
                self.s.pipeline.control(other['id'], 'cancel', db=db, superseded_by=job_id)
