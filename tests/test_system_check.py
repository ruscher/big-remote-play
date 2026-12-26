"""Whether Sunshine and Moonlight run is asked for this user alone."""

import os
import subprocess

import pytest

from big_remote_play.utils.system_check import SystemCheck


@pytest.mark.parametrize("owner,running", [(os.getuid(), True), (os.getuid() + 1, False)])
def test_only_this_users_programs_count(monkeypatch, owner, running) -> None:
    def run(argv, **_kwargs):
        if argv[0] == "ps":
            return subprocess.CompletedProcess(argv, 0, "S\n", "")
        users = [argv[index + 1] for index, option in enumerate(argv) if option == "-u"]
        found = not users or str(owner) in users
        return subprocess.CompletedProcess(argv, 0 if found else 1, "4242\n" if found else "", "")

    monkeypatch.setattr(subprocess, "run", run)
    check = SystemCheck()
    assert check.is_sunshine_running() is running
    assert check.is_moonlight_running() is running
