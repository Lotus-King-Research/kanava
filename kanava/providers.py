"""Which sign-in an account's work uses with each model provider, and what that provider's own CLI says of it.

On a server an account can connect its own sign-in, kept beside its libraries and outside every backup; until
it does, its work uses the server's. On a personal computer the sign-in is the one the person's CLIs already
hold. Kanava reads no credential: it runs each CLI's own status command.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .errors import fail

PROVIDERS = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini"}
FOLDER = "provider-sign-ins"
CURRENT = "current"
STATUS_SECONDS = 30
_NAME = re.compile(r"[0-9a-f]{32}")
_VERSION = re.compile(r"\b\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?\b")
_GOOGLE_KEYS = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "AGY_ADC_AUTH",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_GEMINI_BASE_URL",
)
_answers: dict[tuple, tuple[float, dict]] = {}
_reading: dict[tuple, threading.Lock] = {}
_guard = threading.Lock()
# Sign-ins under way: not in use yet, and not to be cleared away as old ones.
_staged: set[str] = set()


def require(provider: str) -> str:
    if provider not in PROVIDERS:
        fail("NOT_FOUND", "Kanava has no such model provider.", 404)
    return provider


def folder(repo, provider: str) -> Path | None:
    """Where an account's own sign-ins with a provider are kept: on a server only."""
    root = getattr(repo, "hosted_root", None)
    return None if root is None else Path(root) / FOLDER / provider


def own_directory(repo, provider: str) -> Path | None:
    """The account's own sign-in. One that lapses stays the account's: work never moves to another."""
    base = folder(repo, provider)
    if base is None:
        return None
    try:
        name = (base / CURRENT).read_text().strip()
    except OSError:
        return None
    return base / name if _NAME.fullmatch(name) else None


def scope(repo, provider: str) -> str:
    if getattr(repo, "hosted_server_root", None) is None:
        return "computer"
    return "account" if own_directory(repo, provider) else "server"


def environment(repo, provider: str, directory: Path | None = None) -> dict:
    """The environment a provider's CLI runs in: one sign-in, and never an API key found in Kanava's own."""
    env = dict(os.environ)
    server = getattr(repo, "hosted_server_root", None)
    directory = directory or own_directory(repo, provider)
    if provider == "codex":
        # Saved ChatGPT authentication belongs to Codex. Never switch to API-key billing implicitly.
        env.pop("OPENAI_API_KEY", None)
        env.pop("CODEX_API_KEY", None)
        if directory:
            env["CODEX_HOME"] = str(directory)
    elif provider == "claude":
        # Never another billing or provider, nor the settings of a Claude Code session Kanava was started
        # from: those stop its model list renewing.
        for key in list(env):
            if key.startswith(("ANTHROPIC_", "CLAUDE")) and key != "CLAUDE_CONFIG_DIR":
                env.pop(key)
        if directory or server:
            env["CLAUDE_CONFIG_DIR"] = str(directory or Path(server) / "claude")
        env["DISABLE_AUTOUPDATER"] = "1"
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    else:
        for key in _GOOGLE_KEYS:
            env.pop(key, None)
        if directory or server:
            env["HOME"] = str(directory or Path(server) / "antigravity" / "home")
    return env


def executable(repo, provider: str) -> str | None:
    if provider == "gemini":
        server = getattr(repo, "hosted_server_root", None)
        return shutil.which("agy" if server is None else str(Path(server) / "antigravity" / "agy"))
    if provider == "claude" or getattr(repo, "hosted_root", None):
        return shutil.which(provider)
    with repo.connection() as db:
        settings, _ = repo.setting(db, "global", "execution", {})
    return shutil.which(settings.get("executable", "codex"))


