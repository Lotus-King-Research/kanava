"""Connect a model provider from Kanava: run its CLI's own sign-in and pass on the link and code it gives.

The CLI writes to a terminal nobody sees. Codex gives a link and a one-time code to enter on its page; Claude
and Antigravity give a link whose page gives a code to paste back. Only the link, the one-time code and
Kanava's own words leave this module: never what else the CLI printed, and nothing of it is stored or logged.
"""

from __future__ import annotations

import contextvars
import fcntl
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import providers
from .cli import Cli
from .errors import KanavaError, fail

LIFETIME_SECONDS = 15 * 60
CONFIRM_SECONDS = 90
_OUTPUT_LIMIT = 512 * 1024
_ESCAPES = re.compile(
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[P^_][^\x1b]*\x1b\\|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[ -/]*[0-~]"
)
_LINK = re.compile(r"https://[^\s\x00-\x20\"'<>\x7f]+")
_CODE = re.compile(r"[\x21-\x7e]{4,4096}")
# What a terminal answers when a program asks what it is. Antigravity waits for these before it draws.
_TERMINAL = (
    (b"\x1b[c", b"\x1b[?62;c"),
    (b"\x1b[6n", b"\x1b[1;1R"),
    (b"\x1b]11;?", b"\x1b]11;rgb:0/0/0\x1b\\"),
)


@dataclass(frozen=True)
class Flow:
    arguments: tuple[str, ...]
    # "enter": type the code on the provider's page. "paste": bring back the code the page gives.
    method: str
    hosts: frozenset[str]
    one_time_code: re.Pattern | None = None
    # What the CLI asks first, and the key that takes its default.
    question: str | None = None
    refused: re.Pattern | None = None
    # Whether finishing the sign-in ends the CLI. Antigravity goes on to open its app.
    ends: bool = True


FLOWS = {
    "codex": Flow(
        ("login", "--device-auth"),
        "enter",
        frozenset({"auth.openai.com"}),
        one_time_code=re.compile(r"one-time code[^\n]*\s+(?:\([^)]*\)\s+)?([A-Z0-9]{4}-[A-Z0-9]{4,6})\b"),
    ),
    "claude": Flow(
        ("auth", "login", "--claudeai"),
        "paste",
        frozenset({"claude.ai", "claude.com", "platform.claude.com", "console.anthropic.com"}),
        refused=re.compile(r"invalid code|login failed|oauth error", re.I),
    ),
    "gemini": Flow(
        (),
        "paste",
        frozenset({"accounts.google.com"}),
        question="Select login method",
        refused=re.compile(
            r"authentication failed|invalid_grant|failed to exchange|invalid (?:auth|code)", re.I
        ),
        ends=False,
    ),
}
RUNNING = {"starting", "waiting", "confirming"}


def plain(raw: bytes) -> str:
    return re.sub(r"[\r\n]+", "\n", _ESCAPES.sub(b"\n", raw).decode("utf-8", "replace"))


def link(raw: bytes, hosts: frozenset[str]) -> str | None:
    """The provider's own sign-in page, and no other address the CLI may print."""
    for found in _LINK.findall(plain(raw)):
        if urlsplit(found).hostname in hosts:
            return found
    return None


