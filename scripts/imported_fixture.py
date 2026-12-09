"""Deterministic word-alignment worker for isolated tests; never used by the app worker.

Answers each alignment call from the passages' own retained requests with one structural lexical group per
passage. It is an explicitly labelled fixture, not live linguistic alignment.
"""

from kanava.cli import Result
from kanava.contracts import AlignmentResponse, ExecutionRecord
from kanava.storage import identity, now


class AlignCli:
    def __init__(self, s, broken=(), edition=None):
        # ``broken`` passages fail validation; with ``edition`` only that edition's passages do, so a shared queue's
        # other runs are never failed by passage number alone.
        self.s, self.broken, self.edition, self.calls = s, set(broken), edition, []

    def preflight(self, _profile):
        return {'fixture': True}

    def recover_interrupted(self):
        return True

    def answer(self, request_id):
        r = self.s.workspace.repo
        with r.connection() as db:
            request = r.load(db, request_id, kind='model_request')
            context = r.document(db, request['context_ref'])
        binding = context['binding']
        source = [t['token_id'] for t in context['source_tokens']['tokens'] if t['kind'] != 'whitespace']
        target = [t['token_id'] for t in context['target_tokens'] if t['kind'] != 'whitespace']
        if binding['segment_id'] in self.broken and self.edition in (None, binding['translation_edition_id']):
            target = target[:-1]  # One English word left unaligned: structurally invalid.
        return AlignmentResponse(
            request_id=request_id,
            translation_edition_id=binding['translation_edition_id'],
            text_version_id=binding['text_version_id'],
            segment_id=binding['segment_id'],
            source_token_snapshot_id=binding['base']['source_snapshot_id'],
            target_text_sha256=binding['base']['text_sha256'],
            alignment=[
                {
                    'source_token_ids': source,
                    'target_token_ids': target,
                    'kind': 'lexical',
                    'reason': None,
                    'transliteration_tag': None,
                    'transliteration_profile_ref': None,
                }
            ],
            reason='Structural test fixture mapping; not a semantic judgment.',
            uncertainty=[],
        )

    def execute(self, request_id, operation, prompt, model, _profile, **_kw):
        assert operation == 'alignment'
        batch = 'items' in prompt['context']
        members = [item['request_id'] for item in prompt['context']['items']] if batch else [request_id]
        self.calls.append({'request_id': request_id, 'batch': batch, 'members': members, 'prompt': prompt})
        value = (
            model.model_validate({'items': [self.answer(member).model_dump() for member in members]})
            if batch
            else self.answer(request_id)
        )
        r = self.s.workspace.repo
        with r.transaction() as db:
            request = r.load(db, request_id, kind='model_request')
            response_ref = r.artifact(db, value)
            execution = ExecutionRecord(
                attempt_id=identity('attempt_'),
                request_id=request_id,
                operation='alignment',
                transport='fixture',
                execution_profile_ref=request['execution_profile_ref'],
                prompt_ref=request['context_ref'],
                response_schema_ref=request['response_schema_ref'],
                stdout_ref=response_ref,
                stderr_ref=r.artifact(db, b''),
                response_ref=response_ref,
                command=[],
                requested_model='fixture-aligner',
                requested_reasoning='fixture',
                effective_model=None,
                effective_reasoning=None,
                context_verified=True,
                context_evidence='Structural test fixture, not live AI.',
                exit_code=0,
                status='completed',
                started_at=now(),
                completed_at=now(),
            )
            r.record(db, execution.attempt_id, 'execution', execution)
        return Result(execution, value, None)
