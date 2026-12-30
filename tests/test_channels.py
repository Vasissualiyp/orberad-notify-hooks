from __future__ import annotations

from pathlib import Path

import pytest
from orberad.kernel import log
from orberad.kernel.clock import FakeClock

from orberad_notify_hooks import channels as module
from orberad_notify_hooks.channels import Desktop, Ntfy, Webhook, screen_text
from orberad_notify_hooks.config import parse
from orberad_notify_hooks.gate import Gate

NOTE = {
    "id": "n-0a1b2c3d4e5f",
    "kind": "permission",
    "title": "alice-api needs permission",
    "text": "web/api",
    "ref": "box1/claude-0a1b2c3d4e5f",
    "url": "/app/agents/box1/claude-0a1b2c3d4e5f",
    "since": "2030-01-01T12:00:00+00:00",
    "ts": "2030-01-01T12:00:05+00:00",
    "count": 1,
}
KEY = "sk-ant-" + "a1" * 20


def make(kind: type, section: dict, screen=None):
    settings = parse(section)
    gate = Gate(
        min_gap_s=settings.min_gap_s, burst_max=settings.burst_max, now=FakeClock().monotonic
    )
    conf = settings.channels[["desktop", "webhook", "ntfy"].index(kind.id)]
    return kind(conf, settings, gate, log=log.get("notify-hooks"), screen=screen)


def webhook(receiver, screen=None, **more):
    own = {"enabled": True, "url": receiver.url + "/hook", **more.pop("webhook", {})}
    return make(Webhook, {"webhook": own, **more}, screen)


def test_desktop_fills_the_template_with_one_word_each(desktop_calls, tmp_path: Path) -> None:
    channel = make(Desktop, {"desktop": {"enabled": True}})
    title = f'-t "quoted" $(touch {tmp_path}/ran) {{text}}'
    channel.send({"kind": "permission", "title": title, "text": "web/api"}, {})
    assert desktop_calls() == [["-a", "orberad", "-u", "critical", "--", title, "web/api"]]
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize(("kind", "urgency"), [("done", "normal"), ("test", "low")])
def test_desktop_urgency(desktop_calls, kind: str, urgency: str) -> None:
    make(Desktop, {"desktop": {"enabled": True}}).deliver({"kind": kind, "title": "t"})
    assert desktop_calls()[0][3] == urgency


def test_an_own_desktop_command_gets_kind_and_link(desktop_calls) -> None:
    own = {"enabled": True, "command": ["notify-send", "{kind}", "at={link}"]}
    make(Desktop, {"desktop": own, "link_base": "https://agents.example.com"}).send(NOTE, {})
    link = "https://agents.example.com/app/agents/box1/claude-0a1b2c3d4e5f"
    assert desktop_calls() == [["permission", f"at={link}"]]


def test_a_missing_program_is_said_and_never_raised(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, warnings
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    channel = make(Desktop, {"desktop": {"enabled": True}})
    monkeypatch.setattr(module.sys, "platform", "linux")
    assert channel.ready() == "missing program notify-send"
    channel.send(NOTE, {})
    channel.send(NOTE, {})
    assert warnings() == [
        "notify-hooks: desktop failed: desktop notifications need notify-send (libnotify) "
        "or a desktop.command"
    ]


def test_a_system_without_a_default_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.sys, "platform", "sunos5")
    assert make(Desktop, {"desktop": {"enabled": True}}).ready() == "set desktop.command"


def test_a_failing_command_is_logged_not_raised(monkeypatch: pytest.MonkeyPatch, warnings) -> None:
    monkeypatch.setenv("FAKE_NOTIFY_EXIT", "4")
    make(Desktop, {"desktop": {"enabled": True}}).send(NOTE, {})
    assert warnings() == [
        "notify-hooks: desktop failed: notify-send exited 4: fake notify-send failed"
    ]


def test_a_slow_command_is_given_up_without_quoting_the_note(warnings) -> None:
    own = {"enabled": True, "command": ["sleep", "5", "{title}"], "timeout_s": 0.2}
    # the title is the second number for `sleep`
    make(Desktop, {"desktop": own}).send({**NOTE, "title": "7"}, {})
    assert warnings() == ["notify-hooks: desktop failed: sleep took more than 0.2 s"]


def test_a_channel_that_is_off_says_nothing(receiver, desktop_calls, warnings) -> None:
    make(Desktop, {}).send(NOTE, {})
    make(Webhook, {"webhook": {"url": receiver.url}}).send(NOTE, {})
    assert desktop_calls() == [] and receiver.requests == [] and warnings() == []


def test_the_webhook_body(receiver) -> None:
    screen_asked: list[str] = []
    channel = webhook(receiver, screen_asked.append, link_base="https://agents.example.com")
    channel.send(NOTE, {"device": None})
    (seen,) = receiver.requests
    assert seen.body == {
        "v": 1,
        "id": "n-0a1b2c3d4e5f",
        "kind": "permission",
        "title": "alice-api needs permission",
        "text": "web/api",
        "ref": "box1/claude-0a1b2c3d4e5f",
        "host": "box1",
        "link": "https://agents.example.com/app/agents/box1/claude-0a1b2c3d4e5f",
        "since": "2030-01-01T12:00:00+00:00",
        "ts": "2030-01-01T12:00:05+00:00",
    }
    assert screen_asked == []
    assert seen.headers["content-type"] == "application/json"
    assert seen.headers["user-agent"] == "orberad-notify-hooks/0.1.0"


