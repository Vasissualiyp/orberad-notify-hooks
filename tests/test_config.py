from __future__ import annotations

import os
from pathlib import Path

import pytest

from orberad_notify_hooks.config import DEFAULT_KINDS, SCHEMA, SecretError, parse, secret


def test_by_default_everything_is_off_and_nothing_is_wrong() -> None:
    found = parse({})
    assert found.errors == ()
    assert [c.id for c in found.channels] == ["desktop", "webhook", "ntfy"]
    assert not any(c.enabled for c in found.channels)
    assert all(c.kinds == DEFAULT_KINDS and c.timeout_s == 5 for c in found.channels)
    assert not found.reminder.enabled and not found.include_screen
    assert (found.min_gap_s, found.burst_max, found.screen_lines) == (10, 30, 20)
    assert (found.screen_chars, found.link_base) == (1500, "")
    names = set(SCHEMA["properties"])
    assert {
        "kinds",
        "desktop.enabled",
        "webhook.enabled",
        "ntfy.kinds",
        "reminder.after_min",
    } <= names
    assert all(p["x-restart"] and "default" in p for p in SCHEMA["properties"].values())


def test_the_page_defaults_are_the_parsers() -> None:
    section: dict = {}
    for name, rule in SCHEMA["properties"].items():
        *table, last = name.split(".")
        (section.setdefault(table[0], {}) if table else section)[last] = rule["default"]
    assert parse(section) == parse({})


def test_a_channel_keeps_its_values_and_may_narrow_the_kinds() -> None:
    found = parse(
        {
            "kinds": ["done", "error"],
            "webhook": {"enabled": True, "url": "https://example.com/hook"},
            "ntfy": {"enabled": True, "kinds": ["error"], "server": "https://ntfy.example.com"},
        }
    )
    desktop, webhook, ntfy = found.channels
    assert desktop.kinds == webhook.kinds == ("done", "error")
    assert ntfy.kinds == ("error",)
    assert webhook.values["url"] == "https://example.com/hook"
    assert ntfy.values["server"] == "https://ntfy.example.com"
    assert found.errors == ()


def test_wrong_values_become_defaults_and_are_named() -> None:
    found = parse(
        {
            "kinds": "done",
            "min_gap_s": True,
            "burst_max": 0,
            "include_screen": "yes",
            "screen_lines": 1000,
            "screen_chars": 1.5,
            "desktop": {"enabled": 1, "command": "notify-send", "timeout_s": float("nan")},
            "webhook": {"header": "Bad: header", "token": "s3cret-value"},
            "ntfy": "on",
            "reminder": {"repeat_min": 2, "max_count": 50, "after_min": "soon"},
        }
    )
    assert found.kinds == DEFAULT_KINDS and found.min_gap_s == 10 and found.burst_max == 30
    assert not found.include_screen and not found.channels[0].enabled
    assert found.channels[0].values["command"] == ()
    assert found.channels[1].values["header"] == ""
    assert (found.reminder.repeat_min, found.reminder.max_count) == (60, 3)
    said = "\n".join(found.errors)
    for name in ("kinds", "min_gap_s", "desktop.command", "webhook.header", "ntfy must"):
        assert name in said
    assert "unknown setting webhook.token" in said and "s3cret" not in said


@pytest.mark.parametrize(
    "value", ["", "https://agents.example.com", "http://127.0.0.1:8080", "http://localhost"]
)
def test_link_bases_that_are_taken(value: str) -> None:
    assert parse({"link_base": value}).link_base == value


@pytest.mark.parametrize(
    "value",
    ["http://example.com", "https://example.com/", "ftp://example.com", "https://a@example.com", 5],
)
def test_link_bases_that_are_refused(value: object) -> None:
    found = parse({"link_base": value})
    assert found.link_base == "" and "link_base" in found.errors[0]


def write(path: Path, text: str, mode: int = 0o600) -> str:
    path.write_text(text)
    path.chmod(mode)
    return str(path)


def test_a_secret_is_read_from_a_private_file(tmp_path: Path) -> None:
    path = write(tmp_path / "topic", "  my-topic\n")
    assert secret({"topic_file": path}, "topic") == "my-topic"
    assert secret({"topic": "plain", "topic_file": path}, "topic") == "plain"
    home = Path(os.environ["HOME"])
    write(home / "t", "from-home")
    assert secret({"token_file": "~/t"}, "token") == "from-home"
    assert secret({}, "token") is None
    # a header or token written in the settings is never read
    assert secret({"header": "Authorization", "token": "x"}, "header") is None
    assert secret({"token": "x"}, "token") is None


def test_files_that_are_refused(tmp_path: Path) -> None:
    cases = {
        "others can read": write(tmp_path / "open", "v", 0o644),
        "cannot read": str(tmp_path / "missing"),
        "empty": write(tmp_path / "empty", " \n"),
        "larger than": write(tmp_path / "big", "x" * 4097),
        "not a regular file": str(tmp_path),
    }
    os.mkfifo(tmp_path / "pipe", 0o600)
    for reason, path in [*cases.items(), ("not a regular file", str(tmp_path / "pipe"))]:
        with pytest.raises(SecretError) as caught:
            secret({"url_file": path}, "url")
        assert reason in str(caught.value) and str(tmp_path) not in str(caught.value)
        assert str(caught.value).startswith("url_file:") and caught.value.code == "secret"


def test_a_secret_from_the_environment() -> None:
    assert secret({"token_env": "MY_TOKEN"}, "token", {"MY_TOKEN": " t "}) == "t"
    for env in ({}, {"MY_TOKEN": "  "}):
        with pytest.raises(SecretError):
            secret({"token_env": "MY_TOKEN"}, "token", env)
