from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from orberad.kernel.paths import Paths

SRC = Path(__file__).resolve().parent.parent / "src"
PERSON = Path(__file__).resolve().parent / "person.py"


def configure(text: str = "") -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text('[plugins]\nextra = ["orberad_notify_hooks:contributor"]\n' + text)


def orberad(*argv: str, expect: int = 0, **env: str) -> subprocess.CompletedProcess:
    path = os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")]))
    words = [sys.executable, "-P", "-m", "orberad", "notify-hooks", *argv]
    # With ORBERAD_AGENT set the program runs as it is, so the refusal is the real one.
    if "ORBERAD_AGENT" not in env:
        words = [sys.executable, "-I", str(PERSON), *words]
    done = subprocess.run(
        words,
        env={**os.environ, "PYTHONPATH": path, **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == expect, done.stdout + done.stderr
    return done


def webhook(url: str) -> str:
    return f'[plugins.notify-hooks.webhook]\nenabled = true\nurl = "{url}"\n'


def test_status_when_nothing_is_set() -> None:
    configure()
    said = orberad().stdout
    assert "desktop  off\n" in said and "reminder off\n" in said
    found = json.loads(orberad("--json").stdout)
    assert [c["id"] for c in found["channels"]] == ["desktop", "webhook", "ntfy"]
    assert all(c["why"] == "off" and not c["ready"] for c in found["channels"])
    assert found["errors"] == [] and "core_notes" not in found


def test_status_names_what_is_missing(tmp_path: Path) -> None:
    configure(
        "[plugins.notify-hooks]\nburst_max = 0\n"
        + webhook("https://example.com/private-path")
        + '[plugins.notify-hooks.ntfy]\nenabled = true\nserver = "https://ntfy.example.com"\n'
        + f'topic_file = "{tmp_path}/none"\n'
        + "[plugins.notify-hooks.reminder]\nenabled = true\n"
    )
    said = orberad().stdout
    assert "webhook  on   ready      permission question error done notify-hooks.reminder" in said
    assert "ntfy     on   not ready  secret: topic_file: cannot read the file" in said
    assert "reminder on   after 15 min, every 60 min, at most 3 times" in said
    assert "setting: burst_max must be" in said and "private-path" not in said
    assert "private-path" not in orberad("--json").stdout


def test_a_test_note_is_sent(receiver) -> None:
    configure(webhook(receiver.url))
    assert orberad("test").stdout == "webhook  sent\n"
    (seen,) = receiver.requests
    assert seen.body["kind"] == "test" and seen.body["title"] == "orberad test notification"


def test_a_test_note_that_fails(receiver) -> None:
    receiver.status = 500
    configure(webhook(receiver.url))
    found = json.loads(orberad("test", "--json", expect=3).stdout)
    assert found == {
        "results": [{"id": "webhook", "ok": False, "error": "the server answered 500"}]
    }
    assert "webhook  failed: the server answered 500" in orberad("test", expect=3).stdout


def test_one_channel_only(receiver, desktop_calls) -> None:
    configure(webhook(receiver.url) + "[plugins.notify-hooks.desktop]\nenabled = true\n")
    orberad("test", "--channel", "desktop")
    assert len(desktop_calls()) == 1 and receiver.requests == []


def test_nothing_enabled() -> None:
    configure()
    assert "no channel is enabled" in orberad("test", expect=2).stderr
    orberad("--channel", "desktop", expect=2)


def test_refused_inside_an_agent() -> None:
    configure()
    orberad(expect=3, ORBERAD_AGENT="box1/claude-1")