class SignIn:
    """One run of one provider's sign-in."""

    def __init__(self, workspace, provider: str, connected):
        self.w, self.r = workspace, workspace.repo
        self.provider, self.flow, self.connected = provider, FLOWS[provider], connected
        self.id = "sign_in_" + uuid.uuid4().hex
        self.state, self.url, self.code, self.message = "starting", None, None, None
        self.warnings: list[str] = []
        self.expires = datetime.now(UTC) + timedelta(seconds=LIFETIME_SECONDS)
        self.deadline = time.monotonic() + LIFETIME_SECONDS
        self.ending = threading.Event()
        self.lock = threading.Lock()
        self.pasted: str | None = None
        # The thread keeps the request's actor, for the record of who connected it.
        context = contextvars.copy_context()
        self.thread = threading.Thread(target=context.run, args=(self._run,), daemon=True)

    def view(self) -> dict:
        waiting = self.state == "waiting"
        return {
            "sign_in_id": self.id,
            "provider": self.provider,
            "state": self.state,
            "method": self.flow.method,
            "url": self.url if waiting else None,
            "code": self.code if waiting else None,
            "message": self.message,
            "warnings": self.warnings,
            "expires_at": self.expires.isoformat(timespec="seconds").replace("+00:00", "Z"),
        }

    def submit(self, code: str):
        code = code.strip()
        if self.flow.method != "paste" or self.state != "waiting":
            fail("SIGN_IN_NOT_WAITING", "This sign-in is not waiting for a code.", 409)
        if not _CODE.fullmatch(code):
            fail("SIGN_IN_CODE_INVALID", "Paste the whole code the sign-in page shows.")
        with self.lock:
            self.pasted = code
            self.state = "confirming"

    def cancel(self):
        self.ending.set()
        if self.thread.is_alive() and self.thread is not threading.current_thread():
            self.thread.join(timeout=10)

    def _end(self, state, message=None):
        self.state, self.message = state, message
        self.url = self.code = self.pasted = None

    def _run(self):
        directory = None
        name = providers.PROVIDERS[self.provider]
        try:
            directory = providers.new_directory(self.r, self.provider, uuid.uuid4().hex)
            if self._sign_in(directory):
                self.state = "confirming"
                if providers.signed_in(self.r, self.provider, directory) is not True:
                    self._end("failed", f"{name} did not confirm the sign-in. Connect it again.")
                    return
                if directory is not None:
                    providers.activate(self.r, self.provider, directory)
                    directory = None
                providers.forget(self.r, self.provider)
                self.warnings = self.connected(self.provider)
                self._end("connected")
        except KanavaError as exc:
            self._end("failed", exc.message)
        except (OSError, subprocess.SubprocessError):
            self._end("failed", f"{name}'s command-line tool could not run its sign-in.")
        except Exception:
            self._end("failed", f"The {name} sign-in stopped unexpectedly. Connect it again.")
            raise
        finally:
            if directory is not None:
                providers.remove(directory)

    def _sign_in(self, directory: Path | None) -> bool:
        """Drive the CLI until its sign-in finishes; False once it has failed or been cancelled."""
        name = providers.PROVIDERS[self.provider]
        binary = providers.executable(self.r, self.provider)
        if not binary:
            fail("EXECUTION_FAILED", f"{name}'s command-line tool is not installed.")
        env = providers.environment(self.r, self.provider, directory)
        # The person opens the link where they are; nothing opens on the computer Kanava runs on.
        env.update(TERM="xterm-256color", BROWSER=shutil.which("true") or "true")
        ours, theirs = pty.openpty()
        try:
            # Wide enough that no link wraps.
            fcntl.ioctl(ours, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 4000, 0, 0))
            with tempfile.TemporaryDirectory(prefix="kanava-sign-in-") as cwd:
                specification = Path(cwd) / "command.json"
                specification.write_text(
                    json.dumps({"command": [binary, *self.flow.arguments], "parent_pid": os.getpid()})
                )
                process = subprocess.Popen(
                    [sys.executable, str(Path(__file__).with_name("cli_host.py")), str(specification)],
                    cwd=cwd,
                    env=env,
                    stdin=theirs,
                    stdout=theirs,
                    stderr=theirs,
                    start_new_session=True,
                )
                os.close(theirs)
                theirs = None
                try:
                    return self._follow(process, ours, directory)
                finally:
                    Cli.stop(process)
        finally:
            for descriptor in (ours, theirs):
                if descriptor is not None:
                    os.close(descriptor)

    def _follow(self, process, terminal, directory) -> bool:
        name = providers.PROVIDERS[self.provider]
        raw, since_code, asked, sent, checked = b"", b"", self.flow.question, None, 0.0
        while True:
            if self.ending.is_set():
                self._end("cancelled")
                return False
            now = time.monotonic()
            if now >= self.deadline:
                self._end("failed", "This sign-in ran out of time. Connect it again for a new link.")
                return False
            quiet = True
            if select.select([terminal], [], [], 0.2)[0]:
                try:
                    chunk = os.read(terminal, 65536)
                except OSError:
                    chunk = b""  # The program closed its side.
                if chunk:
                    quiet = False
                    raw = (raw + chunk)[-_OUTPUT_LIMIT:]
                    since_code = (since_code + chunk)[-_OUTPUT_LIMIT:]
                    for question, answer in _TERMINAL:
                        if question in chunk:
                            os.write(terminal, answer)
            finished = process.poll() is not None
            if quiet and asked and asked in plain(raw):
                os.write(terminal, b"\r")
                asked = None
            # A link is read once the CLI has paused, so it is never half of one.
            if self.state == "starting" and (quiet or finished) and not asked:
                self.url = link(raw, self.flow.hosts)
                if self.flow.one_time_code:
                    found = self.flow.one_time_code.search(plain(raw))
                    self.code = found[1] if found else None
                if self.url and (self.code or not self.flow.one_time_code):
                    self.state = "waiting"
            with self.lock:
                pasted, self.pasted = self.pasted, None
            if pasted:
                os.write(terminal, pasted.encode())
                time.sleep(0.3)  # Apart from the code, so Enter is not taken as part of what was pasted.
                os.write(terminal, b"\r")
                sent, since_code, checked = time.monotonic(), b"", time.monotonic()
            refused = sent and self.flow.refused and self.flow.refused.search(plain(since_code))
            if finished:
                if process.returncode == 0:
                    return True
                self._end(
                    "failed",
                    f"{name} did not accept the code. Connect it again for a new one."
                    if sent
                    else f"{name} ended the sign-in before it was finished. Connect it again.",
                )
                return False
            if refused:
                self._end("failed", f"{name} did not accept the code. Connect it again for a new one.")
                return False
            if sent and not self.flow.ends and now - checked > 3:
                if providers.signed_in(self.r, self.provider, directory):
                    return True
                checked = time.monotonic()
            if sent and now - sent > CONFIRM_SECONDS:
                self._end("failed", f"{name} did not confirm the code in time. Connect it again.")
                return False


