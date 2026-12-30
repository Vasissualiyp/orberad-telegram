"""Telegram for orberad: your own bot shows your agents and takes your answers.

`register` only declares. The app is put together when core has booted; the token is read and
Telegram is asked for the first time by a worker of the web server, and only when the config file
turns the plugin on.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from orberad.kernel.contrib import (
    AssetBundle,
    CliCommand,
    DoctorCheck,
    PersonChannel,
    Policy,
    RateCategory,
    Route,
    SettingsSchema,
    Worker,
)

from orberad_telegram import config, routes, workers
from orberad_telegram.app import App
from orberad_telegram.doctor import check

__version__ = "0.1.1"

CHANNEL = "telegram.chat"
STATIC = Path(__file__).parent / "static"
_built: list[App] = []  # the app of this process, once core has booted


def running_app() -> App:
    """The app of this process, for the command line."""
    if not _built:
        raise RuntimeError("core has not booted")
    return _built[-1]


def _current() -> App | None:
    return _built[-1] if _built else None


class _Contributor:
    id = "telegram"
    owner = "telegram"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ("limits",)

    def register(self, api: Any) -> None:
        def build(booted: Any) -> None:
            settings = config.parse(booted.config.section("plugins.telegram"), api.settings)
            _built[:] = [
                App(
                    settings,
                    store=api.store,
                    lock=api.paths.state_dir / "plugins" / "telegram" / "poll.lock",
                    channel=lambda: api.person_channel(CHANNEL),
                    backend=lambda: booted.services.get("core.backend"),
                    service=booted.services.get,
                    now=api.clock.now,
                    monotonic=api.clock.monotonic,
                    log=api.log,
                )
            ]

        api.on_ready(build)
        add = api.points.contribute
        add("core.settings", SettingsSchema("telegram", "server", config.SCHEMA))
        add("core.person_channels", PersonChannel(CHANNEL, "Telegram chat"))
        add(
            "core.workers", Worker("telegram.poll", run=lambda stop: workers.poll(_current(), stop))
        )
        add(
            "core.workers",
            Worker("telegram.notify", run=lambda stop: workers.notify(_current(), stop)),
        )
        add("core.rate_limits", RateCategory("telegram-test", 6))
        for method, path, handler, policy, doc in (
            ("GET", "status", routes.status, Policy(role="owner"), "what the bot does"),
            (
                "POST",
                "prefs",
                routes.prefs,
                Policy(role="owner", human=True, audit="telegram.prefs"),
                "what a chat is told",
            ),
            (
                "POST",
                "test",
                routes.test,
                Policy(role="owner", human=True, rate="telegram-test"),
                "a test message to a linked chat",
            ),
            (
                "POST",
                "unlink",
                routes.unlink,
                Policy(role="owner", human=True, step_up=True, audit="telegram.unlink"),
                "end a linked chat",
            ),
        ):
            target = routes.bound(handler, running_app)
            add("core.routes", Route(method, f"/api/x/telegram/{path}", target, policy, doc))
        add(
            "core.cli",
            CliCommand(
                "telegram",
                "your Telegram bot: what it does, link and unlink chats",
                "orberad_telegram.cli:Command",
                inside_agent="refuse",
            ),
        )
        add("core.doctor_checks", DoctorCheck("telegram.bot", lambda: check(_current())))
        add(
            "core.assets",
            AssetBundle(
                "telegram",
                str(STATIC),
                entries=("entry.js",),
                surface="app",
                css=("telegram.css",),
            ),
        )


def contributor() -> _Contributor:
    return _Contributor()
