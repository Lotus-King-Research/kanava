"""Refresh the managed Codex CLI before hosted workers start and nightly thereafter."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)


async def _refresh(updater):
    try:
        process = await asyncio.create_subprocess_exec(updater)
    except OSError:
        log.exception("Could not start the Codex updater. Keeping the installed release.")
        return
    try:
        if status := await process.wait():
            log.warning("Codex update failed (exit %s). Keeping the installed release.", status)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            await process.wait()


async def _nightly(updater):
    while True:
        now = datetime.now(UTC)
        next_update = now.replace(hour=2, minute=0, second=0, microsecond=0)
        if next_update <= now:
            next_update += timedelta(days=1)
        await asyncio.sleep((next_update - now).total_seconds())
        await _refresh(updater)


@asynccontextmanager
async def codex_updates():
    updater = os.environ.get("KANAVA_CODEX_UPDATER")
    if not updater:
        yield
        return

    await _refresh(updater)
    task = asyncio.create_task(_nightly(updater))
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
