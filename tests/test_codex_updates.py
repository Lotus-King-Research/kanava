import asyncio
from datetime import UTC, datetime

from kanava import codex_updates


def test_refresh_before_startup_and_at_nightly_boundary(monkeypatch):
    times = iter([datetime(2026, 11, 15, 1, 59, 59, 999999, UTC), datetime(2026, 11, 15, 2, tzinfo=UTC)])

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return next(times)

    async def run():
        calls = []
        nightly = asyncio.Event()

        async def refresh(updater):
            calls.append(updater)
            if len(calls) == 2:
                nightly.set()

        monkeypatch.setenv("KANAVA_CODEX_UPDATER", "/path/to/updater")
        monkeypatch.setattr(codex_updates, "datetime", Clock)
        monkeypatch.setattr(codex_updates, "_refresh", refresh)
        async with codex_updates.codex_updates():
            assert calls == ["/path/to/updater"]
            await asyncio.wait_for(nightly.wait(), timeout=1)
        assert calls == ["/path/to/updater"] * 2

    asyncio.run(run())
