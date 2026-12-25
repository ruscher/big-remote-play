"""configure_firewall.sh runs as root after **Allow in firewall**: which rules it adds, and what it refuses."""

from __future__ import annotations

import subprocess

import pytest
from root_sandbox import SCRIPTS

SCRIPT = "configure_firewall.sh"
PORTS = [f"port={port}" for port in ("47984/tcp", "47989/tcp", "48010/tcp", "47998/udp", "47999/udp", "48000/udp", "5353/udp", "48011/udp")]


@pytest.mark.parametrize("argv", [("abc",), ("-1",), ("47989; id",), ("123456",), ("5",), ("0",), ("65515",), ("47989", "47989")])
def test_invalid_base_port_is_refused(argv):
    result = subprocess.run(["bash", str(SCRIPTS / SCRIPT), "--dry-run", *argv], capture_output=True, text=True, timeout=10, check=False)
    assert (result.returncode, result.stdout) == (2, "")
