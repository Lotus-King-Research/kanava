"""Human sign-off on the selected source and its current translation editions."""

from .errors import fail
from .integrity import digest, json_bytes
from .storage import AUDIT_ACCOUNT, AUDIT_ACTOR
from .translation_workflow import status


def _check(services, project_id, db):
    report = status(services, project_id, db=db, for_approval=True)
    editions = report['approval_editions']
    total = report['total_segments'] * len(editions)
    ready = sum(p['already_ready'] for edition in editions for p in edition['passages'])
    blockers = report['blockers']
    cycle = report.get('signoff_cycle')
    state = 'blocked' if cycle else 'manual'
    if total and ready == total and not any(b['code'] == 'ARCHIVED' for b in blockers):
        state = 'ready'
    elif cycle and report['ready_for_review']:
        state = 'eligible'
    snapshot = {
        key: report[key] for key in ('project_id', 'source_edition_id', 'text_version_id', 'manifest_ref')
    }
    snapshot['signoff_cycle'] = cycle
    snapshot['editions'] = sorted(editions, key=lambda edition: edition['translation_edition_id'])
    result = {
        'state': state,
        'total': total,
        'ready': ready,
        'snapshot_ref': digest(json_bytes(snapshot)) if state == 'eligible' else None,
        'blockers': blockers,
        'editions': [
            {
                key: edition[key]
                for key in ('translation_edition_id', 'name', 'total', 'translated', 'reviewed')
            }
            for edition in report['editions']
        ],
        'findings': report.get('signoff_findings', []),
    }
    return result, snapshot


def check(services, project_id):
    with services.workspace.repo.connection() as db:
        return _check(services, project_id, db)[0]


def approve(services, project_id, request, operation_id):
    if AUDIT_ACTOR.get() != 'local-user':
        fail('HUMAN_REVIEW_REQUIRED', 'A human editor must mark the project Ready.', 403)
    workspace = services.workspace
    repo = workspace.repo
    payload = {
        'kind': 'project_ready',
        'project_id': project_id,
        'snapshot_ref': request.snapshot_ref,
        'account_id': AUDIT_ACCOUNT.get(),
    }
    with repo.transaction() as db:
        previous = repo.operation(db, operation_id, payload)
        if previous is not None:
            return previous
        result, snapshot = _check(services, project_id, db)
        if result['state'] in {'blocked', 'manual'}:
            fail(
                'PROJECT_NOT_READY', 'Resolve the remaining project review checks before marking Ready.', 409
            )
        if result['snapshot_ref'] != request.snapshot_ref:
            fail(
                'REVISION_CONFLICT',
                'Project readiness changed. Check the current project before marking Ready.',
                409,
            )
        approval_id = workspace.audit(
            db, project_id, 'project.ready', {**snapshot, 'snapshot_ref': request.snapshot_ref}
        )
        for binding in snapshot['editions']:
            edition = workspace.edition(db, binding['translation_edition_id'])
            policy_ref = services.policies.pin(db, edition)
            for passage in binding['passages']:
                acknowledged = bool(passage.get('signoff_decision'))
                if not passage['already_ready'] or acknowledged:
                    services.editor.record_ready(
                        db,
                        edition,
                        passage['segment_id'],
                        passage['revision'],
                        passage['pair_revision_ref'],
                        policy_ref,
                        acknowledge_findings=acknowledged,
                        project_approval_event_id=approval_id,
                    )
        receipt = {
            'state': 'ready',
            'ready': result['total'],
            'total': result['total'],
            'approval_event_id': approval_id,
        }
        repo.finish_operation(db, operation_id, payload, receipt)
        return receipt
