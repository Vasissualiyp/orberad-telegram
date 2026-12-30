"""The two guards of the test run are on: no child with a real home, no socket to the outside."""

import socket
import subprocess
import sys

import pytest
from agentctl_core.testing import homeguard


def test_a_child_with_a_home_that_is_not_temporary_is_refused():
    with pytest.raises(homeguard.RealHome):
        subprocess.run([sys.executable, "-c", ""], env={"HOME": "/nonexistent-home"}, check=False)


@pytest.mark.parametrize("address", [("192.0.2.1", 443), ("2001:db8::1", 443)])
def test_a_socket_to_another_machine_is_refused(address):
    family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
    with socket.socket(family) as sock, pytest.raises(OSError, match="only connect to loopback"):
        sock.connect(address)


def test_a_name_of_another_machine_is_not_resolved():
    with pytest.raises(OSError, match="may not resolve"):
        socket.getaddrinfo("example.com", 443)