class ProviderSignIns:
    """The sign-ins under way for one library's account: one for each provider."""

    def __init__(self, workspace, connected):
        self.w, self.connected = workspace, connected
        self.runs: dict[str, SignIn] = {}
        self.lock = threading.Lock()

    def start(self, provider: str) -> dict:
        """Begin a sign-in. One already under way with this provider ends: its link no longer counts."""
        providers.require(provider)
        with self.lock:
            if previous := self.runs.get(provider):
                previous.cancel()
            run = self.runs[provider] = SignIn(self.w, provider, self.connected)
            run.thread.start()
        return run.view()

    def _run(self, provider: str) -> SignIn:
        run = self.runs.get(providers.require(provider))
        if run is None:
            fail("NOT_FOUND", "No sign-in with this provider was started.", 404)
        return run

    def view(self, provider: str) -> dict:
        return self._run(provider).view()

    def under_way(self, provider: str) -> dict | None:
        """The sign-in still waiting or being confirmed, so Settings opened again finds it."""
        run = self.runs.get(provider)
        return run.view() if run and run.state in RUNNING else None

    def submit(self, provider: str, code: str) -> dict:
        run = self._run(provider)
        run.submit(code)
        return run.view()

    def cancel(self, provider: str) -> dict:
        run = self._run(provider)
        run.cancel()
        return run.view()

    def disconnect(self, provider: str) -> dict:
        with self.lock:
            if run := self.runs.pop(providers.require(provider), None):
                run.cancel()
            providers.disconnect(self.w.repo, provider)
            with self.w.repo.transaction() as db:
                self.w.audit(db, "provider:" + provider, "provider.disconnected", {"provider": provider})
        return providers.status(self.w.repo, provider)

    def close(self):
        with self.lock:
            for run in self.runs.values():
                run.ending.set()
            for run in self.runs.values():
                run.cancel()
