"""The two loops of the web server: ask Telegram, and tell the chats."""

from __future__ import annotations

import threading
import traceback

from orberad_telegram import menu, pusher
from orberad_telegram.app import App
from orberad_telegram.notifier import Notifier
from orberad_telegram.poll import Poller

NOTIFY_EVERY_S = 3.0


def poller_of(app: App) -> Poller:
    return Poller(
        app.connect,
        lambda update, late: app.inbound.handle(update, late),  # noqa: PLW0108 - set by connect()
        status=app.status,
        store=app.poll_store,
        lock=app.lock,
        ready=menu.publish_commands,
        monotonic=app.monotonic,
        log=app.log,
    )


def poll(app: App | None, stop: threading.Event) -> None:
    if app is None or not app.settings.enabled:
        return
    app.stop = stop
    poller_of(app).run(stop)


def look(app: App, notifier: Notifier) -> None:
    """One pass over what there is to tell, in the process that runs the bot."""
    if app.chat is None or not app.status.persist:
        return
    for tell in (lambda: pusher.tick(app), notifier.tick):
        try:
            tell()
        except Exception as error:
            trace = "".join(traceback.format_tb(error.__traceback__))
            app.log.warning("telegram: telling failed: %s\n%s", type(error).__name__, trace)


def notify(app: App | None, stop: threading.Event) -> None:
    if app is None or not app.settings.enabled:
        return
    notifier = Notifier(app)
    while not stop.wait(NOTIFY_EVERY_S):
        look(app, notifier)
