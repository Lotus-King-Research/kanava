"""Minimal process guardian: a model process cannot outlive its owning Kanava service."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    specification = Path(sys.argv[1])
    data = json.loads(specification.read_text())
    expected_parent = data["parent_pid"]
    if os.getppid() != expected_parent:
        return 125
    stopping = False

    def stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    status_path = specification.with_name("process.json")
    status = {
        "host_pid": os.getpid(),
        "parent_pid": expected_parent,
        "started_at": time.time(),
        "state": "running",
    }
    temporary = status_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(status))
    temporary.replace(status_path)
    process = subprocess.Popen(data["command"])
    deadline = None
    while process.poll() is None:
        if os.getppid() != expected_parent:
            stopping = True
        if stopping and deadline is None:
            deadline = time.monotonic() + 2
            # The host and all CLI descendants share this new process group.
            os.killpg(os.getpgrp(), signal.SIGTERM)
        if deadline is not None and time.monotonic() >= deadline:
            os.killpg(os.getpgrp(), signal.SIGKILL)
        time.sleep(0.05)
    status.update(
        state="finished",
        exit_code=process.returncode,
        interrupted=stopping,
        completed_monotonic=time.monotonic(),
        completed_at=time.time(),
    )
    temporary.write_text(json.dumps(status))
    temporary.replace(status_path)
    return process.returncode if process.returncode >= 0 else 128 - process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
