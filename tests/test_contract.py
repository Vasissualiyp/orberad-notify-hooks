"""The plugin booted with core, and inside a real server."""

from __future__ import annotations

import os
import time
from pathlib import Path

from agentctl_core import builtin
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

TREE = Path(__file__).resolve().parent.parent
SRC = TREE / "src"
ENTRY = "actl_notify_hooks:contributor"


def booted(section: dict) -> Booted:
    config = Config({"plugins": {"extra": [ENTRY], "notify-hooks": section}})
    contributors = builtin.contributors(config=config, env={}, extra=())
    return boot(
        contributors,
        paths=Paths.from_env(),
        config=config,
        disabled=builtin.disabled_owners(config),
    )


def test_core_takes_what_is_contributed(receiver) -> None:
    found = booted({"webhook": {"enabled": True, "url": receiver.url + "/hook"}})
    assert {e.id: e.status for e in found.report}["notify-hooks"] == "ok"
    items = found.points.items
    channels = {c.id: c for c in items("core.notify_channels")}
    assert {"desktop", "webhook", "ntfy"} <= set(channels)
    assert "notify-hooks-reminder" in [w.id for w in items("core.workers")]
    assert "notify-hooks.reminder" in [k.id for k in items("core.notify_kinds")]
    assert "notify-hooks" in [c.name for c in items("core.cli")]
    assert ("notify-hooks", "server") in [(s.owner, s.scope) for s in items("core.settings")]
    note = {"id": "n-1", "kind": "done", "title": "alice-api finished", "ref": "box1/c-1",
            "text": "web/api", "url": "/app/agents/box1/c-1", "count": 0}  # fmt: skip
    channels["webhook"].send(note, {"device": None})
    assert receiver.requests[0].body["title"] == "alice-api finished"


def test_the_contract_holds() -> None:
    assert plugins.contract(TREE) == []


def test_the_page_schema_names_every_setting() -> None:
    found = booted({})
    (schema,) = [s for s in found.points.items("core.settings") if s.owner == "notify-hooks"]
    rules = schema.schema["properties"]
    assert all(rule["title"] and rule["description"] for rule in rules.values())
    assert not set(rules) & set(CONFIG_ONLY)
    # what runs a program or reads a file or the environment is config.toml only
    assert not [n for n in rules if n.endswith(("command", "_file", "_env"))]


def test_the_servers_notes_reach_the_webhook(receiver) -> None:
    from agentctl_core.testing.web import ServerProcess, pair

    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text(
        f'[plugins]\nextra = ["{ENTRY}"]\n'
        "[plugins.notify-hooks.webhook]\nenabled = true\n"
        f'url = "{receiver.url}"\nkinds = ["test", "device"]\n'
    )
    path = os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")]))
    with ServerProcess("--fixture", env={"PYTHONPATH": path}) as server:
        time.sleep(1)  # the notify worker subscribes after the server's first line
        # core's test route reaches one device only; a pairing raises a note for every channel
        pair(server.url, server.pair_link)
        deadline = time.monotonic() + 5
        while not receiver.requests and time.monotonic() < deadline:
            time.sleep(0.05)
    assert [seen.body["kind"] for seen in receiver.requests] == ["device"]


CONFIG_ONLY = {
    "link_base": "https://agents.example.com",
    "desktop.command": ["sh"],
    "webhook.url": "https://hooks.example.com/x",
    "webhook.url_file": "/etc/hostname",
    "webhook.url_env": "HOME",
    "webhook.header": "Authorization",
    "webhook.header_file": "/etc/hostname",
    "webhook.header_env": "HOME",
    "webhook.allow_http": True,
    "ntfy.server": "https://ntfy.example.com",
    "ntfy.topic": "alice",
    "ntfy.topic_file": "/etc/hostname",
    "ntfy.topic_env": "HOME",
    "ntfy.token_file": "/etc/hostname",
    "ntfy.token_env": "HOME",
    "ntfy.allow_http": True,
}


def test_the_settings_page_sets_switches_and_limits_but_no_program_file_or_address() -> None:
    from agentctl_core.testing.web import ServerProcess, pair

    home = plugins.home_with(TREE)
    with ServerProcess(env={"ACTL_HOME": str(home)}) as server:
        session = pair(server.url, server.pair_link)

        def save(values: dict) -> int:
            body = {"owner": "notify-hooks", "values": values}
            return session.post("/api/settings", body).status

        assert save({"desktop.enabled": True, "min_gap_s": 30}) == 200
        assert {name: save({name: value}) for name, value in CONFIG_ONLY.items()} == dict.fromkeys(
            CONFIG_ONLY, 400
        )
    found = plugins.boot_with(TREE, home=home)
    items = found.points.items("core.notify_channels")
    desktop = next(c.send.__self__ for c in items if c.id == "desktop")
    assert desktop.conf.enabled
    assert desktop.settings.min_gap_s == 30
