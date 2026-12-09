"""Private, origin-bound client profiles for Kanava's native agent credentials.

This stores connection settings only. Account authority and library routing remain
with the server; no browser credentials or translation-library storage are used.
"""

from __future__ import annotations

import argparse
import fcntl
import ipaddress
import json
import math
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx

CONFIG_NAME = "agent-connections.json"
TOKEN_NAME = re.compile(r"credentials/credential_[0-9a-f]{32}\.token")
PROFILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
ACCOUNT_ID = re.compile(r"account_[0-9a-f]{32}")
GRANT_ID = re.compile(r"agent_credential_[0-9a-f]{32}")
COMMANDS = {"connection-add", "connection-list", "connection-use", "connection-status", "connection-remove"}
LEGACY_ENV = ("KANAVA_TOKEN_FILE", "KANAVA_TOKEN")


class ConnectionError(Exception):
    def __init__(self, code, message, **details):
        self.payload = {"code": code, "message": message, **details}
        super().__init__(message)


def _fail(code, message, **details):
    raise ConnectionError(code, message, **details)


def config_directory():
    explicit = os.environ.get("KANAVA_CONFIG_DIR")
    xdg = os.environ.get("XDG_CONFIG_HOME")
    path = (
        Path(explicit)
        if explicit is not None
        else Path(xdg) / "kanava"
        if xdg
        else Path.home() / ".config" / "kanava"
    )
    if not path.is_absolute():
        _fail("CONNECTION_CONFIG", "Kanava's configuration directory must be an absolute path.")
    return path


def origin(value):
    """One canonical origin; never accept credentials, paths or URL overrides."""
    try:
        if (
            not isinstance(value, str)
            or value != value.strip()
            or any(ord(c) <= 32 or ord(c) == 127 for c in value)
            or "\\" in value
        ):
            raise ValueError
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or "?" in value
            or "#" in value
        ):
            raise ValueError
        host = parsed.hostname.encode("idna").decode("ascii").lower()
        if "%" in host:
            raise ValueError
        if ":" in host:
            host = str(ipaddress.IPv6Address(host))
        elif not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split(".")):
            raise ValueError
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            raise ValueError
        host = f"[{host}]" if ":" in host else host
        standard = 443 if parsed.scheme == "https" else 80
        return f"{parsed.scheme}://{host}" + (f":{port}" if port and port != standard else "")
    except (ValueError, UnicodeError):
        _fail(
            "CONNECTION_ORIGIN_INVALID",
            "Use an HTTP(S) origin without credentials, a path, query or fragment.",
        )


def _secure_origin(value):
    parsed = urlsplit(value)
    if parsed.scheme == "https":
        return
    try:
        loopback = parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        _fail("CONNECTION_HTTPS_REQUIRED", "Agent credentials require HTTPS except on loopback.")


def api_path(value):
    """Allow native read-only paths and queries, never an alternate HTTP origin."""
    if (
        not isinstance(value, str)
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
        or "\\" in value
        or "#" in value
    ):
        _fail(
            "API_PATH_INVALID",
            "Use a root-relative /api/ path with an optional query, without fragments or traversal.",
        )
    try:
        parsed = urlsplit(value)
    except ValueError:
        _fail(
            "API_PATH_INVALID",
            "Use a root-relative /api/ path with an optional query, without fragments or traversal.",
        )
    decoded = unquote(parsed.path)
    # Refuse encoded traversal even through a proxy that decodes a path twice.
    while unquote(decoded) != decoded:
        decoded = unquote(decoded)
    if (
        parsed.scheme
        or parsed.netloc
        or not parsed.path.startswith("/api/")
        or not decoded.startswith("/api/")
        or "\\" in decoded
        or any(part in {".", ".."} for part in decoded.split("/"))
        or any(ord(c) < 32 or ord(c) == 127 for c in decoded)
    ):
        _fail(
            "API_PATH_INVALID",
            "Use a root-relative /api/ path with an optional query, without fragments or traversal.",
        )
    return value


def _name(value):
    if not isinstance(value, str) or not PROFILE_NAME.fullmatch(value):
        _fail(
            "CONNECTION_NAME_INVALID",
            (
                "Use a connection name of 1–64 letters, digits, underscores or hyphens, starting with a "
                "letter or digit."
            ),
        )
    return value


def _check_file(fd):
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or info.st_nlink != 1
    ):
        _fail(
            "CREDENTIAL_PERMISSIONS",
            (
                "Connection files must be owned private regular files (mode 0600), without symlinks or hard "
                "links."
            ),
        )


