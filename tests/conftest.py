"""Every test lives in temporary homes and reaches this computer only.

Core's isolation gives each test its own homes and refuses every socket that does not go to
loopback; its homeguard refuses every child process whose home is not temporary.
"""

import pytest

from fake_bot_api import FakeBotApi

pytest_plugins = ["agentctl_core.testing.isolation", "agentctl_core.testing.homeguard"]


@pytest.fixture
def api():
    """A stand-in Bot API on 127.0.0.1."""
    with FakeBotApi() as server:
        yield server
