"""A real `orberad web serve` with the plugin, its fake agent, and the stand-in Bot API as Telegram.

Everything lives in a temporary home with its own tmux server, which the test ends.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from orberad.agents import records
from orberad.kernel.paths import Paths
from orberad.testing import end_tmux, plugins, web

ROOT = Path(__file__).resolve().parents[1]
CHANNEL = "telegram.chat"


def until(found, what: str, seconds: float = 30.0):
    deadline = time.monotonic() + seconds
    while not (value := found()):
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)
    return value


def toml(value) -> str:
    return json.dumps(value)  # a JSON string, number or true/false reads the same in TOML


def prepare(tmp_path: Path, api, *, answers: bool = True, **plugin) -> Path:
    """An ORBERAD_HOME with the plugin turned on and its token in a private file."""
    home = plugins.home_with(ROOT, tmp_path / "home")
    paths = Paths.from_env({"ORBERAD_HOME": str(home)})
    token = tmp_path / "bot-token"
    token.write_text(api.token + "\n")
    token.chmod(0o600)
    settings = {"enabled": True, "token_file": str(token), "api_base": api.url, "delay_s": 0}
    lines = []
    if answers:
        lines += ["[agents]", f"answer_from = [{toml(CHANNEL)}]", ""]
    lines += ["[plugins.telegram]"]
    lines += [f"{key} = {toml(value)}" for key, value in (settings | plugin).items()]
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text("\n".join(lines) + "\n")
    return home


class Chat:
    """The person: their browser (paired with the server) and their phone (the stand-in)."""

    def __init__(self, server, api, home: Path, project: Path) -> None:
        self.server, self.api, self.home = server, api, home
        self.paths = Paths.from_env({"ORBERAD_HOME": str(home)})
        self.http = web.pair(server.url, server.pair_link)
        self.project = project
        project.mkdir(exist_ok=True)

    @property
    def alice(self):
        return self.api.alice

    def post(self, path: str, body: dict) -> dict:
        reply = self.http.post(path, body)
        assert reply.status == 200, (path, reply.status, reply.body)
        return reply.json()

    def status(self) -> dict:
        return self.http.get("/api/x/telegram/status").json()

    def running(self) -> None:
        until(lambda: self.status()["state"] == "polling", "the bot to poll")

    def messages(self) -> list[str]:
        return [m["plain"] for m in self.alice.messages()]

    def wait_message(self, wanted: str) -> dict:
        def found():
            return next((m for m in reversed(self.alice.messages()) if wanted in m["plain"]), None)

        return self.api.wait(found, 30)

    def says(self, text: str, **kwargs) -> int:
        return self.alice.says(text, **kwargs)

    def code(self) -> str:
        return self.post(f"/api/channels/{CHANNEL}/code", {"via": "click"})["code"]

    def link(self) -> str:
        """Link alice's chat with a code of the page; returns the device."""
        self.running()
        self.says(f"/pair {self.code()}")
        self.wait_message("This chat is linked")
        (chat,) = self.status()["chats"]
        return chat["device"]

    def new_agent(self) -> str:
        body = {"kind": "fake", "cwd": str(self.project), "via": "click"}
        ref = self.post("/api/new", body)["card"]["ref"]
        until(lambda: self.state(ref) == "idle", "the agent")
        return ref

    def state(self, ref: str) -> str:
        return records.get(ref).state

    def tell(self, ref: str, text: str) -> None:
        self.post(f"/api/agents/{ref}/send", {"text": text, "via": "click"})

    def asking(self, command: str = "pytest -q") -> str:
        """An agent that waits at a permission prompt for `command`; returns its ref."""
        ref = self.new_agent()
        self.tell(ref, "/perm Bash " + json.dumps({"command": command}))
        until(lambda: self.state(ref) == "needs_permission", "the prompt")
        return ref

    def still_asks(self, ref: str) -> None:
        time.sleep(1.0)
        assert self.state(ref) == "needs_permission"

    def orberad(self, *args: str, env: dict | None = None) -> str:
        """`orberad` in a process of its own that no terminal is above: its shell ends at once."""
        command = shlex.join([sys.executable, "-P", "-m", "orberad", *args])
        out = self.paths.state_dir / f"out-{time.monotonic_ns()}"
        set_env = "".join(f"export {k}={shlex.quote(v)}; " for k, v in (env or {}).items())
        done = f"{shlex.quote(str(out))}"
        script = f"{set_env}({command} </dev/null >{done}.tmp 2>&1; mv {done}.tmp {done}) &"
        subprocess.run(["sh", "-c", script], check=True)
        until(out.exists, "orberad to end")
        return out.read_text()


@contextmanager
def serving(tmp_path: Path, api, tmux_bin: str, **options):
    """(the server's Chat); the tmux server of the home is ended afterwards."""
    home = prepare(tmp_path, api, **options)
    env = {"ORBERAD_HOME": str(home)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ORBERAD_HOME", str(home))
        try:
            with web.ServerProcess(env=env) as server:
                yield Chat(server, api, home, tmp_path / "demo-project")
        finally:
            end_tmux(home, tmux_bin)