def _read_file(path, *, directory=None, limit=4096):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        _fail(
            "CREDENTIAL_MISSING",
            (
                "The selected connection file is missing. Reconfigure that connection; another credential "
                "will not be substituted."
            ),
        )
    except OSError:
        _fail(
            "CREDENTIAL_PERMISSIONS",
            (
                "The selected connection file cannot be opened safely. Check its ownership, permissions and "
                "symlinks."
            ),
        )
    try:
        _check_file(fd)
        with os.fdopen(fd, "rb", closefd=False) as source:
            value = source.read(limit + 1)
        if len(value) > limit:
            _fail("CONNECTION_CONFIG", "The selected connection file exceeds its size limit.")
        return value
    finally:
        os.close(fd)


def _token(raw):
    try:
        value = raw.decode("ascii").strip() if isinstance(raw, bytes) else raw.strip()
    except (UnicodeError, AttributeError):
        _fail("CREDENTIAL_INVALID", "The selected file must contain one native Kanava agent token.")
    # Both legacy tokens and named grants use secrets.token_urlsafe(32).
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        _fail(
            "CREDENTIAL_INVALID",
            "The selected credential is not a valid native Kanava agent token. No request was sent.",
        )
    return value


def _directory(path, *, parent=None, create=False):
    if create:
        if parent is None:
            Path(path).mkdir(parents=True, exist_ok=True, mode=0o700)
        else:
            try:
                os.mkdir(path, mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError:
        _fail("CREDENTIAL_PERMISSIONS", "The connection directory must be an owned directory, not a symlink.")
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            _fail("CREDENTIAL_PERMISSIONS", "The connection directory must be owned by the current user.")
        if info.st_mode & 0o077:
            if create:
                os.fchmod(fd, 0o700)
            else:
                _fail(
                    "CREDENTIAL_PERMISSIONS",
                    (
                        "Make the Kanava connection directory private (chmod 700) before using saved "
                        "connections."
                    ),
                )
        return fd
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def _store(*, write=False):
    root = config_directory()
    # An existing Kanava directory without this feature's config is not a profile.
    # Do not inspect other files or create directories for ordinary local commands.
    if not write:
        try:
            os.stat(root / CONFIG_NAME, follow_symlinks=False)
        except FileNotFoundError:
            yield None
            return
        except OSError:
            # Permission errors must not conceal a saved default and silently
            # turn its command into an anonymous request to the local service.
            _fail(
                "CREDENTIAL_PERMISSIONS",
                (
                    "The saved connection configuration cannot be inspected safely. Check its directory "
                    "permissions; no fallback connection was used."
                ),
            )
    directory = _directory(root, create=write)
    lock = None
    try:
        lock = os.open(
            ".agent-connections.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory
        )
        _check_file(lock)
        fcntl.flock(lock, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        yield directory
    finally:
        if lock is not None:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)
        os.close(directory)


def _config(directory):
    empty = {"schema_version": 1, "default_profile": None, "profiles": {}}
    if directory is None:
        return empty
    try:
        os.stat(CONFIG_NAME, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return empty
    try:
        data = json.loads(_read_file(CONFIG_NAME, directory=directory, limit=1024 * 1024))
    except (ValueError, UnicodeError):
        _fail("CONNECTION_CONFIG", "The saved connection configuration is invalid JSON.")
    if (
        not isinstance(data, dict)
        or set(data) != set(empty)
        or data.get("schema_version") != 1
        or not isinstance(data.get("profiles"), dict)
    ):
        _fail(
            "CONNECTION_CONFIG",
            "Unsupported saved connection configuration; no fallback connection was used.",
        )
    for name, profile in data["profiles"].items():
        _name(name)
        if (
            not isinstance(profile, dict)
            or not all(
                isinstance(profile.get(key), str) and profile[key]
                for key in (
                    "base_url",
                    "credential_file",
                    "account_id",
                    "username",
                    "library",
                    "credential_id",
                )
            )
            or not TOKEN_NAME.fullmatch(profile["credential_file"])
            or not ACCOUNT_ID.fullmatch(profile["account_id"])
            or not GRANT_ID.fullmatch(profile["credential_id"])
            or profile.get("persistent") is not True
            or profile.get("expires_at", False) is not None
            or origin(profile["base_url"]) != profile["base_url"]
        ):
            _fail(
                "CONNECTION_CONFIG",
                "A saved connection has invalid origin or identity metadata; no fallback was used.",
            )
        _secure_origin(profile["base_url"])
    selected = data["default_profile"]
    if selected is not None and (not isinstance(selected, str) or selected not in data["profiles"]):
        _fail(
            "CONNECTION_CONFIG",
            "The saved default connection is missing; choose it explicitly with connection-use.",
        )
    return data


def _atomic_write(directory, name, data):
    temporary = ".agent-write-" + uuid.uuid4().hex
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def _write_config(directory, data):
    _atomic_write(
        directory,
        CONFIG_NAME,
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n",
    )


def _read_managed(directory, profile):
    credentials = _directory("credentials", parent=directory)
    try:
        return _token(_read_file(profile["credential_file"].split("/")[1], directory=credentials))
    finally:
        os.close(credentials)


@dataclass
class Connection:
    base_url: str
    token: str = field(default="", repr=False)
    source: str = "none"
    name: str | None = None
    profile: dict | None = None

    def headers(self):
        return {"Authorization": "Bearer " + self.token} if self.token else {}

    def metadata(self):
        result = {"profile": self.name, "base_url": self.base_url, "credential_source": self.source}
        if self.profile:
            result.update(
                configuration=str(config_directory() / CONFIG_NAME),
                credential_file=str(config_directory() / self.profile["credential_file"]),
                private_files_verified=True,
            )
        return result


def resolve(args, *, name=None):
    explicit = getattr(args, "profile", None)
    selected_env = os.environ.get("KANAVA_PROFILE")
    no_profile = getattr(args, "no_profile", False)
    if no_profile and (explicit is not None or selected_env is not None or name is not None):
        _fail(
            "CONNECTION_SELECTION_CONFLICT",
            "--no-profile conflicts with a named profile or KANAVA_PROFILE. Unset the selection explicitly.",
        )
    if name and explicit and name != explicit:
        _fail("CONNECTION_SELECTION_CONFLICT", "The positional connection name conflicts with --profile.")
    requested = name if name is not None else explicit if explicit is not None else selected_env
    if requested is not None:
        _name(requested)
    base = getattr(args, "base_url", None)
    if base is None:
        base = os.environ.get("KANAVA_BASE_URL")
    if base is not None:
        base = origin(base)
    if not no_profile:
        with _store() as directory:
            data = _config(directory)
            selected = requested or data["default_profile"]
            if selected is not None:
                _name(selected)
                profile = data["profiles"].get(selected)
                if profile is None:
                    _fail(
                        "CONNECTION_MISSING",
                        "The selected connection is not configured. Run connection-list or connection-add.",
                    )
                target = base if base is not None else profile["base_url"]
                if target != profile["base_url"]:
                    _fail(
                        "CONNECTION_ORIGIN_MISMATCH",
                        (
                            "The requested origin differs from the saved connection. Choose another profile "
                            "or use --no-profile explicitly."
                        ),
                        **{"profile": selected, "base_url": target},
                    )
                if any(key in os.environ for key in LEGACY_ENV):
                    _fail(
                        "CREDENTIAL_CONFLICT",
                        (
                            "A saved profile cannot be mixed with KANAVA_TOKEN or KANAVA_TOKEN_FILE. Unset "
                            "those variables, or use --no-profile with the intended origin."
                        ),
                    )
                return Connection(target, _read_managed(directory, profile), "profile", selected, profile)
    target = base if base is not None else "http://127.0.0.1:8743"
    if any(key in os.environ for key in LEGACY_ENV):
        if base is None:
            _fail(
                "CONNECTION_ORIGIN_REQUIRED",
                "Supply --base-url or KANAVA_BASE_URL when using a legacy environment credential.",
            )
        _secure_origin(target)
        if "KANAVA_TOKEN_FILE" in os.environ:
            path = os.environ["KANAVA_TOKEN_FILE"]
            if not path.strip():
                _fail(
                    "CREDENTIAL_MISSING", "KANAVA_TOKEN_FILE is empty; no other credential was substituted."
                )
            return Connection(target, _token(_read_file(Path(path).expanduser())), "KANAVA_TOKEN_FILE")
        return Connection(target, _token(os.environ["KANAVA_TOKEN"]), "KANAVA_TOKEN")
    return Connection(target)


def _identity(value, token, *, persistent=False):
    if not isinstance(value, dict) or token and token in json.dumps(value):
        _fail(
            "CONNECTION_IDENTITY_INVALID", "Kanava returned invalid or unsafe connection identity metadata."
        )
    if (
        not all(isinstance(value.get(key), str) and value[key] for key in ("id", "username", "library"))
        or not ACCOUNT_ID.fullmatch(value["id"])
        or any(ord(c) < 32 or ord(c) == 127 for key in ("username", "library") for c in value[key])
    ):
        _fail("CONNECTION_IDENTITY_INVALID", "Kanava did not return a complete account and library identity.")
    result = {key: value[key] for key in ("id", "username", "library")}
    grant = value.get("credential")
    if grant is not None:
        if (
            not isinstance(grant, dict)
            or not isinstance(grant.get("id"), str)
            or not GRANT_ID.fullmatch(grant["id"])
            or grant.get("kind") != "agent"
            or grant.get("library") != value["library"]
            or grant.get("persistent") is not True
            or grant.get("expires_at", False) is not None
            or not isinstance(grant.get("label"), str)
            or not grant["label"].strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in grant["label"])
            or not isinstance(grant.get("created_at"), (float, int))
            or not math.isfinite(grant["created_at"])
            or grant.get("last_used_at") is not None
            and (
                not isinstance(grant["last_used_at"], (float, int))
                or not math.isfinite(grant["last_used_at"])
            )
        ):
            _fail(
                "CONNECTION_IDENTITY_INVALID",
                "Kanava did not return a valid persistent agent grant for this library.",
            )
        result["credential"] = {
            key: grant.get(key)
            for key in (
                "id",
                "label",
                "kind",
                "library",
                "created_at",
                "last_used_at",
                "expires_at",
                "persistent",
            )
        }
    elif persistent:
        _fail(
            "PERSISTENT_AGENT_REQUIRED",
            (
                "Use a named persistent agent grant issued with the operator issue-agent command. Legacy 30-"
                "day tokens remain available through the documented environment interface."
            ),
        )
    return result


def verify(client, connection, request):
    account = _identity(
        request(client, "GET", "/auth/session"), connection.token, persistent=connection.profile is not None
    )
    if connection.profile:
        expected = connection.profile
        actual = (account["id"], account["library"], account["credential"]["id"])
        if actual != (expected["account_id"], expected["library"], expected["credential_id"]):
            _fail(
                "CONNECTION_IDENTITY_MISMATCH",
                (
                    "The selected credential identifies a different account, library or grant. Reconfigure "
                    "explicitly; no workflow operation was sent."
                ),
            )
    return account


def _public(name, profile):
    return {
        "name": name,
        **{
            key: profile.get(key)
            for key in (
                "base_url",
                "account_id",
                "username",
                "library",
                "credential_id",
                "credential_label",
                "verified_at",
            )
        },
        "credential_file": str(config_directory() / profile["credential_file"]),
        "configured_lifetime": "until_revoked",
        "authentication_checked": False,
    }


def _add(args, request):
    name = _name(args.name)
    if not args.base_url:
        _fail("CONNECTION_ORIGIN_REQUIRED", "connection-add requires an explicit --base-url origin.")
    target = origin(args.base_url)
    _secure_origin(target)
    token = _token(_read_file(args.token_file.expanduser()))
    with httpx.Client(
        base_url=target, timeout=30, headers={"Authorization": "Bearer " + token}, follow_redirects=False
    ) as client:
        account = _identity(request(client, "GET", "/auth/session"), token, persistent=True)
    grant = account["credential"]
    profile = {
        "base_url": target,
        "account_id": account["id"],
        "username": account["username"],
        "library": account["library"],
        "credential_id": grant["id"],
        "credential_label": grant.get("label"),
        "persistent": True,
        "expires_at": None,
        "verified_at": time.time(),
        "credential_file": "credentials/credential_" + uuid.uuid4().hex + ".token",
    }
    with _store(write=True) as directory:
        data = _config(directory)
        previous = data["profiles"].get(name)
        credentials = _directory("credentials", parent=directory, create=True)
        publication_attempted = False
        try:
            filename = profile["credential_file"].split("/")[1]
            _atomic_write(credentials, filename, token.encode() + b"\n")
            data["profiles"][name] = profile
            if args.make_default:
                data["default_profile"] = name
            # A failed directory fsync may happen after os.replace has already
            # published this config. Keep the new private token on any uncertain
            # publication outcome; an orphan is safer than a broken live profile.
            publication_attempted = True
            _write_config(directory, data)
            if previous:
                try:
                    os.unlink(previous["credential_file"].split("/")[1], dir_fd=credentials)
                except FileNotFoundError:
                    pass
        finally:
            if not publication_attempted:
                try:
                    os.unlink(profile["credential_file"].split("/")[1], dir_fd=credentials)
                except FileNotFoundError:
                    pass
            os.close(credentials)
    result = {
        **_public(name, profile),
        "default": data["default_profile"] == name,
        "authentication_checked": True,
        "credential_lifetime": "until_revoked",
    }
    if previous:
        result.update(previous_credential_id=previous["credential_id"], previous_grant_revoked=False)
    return result


def execute(args, request):
    if args.command == "connection-add":
        return _add(args, request)
    if args.command == "connection-list":
        with _store() as directory:
            data = _config(directory)
            return {
                "configuration": str(config_directory() / CONFIG_NAME),
                "default_profile": data["default_profile"],
                "profiles": [_public(name, profile) for name, profile in sorted(data["profiles"].items())],
            }
    if args.command == "connection-status":
        connection = resolve(args, name=args.name)
        with httpx.Client(
            base_url=connection.base_url, timeout=30, headers=connection.headers(), follow_redirects=False
        ) as client:
            if connection.token:
                account = verify(client, connection, request)
                return {
                    **connection.metadata(),
                    "authenticated": True,
                    "account": account,
                    "credential_lifetime": "until_revoked"
                    if account.get("credential", {}).get("persistent") is True
                    else "unknown_legacy_expiry",
                }
            health = request(client, "GET", "/api/health")
            return {
                **connection.metadata(),
                "authenticated": False,
                "mode": "unauthenticated_service",
                "health": {key: health.get(key) for key in ("status", "version")},
            }
    name = _name(args.name)
    expected = None
    revoked = False
    if args.command == "connection-remove" and args.revoke:
        connection = resolve(args, name=name)
        expected = connection.profile
        with httpx.Client(
            base_url=connection.base_url, timeout=30, headers=connection.headers(), follow_redirects=False
        ) as client:
            verify(client, connection, request)
            response = request(client, "DELETE", "/auth/tokens")
            if not isinstance(response, dict) or response.get("revoked") is not True:
                _fail(
                    "CONNECTION_REVOCATION_UNCONFIRMED",
                    "Kanava did not confirm revocation; the saved connection was retained.",
                )
            revoked = True
    with _store(write=True) as directory:
        data = _config(directory)
        profile = data["profiles"].get(name)
        if not profile:
            _fail("CONNECTION_MISSING", "The named connection is not configured.")
        if expected is not None and profile != expected:
            _fail(
                "CONNECTION_CHANGED",
                "The profile changed during revocation. Its replacement was preserved.",
                revoked=revoked,
            )
        if args.command == "connection-use":
            data["default_profile"] = name
            _write_config(directory, data)
            return {"default_profile": name, **_public(name, profile)}
        credentials = None
        try:
            os.stat("credentials", dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            credentials = _directory("credentials", parent=directory)
        try:
            del data["profiles"][name]
            if data["default_profile"] == name:
                data["default_profile"] = None
            _write_config(directory, data)
            if credentials is not None:
                try:
                    os.unlink(profile["credential_file"].split("/")[1], dir_fd=credentials)
                except FileNotFoundError:
                    pass
        finally:
            if credentials is not None:
                os.close(credentials)
    return {"removed": name, "revoked": revoked, "default_profile": data["default_profile"]}


def register(commands):
    add = commands.add_parser(
        "connection-add",
        help="Save a private named agent connection, verified against its exact origin/account/library.",
    )
    add.add_argument("name")
    add.add_argument("--base-url", default=argparse.SUPPRESS)
    add.add_argument("--token-file", type=Path, required=True)
    add.add_argument("--default", dest="make_default", action="store_true")
    commands.add_parser(
        "connection-list",
        help="List saved connection metadata without reading credentials or contacting servers.",
    )
    use = commands.add_parser(
        "connection-use", help="Choose the saved default connection for future agent commands."
    )
    use.add_argument("name")
    status = commands.add_parser(
        "connection-status",
        help=(
            "Check the selected origin, actual account, fixed library and agent grant without showing "
            "credentials."
        ),
    )
    status.add_argument("name", nargs="?")
    status.add_argument("--base-url", default=argparse.SUPPRESS)
    remove = commands.add_parser(
        "connection-remove",
        help="Remove a saved connection; --revoke also revokes that exact server credential.",
    )
    remove.add_argument("name")
    remove.add_argument("--revoke", action="store_true")
