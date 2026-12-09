import ast
import re
from collections import defaultdict
from pathlib import Path

import pytest

from kanava.errors import KanavaError

PACKAGE = Path(__file__).resolve().parents[1] / "kanava"
RETIRED_NAMES = re.compile(
    r"\b(?:segments?|threads?|annotations?|posts?|comments?|polic(?:y|ies)|mappings?|relationships?)\b",
    re.IGNORECASE,
)


@pytest.fixture(scope="module")
def modules():
    return {
        path.relative_to(PACKAGE): ast.parse(path.read_bytes(), filename=str(path))
        for path in sorted(PACKAGE.rglob("*.py"))
        if "vendor" not in path.relative_to(PACKAGE).parts
    }


def argument(call, name, index):
    return next(
        (kw.value for kw in call.keywords if kw.arg == name),
        call.args[index] if len(call.args) > index else None,
    )


def call_name(call):
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def test_error_code_has_one_http_status(modules):
    observed = defaultdict(lambda: defaultdict(list))
    for path, module in modules.items():
        constructors = [
            node
            for node in ast.walk(module)
            if isinstance(node, ast.Call) and call_name(node) in {"fail", "KanavaError"}
        ]
        for cls in (node for node in ast.walk(module) if isinstance(node, ast.ClassDef)):
            if any(isinstance(base, ast.Name) and base.id == "KanavaError" for base in cls.bases):
                constructors.extend(
                    node
                    for node in ast.walk(cls)
                    if isinstance(node, ast.Call) and ast.unparse(node.func) == "super().__init__"
                )
        for call in constructors:
            if path.name == "errors.py" and ast.unparse(call) == "KanavaError(code, message, status)":
                continue  # fail() forwards the status checked at the caller.
            site = f"{path}:{call.lineno}"
            code, status = argument(call, "code", 0), argument(call, "status", 2)
            if status is not None:
                assert isinstance(code, ast.Constant) and isinstance(code.value, str), site
                assert isinstance(status, ast.Constant) and type(status.value) is int, site
                observed[code.value][status.value].append(site)
            if isinstance(code, ast.Constant):
                observed[code.value][KanavaError(code.value, "").status].append("default")

        # Middleware can return a coded error without raising an exception.
        for call in ast.walk(module):
            if not isinstance(call, ast.Call) or call_name(call) != "JSONResponse":
                continue
            body, status = argument(call, "content", 0), argument(call, "status_code", 1)
            if isinstance(body, ast.Dict) and isinstance(status, ast.Constant):
                for key, code in zip(body.keys, body.values, strict=True):
                    if (
                        isinstance(key, ast.Constant)
                        and key.value == "code"
                        and isinstance(code, ast.Constant)
                    ):
                        observed[code.value][status.value].append(f"{path}:{call.lineno}")

    conflicts = [
        f"{code}: "
        + ", ".join(f"{status} at {' '.join(sorted(set(sites)))}" for status, sites in statuses.items())
        for code, statuses in sorted(observed.items())
        if len(statuses) > 1
    ]
    assert not conflicts, "\n".join(conflicts)


def message_literals(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.JoinedStr):
        yield "".join(part.value if isinstance(part, ast.Constant) else "…" for part in node.values)
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        yield from message_literals(node.left)
        yield from message_literals(node.right)
    elif isinstance(node, ast.IfExp):
        yield from message_literals(node.body)
        yield from message_literals(node.orelse)


def test_server_messages_use_product_names(modules):
    positional_messages = {
        "fail": 1,
        "KanavaError": 1,
        "block": 1,
        "pending_segment": 1,
        "require": 1,
        "reject": 1,
        "ValueError": 0,
        "need": 2,
        "error": 2,
    }
    outdated = set()
    for path, module in modules.items():
        if path.name in {"agent_cli.py", "agent_review.py", "agent_connections.py"}:
            continue
        messages = []
        for node in ast.walk(module):
            if isinstance(node, ast.Call):
                messages.append(
                    argument(node, "message", positional_messages.get(call_name(node), len(node.args)))
                )
            elif isinstance(node, ast.Dict):
                messages.extend(
                    value
                    for key, value in zip(node.keys, node.values, strict=True)
                    if isinstance(key, ast.Constant) and key.value == "message"
                )
            elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "message" for target in node.targets
            ):
                messages.append(node.value)
        for message in messages:
            for text in message_literals(message):
                prose = re.sub(r"\beditorial comments?\b", "", text, flags=re.IGNORECASE)
                if RETIRED_NAMES.search(prose):
                    outdated.add(f"{path}:{message.lineno}: {text}")
    assert not outdated, "\n".join(sorted(outdated))
