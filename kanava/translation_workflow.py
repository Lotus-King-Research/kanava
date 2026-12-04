"""Read-only completion evidence for an edition-to-reviewed-translation workflow."""
from __future__ import annotations

import json
from collections import Counter

from .contracts import PairRevision, Project, SourceEdition, TranslationEdition, ValidationRecord
from .errors import KanavaError
from .integrity import digest, json_bytes, validate_manifest
from .phonetics import input_fingerprint

_JOB_KINDS = {'pipeline', 'review', 'alignment', 'research', 'annotation', 'passage_fix'}


def status(services, project_id: str) -> dict:
    """Report readiness for human review, never confer human editorial approval."""
    w, r, policies = services.workspace, services.workspace.repo, services.policies
    with r.connection() as db:
        db.execute('BEGIN')
        project, _ = r.entity(db, project_id, Project, 'project')
        source, _ = r.entity(db, project.selected_source_edition_id, SourceEdition, 'source_edition')
        version_id = source.active_text_version_id
        editions = [TranslationEdition.model_validate({k: v for k, v in item.items() if k != 'entity_version'})
                    for item in r.entities(db, 'translation_edition', project_id)
                    if not item.get('archived') and item['source_edition_id'] == source.source_edition_id
                    and item['text_version_id'] == version_id]
        blockers = []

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

        # Phonetics is shared by all translations of this exact source version.
        exceptions = services.phonetics.exceptions(db, project_id, source.source_edition_id)
        exceptions_ref = digest(json_bytes(exceptions))
        phonetics, unresolved, missing_phonetics = 0, 0, []
        for segment in segments:
            snapshot = w.latest_source_snapshot(db, version_id, segment.segment_id)
            current = services.phonetics.current(db, version_id, segment.segment_id)
            fingerprint = input_fingerprint(r.reference(db, snapshot.token_snapshot_id), current.profile_ref,
                                            exceptions_ref) if snapshot and current else None
            if (current and current.profile_ref in w.phonetic_profiles and current.input_fingerprint == fingerprint
                    and current.source_sha256 == segment.source_sha256):
                phonetics += 1
                unresolved += len(current.unresolved_token_ids)
            else:
                missing_phonetics.append(segment.segment_id)
        if missing_phonetics:
            block('PHONETICS_MISSING_OR_STALE', 'Generate phonetics for the current source words and exceptions.',
                  segment_ids=missing_phonetics)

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
            counts = dict(total=len(segments), translated=0, reviewed=0, structurally_valid=0,
                          phonetics=phonetics, uncommitted_drafts=0, review_findings=0,
                          translation_issues=0, validation_findings=0, terminology_findings=0,
                          unresolved_phonetic_tokens=unresolved)
            outcomes, pending = Counter(), {}

            def pending_segment(code, message, segment_id, pending=pending):
                pending.setdefault(code, {'message': message, 'segment_ids': []})['segment_ids'].append(segment_id)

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
                valid = (validation.result == 'pass' and bool(head['target_text'].strip())
                         and head['text_version_id'] == version_id and head['segment_id'] == sid
                         and head['source_edition_id'] == source.source_edition_id
                         and head['translation_edition_id'] == eid and head['manifest_hash'] == manifest_ref
                         and head['source_sha256'] == segment.source_sha256)
                counts['structurally_valid'] += int(valid)
                if not valid:
                    pending_segment('TRANSLATION_INVALID', 'The accepted translation needs structural validation.', sid)
                dirty = bool(draft and (draft['text'] != head['target_text'] or not draft['alignment_valid']
                    or draft['source_token_snapshot_id'] != head['source_token_snapshot_id']
                    or draft['alignment'] != head['alignment']
                    or draft['marks'] != services.editor._retained_marks(db, head)))
                if dirty:
                    counts['uncommitted_drafts'] += 1
                    pending_segment('DRAFT_UNCOMMITTED', 'Accept or discard the differing translation draft.', sid)
                counts['translation_issues'] += len(head['translation_issues'])
                counts['validation_findings'] += len(validation.diagnostics)
                counts['terminology_findings'] += len(policies.checks(policy, segment.source_text, head['target_text']))
                conflicts = [c for c in policy['conflicts'] if c['headword'] in segment.source_text]
                if conflicts:
                    pending_segment('POLICY_CONFLICT', 'Resolve conflicting applicable glossary instructions.', sid)

                editorial_notes = services.annotations.review_notes(db, head, cache=editorial_notes_cache)
                retained, latest = services.pipeline._existing_review(db, PairRevision.model_validate(head),
                                                                     policy, editorial_notes)
                reviewed = retained is not None
                latest = retained or latest
                if latest:
                    outcomes[latest['outcome']] += 1
                    counts['review_findings'] += len(latest['findings'])
                counts['reviewed'] += int(reviewed)
                if not reviewed:
                    pending_segment('AI_REVIEW_MISSING_OR_STALE', 'Review the exact accepted revision under current instructions and attached editorial notes.', sid)
                elif latest['outcome'] == 'changes_requested':
                    fix = services.pipeline.fixes.status(db, edition, sid, head, draft, policy)
                    if not (project.auto_fix and project.auto_fix.enabled and fix['state'] == 'completed'
                            and fix['stage'] in {'fix_limit', 'fix_unchanged'}):
                        pending_segment('AI_REVISION_REQUIRED', 'Resolve the material defects identified by the current AI review, then review the revised translation.', sid)
            for code, detail in pending.items():
                block(code, detail['message'], edition_id=eid, segment_ids=detail['segment_ids'])
            results.append({'translation_edition_id': eid, 'name': edition.name, 'target_language': edition.target_language,
                'purpose': edition.purpose, 'policy_snapshot_ref': current_policy_ref, **counts,
                'review_outcomes': dict(outcomes), 'ready_for_review': bool(segments) and not pending
                and not missing_phonetics})

        edition_ids = {e.translation_edition_id for e in editions}
        jobs = []
        for row in db.execute("""SELECT j.*,e.data AS run_data FROM jobs j
                LEFT JOIN entities e ON e.id=j.run_id AND e.kind='pipeline_run'
                WHERE j.project_id=? ORDER BY j.created_at,j.id""", (project_id,)):
            payload = json.loads(row['payload'])
            if row['kind'] == 'backfill':
                # A backfill checks editions in key order, a switch's every edition and a policy check its own: one its
                # cursor has passed is done, even when the job failed later; until it finishes, more work can follow
                # for the rest.
                after = payload.get('after')
                targets = [entry['edition_id'] for entry in payload['editions']] if 'editions' in payload else edition_ids
                payload = {**payload, 'edition_ids': sorted(e for e in targets if e in edition_ids and (not after or e >= after[0]))}
                if not payload['edition_ids']:
                    continue
            elif (row['kind'] not in _JOB_KINDS or payload.get('source_edition_id') != source.source_edition_id
                    or payload.get('text_version_id') != version_id
                    or not edition_ids.intersection(payload.get('edition_ids', []))):
                continue
            if row['kind'] == 'passage_fix' and payload.get('latest_pair_id', payload['initial_pair_id']) not in current_head_ids:
                continue
            if payload.get('pair_revision_id') and payload['pair_revision_id'] not in current_head_ids:
                continue  # A review of a superseded revision does not block this edition.
            run = json.loads(row['run_data']) if row['run_data'] else {}
            jobs.append({'job_id': row['id'], 'kind': row['kind'], 'state': row['state'],
                'edition_ids': payload['edition_ids'], 'current_stage': run.get('current_stage'),
                'current_segment': run.get('current_segment'), 'completed_segments': run.get('completed_segments', 0),
                'total_segments': run.get('total_segments', len(segments)),
                'error': json.loads(row['error']) if row['error'] else None})
            if row['state'] in {'queued', 'running', 'blocked', 'paused', 'failed'}:
                block('JOB_' + row['state'].upper(), 'Translation work is ' + row['state'] + '.', job_id=row['id'])
                for item in results:
                    if item['translation_edition_id'] in payload['edition_ids']:
                        item['ready_for_review'] = False
        blocked = any(j['state'] in {'blocked', 'paused', 'failed'} for j in jobs)
        processing = any(j['state'] in {'queued', 'running'} for j in jobs)
        complete = bool(results and segments) and not blockers
        revision_required = any(item['code'] == 'AI_REVISION_REQUIRED' for item in blockers)
        state = ('ready_for_review' if complete else 'blocked' if blocked else 'processing' if processing
                 else 'revision_required' if revision_required else 'incomplete')
        return {'project_id': project_id, 'source_edition_id': source.source_edition_id,
                'text_version_id': version_id, 'manifest_ref': manifest_ref, 'state': state,
                'ready_for_review': complete, 'total_segments': len(segments),
                'editions': results, 'jobs': jobs, 'blockers': blockers}
