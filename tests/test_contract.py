"""The plugin as core sees it: it loads, declares, and does nothing until it is turned on."""

from pathlib import Path

from agentctl_core.testing import plugins

ROOT = Path(__file__).resolve().parents[1]


def test_the_plugin_meets_the_contract():
    assert plugins.contract(ROOT) == []


def test_it_loads_and_declares(tmp_path):
    booted = plugins.boot_with(ROOT, home=tmp_path / "home")
    assert plugins.report_of(booted, "telegram").status == "ok", booted.report
    assert [c.id for c in booted.points.items("core.person_channels")] == ["telegram.chat"]
    workers = {w.id for w in booted.points.items("core.workers")}
    assert {"telegram.poll", "telegram.notify"} <= workers
    (command,) = [c for c in booted.points.items("core.cli") if c.name == "telegram"]
    assert command.inside_agent == "refuse"


def test_off_by_default_it_reads_and_writes_nothing(tmp_path):
    booted = plugins.boot_with(ROOT, home=tmp_path / "home")
    for worker in booted.points.items("core.workers"):
        if worker.id.startswith("telegram."):
            worker.run(__import__("threading").Event())  # returns at once
    assert not list((tmp_path / "home").rglob("plugins/telegram/*"))