def signed_in_at(repo, provider: str) -> float | None:
    """When the sign-in in use last changed, for work that stopped for want of one."""
    directory, base = own_directory(repo, provider), folder(repo, provider)
    env = environment(repo, provider)
    if provider == "codex":
        kept = Path(env.get("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
    elif provider == "claude":
        kept = Path(env.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / ".credentials.json"
    else:
        server = getattr(repo, "hosted_server_root", None)
        kept = Path(server) / "antigravity" / "enabled" if server and not directory else None
    times = []
    for path in (kept, base / CURRENT if directory else None):
        try:
            times.append(path.stat().st_mtime)
        except (AttributeError, OSError):
            continue
    return max(times, default=None)


def _run(args, env, timeout):
    with tempfile.TemporaryDirectory(prefix="kanava-provider-") as cwd:
        return subprocess.run(
            args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout
        )


def _codex(binary, env):
    result = _run([binary, "login", "status"], env, 20)
    said = result.stdout + result.stderr
    if "Logged in using ChatGPT" in said:
        return True, None, "ChatGPT"
    if "Logged in using an API key" in said:
        return False, None, "Codex holds an API key. Kanava uses only a ChatGPT sign-in: connect one."
    if "Not logged in" in said:
        return False, None, None
    return None, None, "Codex did not say whether it is signed in."


def _claude(binary, env):
    result = _run([binary, "auth", "status", "--json"], env, 20)
    try:
        status = json.loads(result.stdout)
        signed_in, method = status["loggedIn"], status.get("authMethod")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, None, "Claude Code did not say whether it is signed in."
    if signed_in is True and method == "claude.ai":
        email, plan = status.get("email"), status.get("subscriptionType")
        named = isinstance(plan, str) and re.fullmatch(r"[A-Za-z][A-Za-z _-]{0,30}", plan)
        return (
            True,
            email if isinstance(email, str) and len(email) <= 254 and email.isprintable() else None,
            f"Claude {plan.replace('_', ' ').title()} subscription" if named else "Claude subscription",
        )
    if signed_in is True:
        return False, None, "Claude Code is signed in without a Claude subscription: connect one."
    return False, None, None


def _gemini(binary, env):
    result = _run([binary, "models"], env, 45)
    if not result.returncode and re.search(r"^gemini-", result.stdout, re.M):
        return True, None, "Google, through Antigravity"
    if re.search(r"sign in|not signed in|authentication required", result.stdout + result.stderr, re.I):
        return False, None, None
    return None, None, "Antigravity did not say whether it is signed in."


_STATUS = {"codex": _codex, "claude": _claude, "gemini": _gemini}


def signed_in(repo, provider: str, directory: Path | None = None) -> bool | None:
    """What the CLI says now of one sign-in, uncached."""
    binary = executable(repo, provider)
    if not binary:
        return None
    try:
        return _STATUS[provider](binary, environment(repo, provider, directory))[0]
    except (OSError, subprocess.SubprocessError):
        return None


def _probe(repo, provider: str) -> dict:
    held = scope(repo, provider)
    answer = {
        "provider": provider,
        "name": PROVIDERS[provider],
        "scope": held,
        "installed": False,
        "version": None,
        "signed_in": None,
        "identity": None,
        "detail": None,
    }
    binary = executable(repo, provider)
    if not binary:
        return {**answer, "detail": f"{PROVIDERS[provider]}'s command-line tool is not installed."}
    env = environment(repo, provider)
    try:
        version = _VERSION.search(_run([binary, "--version"], env, 15).stdout)
        answer.update(installed=True, version=version[0] if version else None)
        server = getattr(repo, "hosted_server_root", None)
        if (
            provider == "gemini"
            and held == "server"
            and not (Path(server) / "antigravity" / "enabled").is_file()
        ):
            return {**answer, "signed_in": False}
        found, identity, detail = _STATUS[provider](binary, env)
    except subprocess.TimeoutExpired:
        return {**answer, "installed": True, "detail": f"{PROVIDERS[provider]} did not answer in time."}
    except OSError:
        return {**answer, "detail": f"{PROVIDERS[provider]}'s command-line tool could not run."}
    # Whose sign-in the server uses is its operator's to tell.
    return {
        **answer,
        "signed_in": found,
        "identity": identity if held != "server" else None,
        "detail": detail,
    }


def _key(repo, provider):
    # One answer for the account, whichever of its libraries asks.
    return (str(getattr(repo, "hosted_root", None) or repo.directory), provider)


def status(repo, provider: str) -> dict:
    """What a provider's CLI says of the sign-in this account's work uses, kept a moment."""
    key = _key(repo, require(provider))
    with _guard:
        reading = _reading.setdefault(key, threading.Lock())
    with reading:
        kept = _answers.get(key)
        if kept and time.monotonic() - kept[0] < STATUS_SECONDS:
            return dict(kept[1])
        answer = _probe(repo, provider)
        _answers[key] = (time.monotonic(), answer)
        return dict(answer)


def forget(repo, provider: str):
    """The sign-in changed: ask its CLI again next time."""
    _answers.pop(_key(repo, provider), None)


def new_directory(repo, provider: str, name: str) -> Path | None:
    """A place for one new sign-in, apart from the one in use until it is confirmed."""
    base = folder(repo, provider)
    if base is None:
        return None
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = base / name
    _staged.add(name)
    directory.mkdir(mode=0o700)
    return directory


def activate(repo, provider: str, directory: Path):
    """Use a confirmed sign-in from the next attempt on. Work under way keeps the one it started with."""
    base = folder(repo, provider)
    previous = own_directory(repo, provider)
    pending = base / (CURRENT + ".new")
    pending.write_text(directory.name)
    pending.chmod(0o600)
    os.replace(pending, base / CURRENT)
    _staged.discard(directory.name)
    _discard(base, {directory.name, previous.name if previous else ""})
    forget(repo, provider)


def remove(directory: Path):
    """Remove a sign-in's folder, though a CLI that is just ending may still write in it."""
    _staged.discard(directory.name)
    for _ in range(10):
        shutil.rmtree(directory, ignore_errors=True)
        if not directory.exists():
            return
        time.sleep(0.3)


def _discard(base: Path, keep: set[str]):
    for path in base.iterdir() if base.is_dir() else ():
        if (
            path.is_dir()
            and not path.is_symlink()
            and _NAME.fullmatch(path.name)
            and path.name not in keep | _staged
        ):
            remove(path)


def sweep(account_root: Path):
    """As the server starts, drop sign-ins that were replaced or never finished."""
    for provider in PROVIDERS:
        base = Path(account_root) / FOLDER / provider
        try:
            current = (base / CURRENT).read_text().strip()
        except OSError:
            current = ""
        _discard(base, {current})


_SIGN_OUT = {"codex": ("logout",), "claude": ("auth", "logout")}


def disconnect(repo, provider: str):
    """End the account's own sign-in and remove it. Its work then uses the server's, where there is one."""
    directory = own_directory(repo, provider)
    if directory is None:
        fail(
            "SIGN_IN_NOT_OWN",
            f"This account has no {PROVIDERS[provider]} sign-in of its own to disconnect.",
            409,
        )
    env, binary = environment(repo, provider), executable(repo, provider)
    (folder(repo, provider) / CURRENT).unlink(missing_ok=True)
    if binary and provider in _SIGN_OUT:
        try:
            _run([binary, *_SIGN_OUT[provider]], env, 20)
        except (OSError, subprocess.SubprocessError):
            pass  # The sign-in is removed below either way.
    _discard(folder(repo, provider), set())
    forget(repo, provider)
