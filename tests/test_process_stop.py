"""Shutdown handles exit races without concealing genuine signal permission errors."""

import signal
import subprocess
from unittest.mock import Mock

import pytest

from kanava.cli import Cli


@pytest.mark.parametrize('escalating', [False, True])
def test_group_signal_exit_race_reaps_the_owned_process(monkeypatch, escalating):
    process = Mock(pid=1234567)
    process.poll.return_value = None
    process.wait.side_effect = [subprocess.TimeoutExpired('fixture', 3), 0] if escalating else None

    def signal_group(_pid, sig):
        if not escalating or sig == signal.SIGKILL:
            process.poll.return_value = 0
            raise PermissionError('Fixture process group disappeared during exit')

    monkeypatch.setattr('kanava.cli.os.killpg', signal_group)
    Cli.stop(process)
    process.send_signal.assert_not_called()


def test_denied_group_signal_falls_back_to_the_owned_guardian(monkeypatch):
    process = Mock(pid=1234567)
    process.poll.return_value = None
    monkeypatch.setattr('kanava.cli.os.killpg', Mock(side_effect=PermissionError('Group denied')))
    Cli.stop(process)
    process.send_signal.assert_called_once_with(signal.SIGTERM)
    process.wait.assert_called_once_with(timeout=3)


def test_real_signal_permission_failure_is_not_reported_as_success(monkeypatch):
    process = Mock(pid=1234567)
    process.poll.return_value = None
    process.send_signal.side_effect = PermissionError('Direct signal denied')
    monkeypatch.setattr('kanava.cli.os.killpg', Mock(side_effect=PermissionError('Group denied')))
    with pytest.raises(PermissionError):
        Cli.stop(process)
