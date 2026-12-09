"""Private CLI connections: native identity, destination guards and failure recovery.

All credentials below are inert fixtures. The suite-wide fixture isolates every
test from the user's real configuration and credential environment variables.
"""

import copy
import json
import os
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from kanava import agent_cli
from kanava import agent_connections as connections

TOKEN_A = "A" * 43
TOKEN_B = "B" * 43
ORIGIN_A = "https://one.example"
ORIGIN_B = "https://two.example"
ACCOUNT_A = "account_" + "a" * 32
GRANT_A = "agent_credential_" + "a" * 32
GRANT_B = "agent_credential_" + "b" * 32


def account(grant=GRANT_A, *, library="library"):
    return {
        "id": ACCOUNT_A,
        "username": "owner",
        "library": library,
        "credential": {
            "id": grant,
            "label": "Workstation agent",
            "kind": "agent",
            "library": library,
            "created_at": 1_800_000_000.0,
            "last_used_at": 1_800_000_001.0,
            "expires_at": None,
            "persistent": True,
        },
    }


def private_file(path, token=TOKEN_A):
    path.write_text(token + "\n", encoding="ascii")
    path.chmod(0o600)
    return path


def invoke(capsys, *argv):
    code = agent_cli.main(list(argv))
    output = capsys.readouterr()
    assert TOKEN_A not in output.out + output.err
    assert TOKEN_B not in output.out + output.err
    return code, json.loads(output.out)


def selection(**kwargs):
    return SimpleNamespace(**{"base_url": None, "profile": None, "no_profile": False, **kwargs})


@pytest.fixture
def remote(monkeypatch):
    state = SimpleNamespace(
        requests=[], identities={TOKEN_A: account(), TOKEN_B: account(GRANT_B)}, override=None, revoked=set()
    )
    client_type = httpx.Client

    def respond(request):
        state.requests.append(request)
        if state.override:
            result = state.override(request)
            if result is not None:
                return result
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if request.url.path == "/auth/session":
            if token not in state.identities or token in state.revoked:
                return httpx.Response(401, text="Do not expose this authentication response: " + token)
            return httpx.Response(200, json=state.identities[token])
        if request.method == "DELETE" and request.url.path == "/auth/tokens":
            state.revoked.add(token)
            return httpx.Response(200, json={"revoked": True})
        if request.url.path == "/api/health":
            return httpx.Response(200, json={"status": "ok", "version": "fixture"})
        return httpx.Response(200, json={"items": [], "total": 0, "next_offset": None})

    monkeypatch.setattr(
        agent_cli.httpx,
        "Client",
        lambda **kwargs: client_type(**kwargs, transport=httpx.MockTransport(respond)),
    )
    return state


@pytest.fixture
def saved(tmp_path, remote, capsys):
    source = private_file(tmp_path / "transfer.token")
    code, result = invoke(
        capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source), "--default"
    )
    assert code == 0 and result["authentication_checked"] is True
    remote.requests.clear()
    return SimpleNamespace(source=source, result=result, root=connections.config_directory())


def forbid_secret_read(monkeypatch):
    monkeypatch.setattr(
        connections, "_read_managed", lambda *_: pytest.fail("No managed secret may be read.")
    )