def test_a_bare_note_has_only_what_is_known(receiver) -> None:
    webhook(receiver).send({"kind": "done", "title": "t"}, {})
    body = receiver.requests[0].body
    assert set(body) == {"v", "id", "kind", "title", "text", "ts"}


def test_the_pane_is_cleaned_redacted_and_cut(receiver) -> None:
    raw = "\n".join(f"\x1b[31mline {n}\x1b[0m" for n in range(58)) + f"\nkey {KEY}\nend\n\n"
    webhook(receiver, lambda ref: raw, include_screen=True).send(NOTE, {})
    screen = receiver.requests[0].body["screen"]
    assert "\x1b" not in screen and KEY not in screen and "‹redacted:anthropic›" in screen
    lines = screen.split("\n")
    assert len(lines) == 20 and lines[0] == "line 40" and lines[-1] == "end"
    assert len(screen_text("x" * 5000, lines=20, chars=1500)) == 1500


def test_the_screen_cap_keeps_the_newest_characters() -> None:
    raw = "old " * 1000 + "the newest line"
    cut = screen_text(raw, lines=20, chars=100)
    assert len(cut) == 100 and cut.endswith("the newest line")


def test_a_pane_that_cannot_be_read(receiver) -> None:
    class Down(Exception):
        code = "host_down"

    def screen(ref: str) -> str:
        raise Down

    webhook(receiver, screen, include_screen=True).send(NOTE, {})
    body = receiver.requests[0].body
    assert body["screen_error"] == "host_down" and "screen" not in body


def test_the_header_secret_comes_from_a_file(receiver, tmp_path: Path, warnings) -> None:
    file = tmp_path / "auth"
    file.write_text("Bearer abc\n")
    file.chmod(0o600)
    own = {"header": "Authorization", "header_file": str(file)}
    webhook(receiver, webhook=own).send(NOTE, {})
    assert receiver.requests[0].headers["authorization"] == "Bearer abc"

    file.write_text("abc\ndef-private")
    channel = webhook(receiver, webhook=own)
    assert channel.ready().startswith("secret: header:")
    channel.send(NOTE, {})
    assert len(receiver.requests) == 1 and "def-private" not in "".join(warnings())


@pytest.mark.parametrize(
    ("own", "why"),
    [
        ({"url": ""}, "no url"),
        ({"url": "http://example.com/x"}, "http:// is only for this machine"),
        ({"header": "Authorization"}, "secret: header: set header_file"),
        ({"header_env": "PATH"}, "no header name"),
        ({"url": "", "url_env": "NOT_SET_ANYWHERE"}, "secret: url_env"),
    ],
)
def test_why_the_webhook_is_not_ready(receiver, own: dict, why: str) -> None:
    assert why in webhook(receiver, webhook=own).ready()


def ntfy(receiver, **more):
    own = {"enabled": True, "server": receiver.url, "topic": "agents", **more.pop("ntfy", {})}
    return make(Ntfy, {"ntfy": own, **more})


def test_ntfy_publishes_json_with_the_token(receiver, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NTFY_TOKEN", "tk_example")
    channel = ntfy(receiver, ntfy={"token_env": "NTFY_TOKEN"}, link_base="https://a.example.com")
    channel.send({**NOTE, "title": "ålice wartet ✓"}, {})
    (seen,) = receiver.requests
    assert seen.path == "/" and seen.headers["authorization"] == "Bearer tk_example"
    assert seen.body == {
        "topic": "agents",
        "title": "ålice wartet ✓",
        "message": "web/api",
        "priority": 5,
        "tags": ["permission"],
        "click": "https://a.example.com/app/agents/box1/claude-0a1b2c3d4e5f",
    }


def test_ntfy_appends_the_pane_when_asked(receiver) -> None:
    channel = ntfy(receiver, include_screen=True)
    channel.screen = lambda ref: f"$ run\n{KEY}"
    channel.send(NOTE, {})
    message = receiver.requests[0].body["message"]
    assert message == "web/api\n\n$ run\n‹redacted:anthropic›"


@pytest.mark.parametrize(
    ("own", "why"), [({"server": ""}, "no server"), ({"topic": ""}, "no topic")]
)
def test_why_ntfy_is_not_ready(receiver, own: dict, why: str) -> None:
    assert ntfy(receiver, ntfy=own).ready() == why


def test_the_gate_applies(receiver) -> None:
    channel = webhook(receiver)
    channel.send(NOTE, {})
    channel.send(NOTE, {})
    channel.send({**NOTE, "kind": "handoff"}, {})
    assert len(receiver.requests) == 1


def test_a_burst_is_dropped_and_logged_once(receiver, warnings) -> None:
    channel = webhook(receiver, burst_max=1)
    for number in range(4):
        channel.send({**NOTE, "ref": f"box1/{number}"}, {})
    assert len(receiver.requests) == 1
    assert warnings() == ["notify-hooks: webhook: too many notes, dropping some"]


def test_a_failed_delivery_is_logged_once_a_minute(receiver, warnings) -> None:
    receiver.status = 500
    channel = webhook(receiver)
    channel.send(NOTE, {})
    channel.send({**NOTE, "kind": "done"}, {})
    assert len(receiver.requests) == 2
    assert warnings() == ["notify-hooks: webhook failed: the server answered 500"]
