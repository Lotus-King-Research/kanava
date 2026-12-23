import re

import pytest

from kanava.__main__ import main
from kanava.server_cli import main as server_main


@pytest.mark.parametrize(
    ("run", "commands"),
    [
        (main, {"agent", "concordance-index", "serve"}),
        (
            server_main,
            {
                "add-user",
                "reset-password",
                "list-users",
                "issue-token",
                "issue-agent",
                "list-agents",
                "revoke-agent",
                "import-library",
                "concordance-sync",
                "backup",
                "backup-native",
                "backup-projects",
                "restore",
                "restore-native",
                "retire-projects",
                "storage-rebuild",
            },
        ),
    ],
)
def test_cli_help_describes_each_command_on_one_line(run, commands, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    with pytest.raises(SystemExit) as exit:
        run(["--help"])
    assert exit.value.code == 0
    lines = capsys.readouterr().out.splitlines()
    entry = re.compile(r" +([a-z-]+) {2,}\S.*")
    first = next(i for i, line in enumerate(lines) if entry.fullmatch(line))
    last = next((i for i in range(first, len(lines)) if not lines[i]), len(lines))
    entries = [entry.fullmatch(line) for line in lines[first:last]]
    assert all(entries)
    assert sorted(match[1] for match in entries) == sorted(commands)