def test_import_status_and_metadata_are_private_and_truthful(saved, remote, capsys, monkeypatch):
    root = saved.root
    config = root / connections.CONFIG_NAME
    token_file = Path(saved.result["credential_file"])
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(token_file.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert TOKEN_A not in config.read_text()
    assert saved.source.read_text().strip() == TOKEN_A
    assert saved.result["credential_lifetime"] == "until_revoked"

    code, result = invoke(capsys, "connection-status")
    assert code == 0 and result["authenticated"] is True
    assert result["base_url"] == ORIGIN_A
    assert result["configuration"] == str(config)
    assert result["credential_file"] == str(token_file)
    assert result["private_files_verified"] is True
    assert result["account"] == account()
    assert result["credential_lifetime"] == "until_revoked"
    assert [(r.method, r.url.path) for r in remote.requests] == [("GET", "/auth/session")]
    assert remote.requests[0].headers["Authorization"] == "Bearer " + TOKEN_A

    remote.requests.clear()
    forbid_secret_read(monkeypatch)
    code, result = invoke(capsys, "connection-list")
    assert code == 0 and result["default_profile"] == "main"
    assert result["profiles"][0]["authentication_checked"] is False
    assert result["profiles"][0]["configured_lifetime"] == "until_revoked"
    assert not remote.requests


def test_default_discovery_in_fresh_process_outside_checkout(saved, tmp_path, monkeypatch):
    fake_home = tmp_path / "future-home"
    destination = fake_home / ".config" / "kanava"
    destination.parent.mkdir(parents=True)
    saved.root.rename(destination)
    monkeypatch.delenv("KANAVA_CONFIG_DIR")
    monkeypatch.delenv("XDG_CONFIG_HOME")
    elsewhere = tmp_path / "unrelated-project"
    elsewhere.mkdir()
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    code = (
        "import json, sys\nfrom pathlib import Path\nfrom types import SimpleNamespace\n"
        "from unittest.mock import patch\nfrom kanava.agent_connections import resolve\n"
        "with patch.object(Path, 'home', return_value=Path(sys.argv[1])):\n"
        "    c=resolve(SimpleNamespace())\n"
        "    print(json.dumps(dict(c.metadata(), has_credential=bool(c.token))))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(fake_home)],
        cwd=elsewhere,
        env=environment,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert TOKEN_A not in result.stdout + result.stderr
    detail = json.loads(result.stdout)
    assert detail["profile"] == "main" and detail["base_url"] == ORIGIN_A
    assert detail["has_credential"] is True
    assert detail["credential_file"].startswith(str(destination))


def test_native_write_keeps_exact_body_and_guards_after_identity_check(saved, remote, tmp_path, capsys):
    body = {
        "operation_id": "retained-operation",
        "session_id": "lead",
        "expected_version": 7,
        "expected_binding": "original-binding",
    }
    request_file = tmp_path / "correction.json"
    request_file.write_text(json.dumps(body))
    code, _ = invoke(capsys, "review-correct", "run", "3", "--input", str(request_file))
    assert code == 0
    assert [(r.method, r.url.path) for r in remote.requests] == [
        ("GET", "/auth/session"),
        ("POST", "/api/review-runs/run/segments/3/corrections"),
    ]
    request = remote.requests[-1]
    assert json.loads(request.content) == body
    assert request.headers["X-Operation-Id"] == body["operation_id"]
    assert all(r.headers["Authorization"] == "Bearer " + TOKEN_A for r in remote.requests)


@pytest.mark.parametrize("environment", [False, True])
def test_wrong_origin_is_rejected_before_credential_read_or_network(
    saved, remote, monkeypatch, capsys, environment
):
    forbid_secret_read(monkeypatch)
    arguments = ["api-get", "/api/projects"]
    if environment:
        monkeypatch.setenv("KANAVA_BASE_URL", ORIGIN_B)
    else:
        arguments += ["--base-url", ORIGIN_B]
    code, result = invoke(capsys, *arguments)
    assert code == 1 and result["error"]["code"] == "CONNECTION_ORIGIN_MISMATCH"
    assert not remote.requests


@pytest.mark.parametrize("variable", ["KANAVA_TOKEN", "KANAVA_TOKEN_FILE"])
def test_profile_conflicting_environment_secret_is_never_read_or_sent(
    saved, remote, monkeypatch, capsys, variable
):
    monkeypatch.setenv(variable, "unrelated-secret-or-path")
    forbid_secret_read(monkeypatch)
    monkeypatch.setattr(connections, "_token", lambda *_: pytest.fail("No environment secret may be parsed."))
    code, result = invoke(capsys, "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "CREDENTIAL_CONFLICT"
    assert not remote.requests


def test_no_profile_ignores_default_and_does_not_open_configuration(saved, remote, monkeypatch, capsys):
    monkeypatch.setattr(
        connections, "_store", lambda **_: pytest.fail("--no-profile must bypass configuration.")
    )
    code, result = invoke(
        capsys, "--no-profile", "--base-url", "http://127.0.0.1:8743", "api-get", "/api/health"
    )
    assert code == 0 and result["status"] == "ok"
    assert len(remote.requests) == 1
    assert "Authorization" not in remote.requests[0].headers


def test_no_profile_conflicts_with_explicit_environment_selection(saved, remote, monkeypatch, capsys):
    monkeypatch.setenv("KANAVA_PROFILE", "main")
    forbid_secret_read(monkeypatch)
    code, result = invoke(capsys, "--no-profile", "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "CONNECTION_SELECTION_CONFLICT"
    assert not remote.requests
    code, result = invoke(capsys, "--profile", "main", "--no-profile", "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "ARGUMENT_ERROR"


def test_profile_and_origin_flag_precedence(saved, remote, monkeypatch, capsys):
    monkeypatch.setenv("KANAVA_PROFILE", "missing")
    monkeypatch.setenv("KANAVA_BASE_URL", ORIGIN_B)
    code, _ = invoke(
        capsys, "--profile", "main", "--base-url", "https://ONE.example:443/", "api-get", "/api/projects"
    )
    assert code == 0 and all(r.url.host == "one.example" for r in remote.requests)


@pytest.mark.parametrize("profile", ["missing", ""])
def test_explicit_unknown_or_empty_profile_never_falls_back(saved, remote, monkeypatch, capsys, profile):
    monkeypatch.setenv("KANAVA_PROFILE", profile)
    forbid_secret_read(monkeypatch)
    code, _ = invoke(capsys, "api-get", "/api/projects")
    assert code == 1 and not remote.requests


@pytest.mark.parametrize("no_profile", [False, True])
def test_legacy_environment_requires_explicit_destination_before_secret_read(
    remote, monkeypatch, capsys, no_profile
):
    monkeypatch.setenv("KANAVA_TOKEN_FILE", "/never/open/this")
    monkeypatch.setattr(
        connections,
        "_read_file",
        lambda *_args, **_kwargs: pytest.fail("An ambient token has no implicit destination."),
    )
    code, result = invoke(capsys, *(["--no-profile"] if no_profile else []), "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "CONNECTION_ORIGIN_REQUIRED"
    assert not remote.requests


@pytest.mark.parametrize("no_profile", [False, True])
def test_documented_legacy_token_file_precedes_token_without_profile(
    remote, tmp_path, monkeypatch, capsys, no_profile
):
    source = private_file(tmp_path / "legacy.token")
    monkeypatch.setenv("KANAVA_TOKEN_FILE", str(source))
    monkeypatch.setenv("KANAVA_TOKEN", TOKEN_B)
    code, _ = invoke(
        capsys, *(["--no-profile"] if no_profile else []), "--base-url", ORIGIN_A, "api-get", "/api/projects"
    )
    assert code == 0 and len(remote.requests) == 1
    assert remote.requests[0].headers["Authorization"] == "Bearer " + TOKEN_A
    assert remote.requests[0].url.path == "/api/projects"


@pytest.mark.parametrize("invalid_file", ["", "missing", "invalid"])
def test_invalid_higher_priority_legacy_file_never_uses_environment_token(
    remote, tmp_path, monkeypatch, capsys, invalid_file
):
    path = tmp_path / "legacy.token"
    if invalid_file == "invalid":
        private_file(path, "unsafe\r\nHeader: value")
    monkeypatch.setenv("KANAVA_TOKEN_FILE", "" if invalid_file == "" else str(path))
    monkeypatch.setenv("KANAVA_TOKEN", TOKEN_B)
    code, _ = invoke(capsys, "--base-url", ORIGIN_A, "api-get", "/api/projects")
    assert code == 1 and not remote.requests


def test_legacy_status_never_claims_null_expiry_means_persistence(remote, tmp_path, monkeypatch, capsys):
    source = private_file(tmp_path / "legacy.token")
    monkeypatch.setenv("KANAVA_TOKEN_FILE", str(source))
    remote.identities[TOKEN_A].pop("credential")
    code, result = invoke(capsys, "connection-status", "--base-url", ORIGIN_A)
    assert code == 0 and result["authenticated"] is True
    assert result["credential_lifetime"] == "unknown_legacy_expiry"
    code, result = invoke(
        capsys, "connection-add", "legacy", "--base-url", ORIGIN_A, "--token-file", str(source)
    )
    assert code == 1 and result["error"]["code"] == "PERSISTENT_AGENT_REQUIRED"
    assert not (connections.config_directory() / connections.CONFIG_NAME).exists()


@pytest.mark.parametrize("field", ["id", "library", "credential"])
def test_identity_mismatch_prevents_native_operation(saved, remote, capsys, field):
    identity = remote.identities[TOKEN_A]
    if field == "id":
        identity["id"] = "account_" + "b" * 32
    elif field == "library":
        identity["library"] = identity["credential"]["library"] = "different-library"
    else:
        identity["credential"]["id"] = GRANT_B
    code, result = invoke(capsys, "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "CONNECTION_IDENTITY_MISMATCH"
    assert len(remote.requests) == 1 and remote.requests[0].url.path == "/auth/session"


def test_revoked_authentication_has_safe_error_and_no_anonymous_retry(saved, remote, capsys):
    remote.revoked.add(TOKEN_A)
    code, result = invoke(capsys, "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert len(remote.requests) == 1
    assert "Do not expose" not in result["error"]["message"]
    assert Path(saved.result["credential_file"]).exists()


@pytest.mark.parametrize("path", ["label", "unknown"])
def test_identity_metadata_cannot_echo_credential_on_import_or_status(remote, tmp_path, capsys, path):
    source = private_file(tmp_path / "incoming.token")
    identity = remote.identities[TOKEN_A]
    if path == "label":
        identity["credential"]["label"] = "Echo: " + TOKEN_A
    else:
        identity["unknown"] = {"Authorization": "Bearer " + TOKEN_A}
    code, result = invoke(
        capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)
    )
    assert code == 1 and result["error"]["code"] == "CONNECTION_IDENTITY_INVALID"
    assert not (connections.config_directory() / connections.CONFIG_NAME).exists()


@pytest.mark.parametrize("response", ["error", "success", "transport", "html"])
def test_server_and_transport_diagnostics_never_expose_active_credential(saved, remote, capsys, response):
    def override(request):
        if request.url.path == "/auth/session":
            return None
        if response == "transport":
            raise httpx.ConnectError("Transport leaked " + TOKEN_A, request=request)
        if response == "html":
            return httpx.Response(502, text="<html>" + TOKEN_A + "</html>")
        value = {
            "code": TOKEN_A,
            "message": "Problem with " + TOKEN_A,
            "diagnostics": [{TOKEN_A: ["Bearer " + TOKEN_A]}],
        }
        return httpx.Response(409 if response == "error" else 200, json=value)

    remote.override = override
    code, result = invoke(capsys, "api-get", "/api/projects")
    assert code == (0 if response == "success" else 1)
    if response == "error":
        assert result["error"]["code"] == "API_ERROR"
        assert "[credential redacted]" in result["error"]["message"]
    if response == "transport":
        assert result["error"]["code"] == "API_UNAVAILABLE"


def test_import_error_is_redacted_even_before_connection_is_saved(remote, tmp_path, capsys):
    source = private_file(tmp_path / "incoming.token")
    remote.override = lambda _: httpx.Response(
        403, json={"code": "FORBIDDEN", "message": TOKEN_A, "diagnostics": [{"secret": TOKEN_A}]}
    )
    code, result = invoke(
        capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)
    )
    assert code == 1 and result["error"]["message"] == "[credential redacted]"


@pytest.mark.parametrize("location", [ORIGIN_B + "/auth/session", ORIGIN_A + "/login"])
def test_redirects_are_never_followed_or_returned_as_html(saved, remote, capsys, location):
    remote.override = lambda _: httpx.Response(302, headers={"Location": location}, text=TOKEN_A)
    code, result = invoke(capsys, "connection-status")
    assert code == 1 and result["error"]["code"] == "API_REDIRECT_REFUSED"
    assert len(remote.requests) == 1


@pytest.mark.parametrize(
    "path",
    [
        "https://two.example/api/projects",
        "//two.example/api/projects",
        "/auth/session",
        "/api/../auth/session",
        "/api/%2e%2e/auth/session",
        "/api/%252e%252e/auth/session",
        "/api/%2e%2e%2fauth/session",
        "/api/projects#fragment",
        "/api/projects\\x",
        "/api/projects\n",
        "/api/%00projects",
        "/api/%5cprojects",
    ],
)
def test_api_get_invalid_paths_fail_before_credential_read(saved, remote, monkeypatch, capsys, path):
    forbid_secret_read(monkeypatch)
    code, result = invoke(capsys, "api-get", path)
    assert code == 1 and result["error"]["code"] == "API_PATH_INVALID"
    assert not remote.requests


def test_api_get_preserves_native_query_pagination(saved, remote, capsys):
    path = "/api/projects?offset=50&limit=10&title=Tibetan%20text"
    code, result = invoke(capsys, "api-get", path)
    assert code == 0 and result["items"] == []
    assert remote.requests[-1].method == "GET"
    assert remote.requests[-1].url.raw_path.decode() == path


def test_api_get_downloads_verified_artifact_with_saved_connection(saved, remote, capsys, tmp_path):
    image = b"\x89PNG\r\n\x1a\n\xff\x00"
    checksum = sha256(image).hexdigest()
    path = f"/api/artifacts/{checksum}"
    output = tmp_path / "source.png"
    command = ["api-get", path, "--output", str(output)]
    body = image[:-1]

    def respond(request):
        if request.url.path == path:
            return httpx.Response(200, content=body, headers={"Content-Type": "image/png"})

    remote.override = respond
    code, result = invoke(capsys, *command)
    assert code == 1 and result["error"]["code"] == "HASH_MISMATCH"
    assert not output.exists()

    body = image
    code, result = invoke(capsys, *command)
    assert code == 0 and result == {"output": str(output), "sha256": checksum}
    assert output.read_bytes() == image
    assert [r.url.path for r in remote.requests] == ["/auth/session", path, "/auth/session", path]
    assert all(
        r.url.host == "one.example" and r.headers["Authorization"] == "Bearer " + TOKEN_A
        for r in remote.requests
    )


@pytest.mark.parametrize(
    "base",
    [
        "http://one.example",
        "https://user:pass@one.example",
        ORIGIN_A + "/api",
        ORIGIN_A + "?query",
        ORIGIN_A + "#fragment",
        "https://one.example\\x",
        "",
    ],
)
def test_import_unsafe_origin_rejected_before_source_token_open(remote, tmp_path, monkeypatch, capsys, base):
    monkeypatch.setattr(
        connections,
        "_read_file",
        lambda *_args, **_kwargs: pytest.fail("Origin validation must run before credential access."),
    )
    code, _ = invoke(
        capsys, "connection-add", "main", "--base-url", base, "--token-file", str(tmp_path / "never-open")
    )
    assert code == 1 and not remote.requests


@pytest.mark.parametrize("unsafe", ["permissions", "symlink", "hardlink"])
def test_unsafe_source_token_is_rejected_without_network(remote, tmp_path, capsys, unsafe):
    source = private_file(tmp_path / "source.token")
    if unsafe == "permissions":
        source.chmod(0o644)
    elif unsafe == "symlink":
        link = tmp_path / "linked.token"
        link.symlink_to(source)
        source = link
    else:
        os.link(source, tmp_path / "second-link.token")
    code, result = invoke(
        capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)
    )
    assert code == 1 and result["error"]["code"] == "CREDENTIAL_PERMISSIONS"
    assert not remote.requests


def test_fifo_is_rejected_without_waiting_for_writer(tmp_path):
    fifo = tmp_path / "credential-fifo"
    os.mkfifo(fifo, 0o600)
    failures = []

    def read():
        try:
            connections._read_file(fifo)
        except connections.ConnectionError as error:
            failures.append(error.payload["code"])

    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive(), "Opening a non-regular credential must not block."
    assert failures == ["CREDENTIAL_PERMISSIONS"]


@pytest.mark.parametrize(
    "unsafe",
    [
        "config_permissions",
        "directory_permissions",
        "token_permissions",
        "token_symlink",
        "config_symlink",
        "invalid_config",
    ],
)
def test_unsafe_saved_profile_never_falls_back(saved, remote, monkeypatch, capsys, unsafe):
    config = saved.root / connections.CONFIG_NAME
    token = Path(saved.result["credential_file"])
    if unsafe == "config_permissions":
        config.chmod(0o644)
    elif unsafe == "directory_permissions":
        saved.root.chmod(0o755)
    elif unsafe == "token_permissions":
        token.chmod(0o644)
    elif unsafe == "token_symlink":
        token.unlink()
        token.symlink_to(saved.source)
    elif unsafe == "config_symlink":
        original = config.with_suffix(".fixture")
        config.rename(original)
        config.symlink_to(original)
    else:
        config.write_text("{bad-json}")
    code, _ = invoke(capsys, "api-get", "/api/projects")
    assert code == 1 and not remote.requests


def test_unreadable_configuration_is_not_treated_as_absent(saved, remote, monkeypatch, capsys):
    original = os.stat
    configuration = saved.root / connections.CONFIG_NAME

    def denied(path, *args, **kwargs):
        if path == configuration:
            raise PermissionError("simulated inaccessible profile directory")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(connections.os, "stat", denied)
    forbid_secret_read(monkeypatch)
    code, result = invoke(capsys, "api-get", "/api/projects")
    assert code == 1 and result["error"]["code"] == "CREDENTIAL_PERMISSIONS"
    assert not remote.requests


def test_owned_existing_config_directory_is_tightened_only_on_explicit_import(remote, tmp_path, capsys):
    root = connections.config_directory()
    root.mkdir(mode=0o755)
    unrelated = private_file(root / "unrelated.txt", "inert unrelated fixture")
    source = private_file(tmp_path / "incoming.token")
    code, _ = invoke(capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source))
    assert code == 0 and stat.S_IMODE(root.stat().st_mode) == 0o700
    assert unrelated.read_text() == "inert unrelated fixture\n"


def test_select_default_without_reading_credentials(saved, remote, tmp_path, capsys, monkeypatch):
    source = private_file(tmp_path / "next.token", TOKEN_B)
    code, result = invoke(
        capsys, "connection-add", "other", "--base-url", ORIGIN_B, "--token-file", str(source)
    )
    assert code == 0 and result["default"] is False
    remote.requests.clear()
    forbid_secret_read(monkeypatch)
    code, result = invoke(capsys, "connection-use", "other")
    assert code == 0 and result["default_profile"] == "other"
    assert result["authentication_checked"] is False and not remote.requests


def test_replacement_repairs_missing_local_secret_and_reports_prior_unrevoked_grant(
    saved, remote, tmp_path, capsys
):
    previous = Path(saved.result["credential_file"])
    previous.unlink()
    source = private_file(tmp_path / "next.token", TOKEN_B)
    code, result = invoke(
        capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)
    )
    assert code == 0 and result["default"] is True
    assert result["previous_credential_id"] == GRANT_A and result["previous_grant_revoked"] is False
    assert result["credential_id"] == GRANT_B and Path(result["credential_file"]).exists()
    assert not remote.revoked and all(r.method == "GET" for r in remote.requests)
    assert connections.resolve(selection()).token == TOKEN_B


@pytest.mark.parametrize("revoke", [False, True])
def test_remove_optionally_revokes_the_exact_selected_grant(saved, remote, capsys, monkeypatch, revoke):
    if not revoke:
        forbid_secret_read(monkeypatch)
    code, result = invoke(capsys, "connection-remove", "main", *(["--revoke"] if revoke else []))
    assert code == 0 and result == {"removed": "main", "revoked": revoke, "default_profile": None}
    assert not Path(saved.result["credential_file"]).exists()
    assert saved.source.exists()
    assert remote.revoked == ({TOKEN_A} if revoke else set())
    assert [(r.method, r.url.path) for r in remote.requests] == (
        [("GET", "/auth/session"), ("DELETE", "/auth/tokens")] if revoke else []
    )


def test_failed_revocation_keeps_local_connection(saved, remote, capsys):
    remote.override = lambda request: (
        httpx.Response(503, text=TOKEN_A) if request.method == "DELETE" else None
    )
    code, result = invoke(capsys, "connection-remove", "main", "--revoke")
    assert code == 1 and result["error"]["http_status"] == 503
    assert connections.resolve(selection()).token == TOKEN_A
    assert Path(saved.result["credential_file"]).exists()


def test_concurrent_replacement_during_revocation_is_preserved(saved, remote, tmp_path, capsys):
    source = private_file(tmp_path / "next.token", TOKEN_B)
    args = agent_cli._parser().parse_args(
        ["connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)]
    )

    def during_revoke(request):
        if request.method == "DELETE":
            connections.execute(args, agent_cli.api_request)
        return None

    remote.override = during_revoke
    code, result = invoke(capsys, "connection-remove", "main", "--revoke")
    assert code == 1 and result["error"]["code"] == "CONNECTION_CHANGED"
    assert result["error"]["revoked"] is True
    assert connections.resolve(selection()).token == TOKEN_B
    assert remote.revoked == {TOKEN_A}


@pytest.mark.parametrize("failure", ["before_replace", "after_replace"])
def test_failed_atomic_publication_keeps_a_usable_credential(
    saved, remote, tmp_path, monkeypatch, capsys, failure
):
    source = private_file(tmp_path / "next.token", TOKEN_B)
    before = (saved.root / connections.CONFIG_NAME).read_bytes()
    root_inode = saved.root.stat().st_ino
    with monkeypatch.context() as patch:
        if failure == "before_replace":
            original = os.replace

            def replace(source, destination, **kwargs):
                if destination == connections.CONFIG_NAME:
                    raise OSError("simulated config publication failure")
                return original(source, destination, **kwargs)

            patch.setattr(connections.os, "replace", replace)
        else:
            original = os.fsync

            def fsync(fd):
                info = os.fstat(fd)
                if stat.S_ISDIR(info.st_mode) and info.st_ino == root_inode:
                    raise OSError("simulated directory fsync failure after replacement")
                return original(fd)

            patch.setattr(connections.os, "fsync", fsync)
        code, result = invoke(
            capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)
        )
    assert code == 1 and result["error"]["code"] == "FILE_ERROR"
    current = connections.resolve(selection())
    assert current.token == (TOKEN_A if failure == "before_replace" else TOKEN_B)
    if failure == "before_replace":
        assert (saved.root / connections.CONFIG_NAME).read_bytes() == before
    assert Path(saved.result["credential_file"]).exists()
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in (saved.root / "credentials").iterdir())


def test_concurrent_readers_never_mix_replaced_origin_identity_and_secret(saved, remote, tmp_path):
    source_a = saved.source
    source_b = private_file(tmp_path / "next.token", TOKEN_B)
    start = threading.Event()

    def read_repeatedly():
        start.wait(timeout=5)
        found = []
        for _ in range(40):
            connection = connections.resolve(selection())
            snapshot = (connection.base_url, connection.profile["credential_id"], connection.token)
            assert snapshot in {(ORIGIN_A, GRANT_A, TOKEN_A), (ORIGIN_B, GRANT_B, TOKEN_B)}
            found.append(snapshot)
        return found

    with ThreadPoolExecutor(max_workers=2) as pool:
        readers = [pool.submit(read_repeatedly) for _ in range(2)]
        start.set()
        for index in range(8):
            base, source = (ORIGIN_B, source_b) if index % 2 == 0 else (ORIGIN_A, source_a)
            args = agent_cli._parser().parse_args(
                ["connection-add", "main", "--base-url", base, "--token-file", str(source)]
            )
            connections.execute(args, agent_cli.api_request)
        assert all(len(reader.result(timeout=10)) == 40 for reader in readers)


@pytest.mark.parametrize(
    "patch",
    [
        lambda value: value["credential"].pop("persistent"),
        lambda value: value["credential"].update(expires_at=1_800_000_010),
        lambda value: value["credential"].update(id="unknown"),
        lambda value: value.update(id="unknown"),
    ],
)
def test_malformed_lifetime_or_identity_is_not_treated_as_persistent(remote, tmp_path, capsys, patch):
    identity = copy.deepcopy(account())
    patch(identity)
    remote.identities[TOKEN_A] = identity
    source = private_file(tmp_path / "incoming.token")
    code, result = invoke(
        capsys, "connection-add", "main", "--base-url", ORIGIN_A, "--token-file", str(source)
    )
    assert code == 1 and result["error"]["code"] == "CONNECTION_IDENTITY_INVALID"
