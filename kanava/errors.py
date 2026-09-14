from __future__ import annotations

from .contracts import Diagnostic


class KanavaError(Exception):
    def __init__(self, code: str, message: str, status: int = 422, diagnostics: list[Diagnostic] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.diagnostics = diagnostics or []

    def payload(self) -> dict:
        return {"code": self.code, "message": self.message,
                "diagnostics": [d.model_dump() for d in self.diagnostics]}


def fail(code: str, message: str, status: int = 422) -> None:
    raise KanavaError(code, message, status)


def checked(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    diagnostics.sort(key=lambda d: (d.path, d.code, d.message))
    if any(d.severity == "error" for d in diagnostics):
        raise KanavaError("VALIDATION_FAILED", "The candidate failed structural validation.", diagnostics=diagnostics)
    return diagnostics
