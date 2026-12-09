"""Deterministic annotation worker for isolated tests; never used by the app worker."""

from kanava.cli import Result
from kanava.contracts import ExecutionRecord
from kanava.note_contracts import AnnotationResponse
from kanava.storage import identity, now


class NoteCli:
    def __init__(self, s, *, outcome='completed', edit=True, during=None):
        self.s, self.outcome, self.edit, self.during, self.calls = s, outcome, edit, during, []

    def preflight(self, _profile):
        return {'fixture': True}

    def execute(self, request_id, operation, prompt, model, profile, **_kw):
        self.calls.append(prompt)
        context = prompt['context']
        if self.during:
            self.during()
        text = context['target_base']['text']
        response = AnnotationResponse(
            body='Fixture: clarified the wording.',
            outcome=self.outcome,
            edits=[
                {
                    'start': 0,
                    'end': len(text),
                    'old_text': text,
                    'new_text': 'Written Tibetan.',
                    'reason': 'Fixture correction',
                }
            ]
            if self.edit
            else [],
        )
        with self.s.workspace.repo.transaction() as db:
            r = self.s.workspace.repo
            ref = r.artifact(db, response)
            execution = ExecutionRecord(
                attempt_id=identity('fixture_'),
                request_id=request_id,
                operation=operation,
                transport='fixture',
                execution_profile_ref=r.artifact(db, profile),
                prompt_ref=r.artifact(db, prompt),
                response_schema_ref=r.artifact(db, model.model_json_schema()),
                stdout_ref=ref,
                stderr_ref=r.artifact(db, b''),
                response_ref=ref,
                command=[],
                requested_model='fixture',
                requested_reasoning='fixture',
                effective_model=None,
                effective_reasoning=None,
                context_verified=True,
                context_evidence='Deterministic isolated test, not a live AI call.',
                exit_code=0,
                status='completed',
                started_at=now(),
                completed_at=now(),
            )
            r.record(db, execution.attempt_id, 'execution', execution)
        return Result(execution, response, None)
