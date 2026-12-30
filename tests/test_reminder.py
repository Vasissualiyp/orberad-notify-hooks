from __future__ import annotations

import threading
from pathlib import Path

import pytest
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.fleet import Card, Fleet

from actl_notify_hooks import Contributor
from actl_notify_hooks.config import ReminderConf, parse
from actl_notify_hooks.reminder import Reminder, run_pass


def card(clock: FakeClock, **more) -> Card:
    fields = {
        "ref": "box1/claude-1",
        "host": "box1",
        "key": "claude-1",
        "sid": "c1",
        "kind": "claude",
        "state": "blocked",
        "word": "needs_permission",
        "state_since": iso(clock.now()),
        "name": "alice-api",
        "place": "web/api",
    }
    return Card(**{**fields, **more})


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def make(tmp_path: Path, clock: FakeClock, **conf) -> Reminder:
    store = JsonStore(tmp_path / "reminders.json", clock=clock)
    return Reminder(ReminderConf(enabled=True, **conf), store, now=clock.now)


def test_after_a_while_then_again_then_no_more(tmp_path: Path, clock: FakeClock) -> None:
    reminder = make(tmp_path, clock, max_count=2)
    waiting = card(clock)
    clock.advance(14 * 60)
    assert reminder.due([waiting]) == []
    clock.advance(60)
    (first,) = reminder.due([waiting])
    assert first == {
        "ref": "box1/claude-1",
        "title": "alice-api still waits: needs permission (15 min)",
        "text": "web/api",
        "since": waiting.state_since,
        "count": 1,
    }
    assert reminder.due([waiting]) == []
    clock.advance(59 * 60)
    assert reminder.due([waiting]) == []
    clock.advance(60)
    assert [r["count"] for r in reminder.due([waiting])] == [2]
    clock.advance(24 * 3600)
    assert reminder.due([waiting]) == []


def test_once_when_repeat_is_zero(tmp_path: Path, clock: FakeClock) -> None:
    reminder = make(tmp_path, clock, repeat_min=0)
    waiting = card(clock, word="waiting_input", name=None)
    clock.advance(3600)
    (only,) = reminder.due([waiting])
    assert only["title"] == "c1 still waits: asked a question (60 min)"
    clock.advance(24 * 3600)
    assert reminder.due([waiting]) == []


def test_a_new_state_is_a_new_wait(tmp_path: Path, clock: FakeClock) -> None:
    reminder = make(tmp_path, clock, repeat_min=0)
    first = card(clock)
    clock.advance(900)
    assert len(reminder.due([first])) == 1
    again = card(clock)
    assert reminder.due([again]) == []
    clock.advance(900)
    assert [r["count"] for r in reminder.due([again])] == [1]


@pytest.mark.parametrize(
    "more",
    [
        {"sub": True},
        {"parent": "box1/claude-0"},
        {"host_stale": True},
        {"mark": "done"},
        {"dismissed": True},
        {"word": "working"},
        {"state_since": ""},
    ],
)
def test_cards_that_never_remind(tmp_path: Path, clock: FakeClock, more: dict) -> None:
    waiting = card(clock, **more)
    clock.advance(3600)
    assert make(tmp_path, clock).due([waiting]) == []


def test_the_store_forgets_what_no_longer_waits(tmp_path: Path, clock: FakeClock) -> None:
    reminder = make(tmp_path, clock)
    waiting = card(clock)
    clock.advance(900)
    reminder.due([waiting])
    assert list(reminder.store.read()["waits"]) == ["box1/claude-1"]
    reminder.due([card(clock, host_stale=True, state_since=waiting.state_since)])
    assert list(reminder.store.read()["waits"]) == ["box1/claude-1"]  # out of reach: kept
    reminder.due([card(clock, word="working")])
    assert reminder.store.read()["waits"] == {}


@pytest.mark.parametrize(
    "entry", [{"count": "2", "at": 0}, {"count": 1, "at": None}, {"count": 1}, "x"]
)
def test_a_damaged_entry_starts_the_wait_again(
    tmp_path: Path, clock: FakeClock, entry: object
) -> None:
    reminder = make(tmp_path, clock)
    waiting = card(clock)
    if isinstance(entry, dict):
        entry = {**entry, "since": waiting.state_since}
    reminder.store.write({"waits": {waiting.ref: entry}})
    clock.advance(900)
    assert [r["count"] for r in reminder.due([waiting])] == [1]


class Backend:
    def __init__(self, clock: FakeClock, *cards: Card) -> None:
        self.clock, self.cards = clock, cards

    def fleet(self) -> Fleet:
        return Fleet(cards=self.cards, rev=1, epoch="e")

    def now(self) -> float:
        return self.clock.now()


class Notify:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def note(self, kind, title, text="", ref=None, url=None):
        self.calls.append((kind, title, text, ref))


class Channel:
    def __init__(self) -> None:
        self.notes: list[dict] = []

    def send(self, note, target) -> None:
        assert target == {"device": None}
        self.notes.append(note)


def test_through_core_when_it_has_notifications(tmp_path: Path, clock: FakeClock) -> None:
    backend = Backend(clock, card(clock))
    clock.advance(900)
    notify, channel = Notify(), Channel()
    run_pass(make(tmp_path, clock), backend, notify, [channel], log.get("t"))
    title = "alice-api still waits: needs permission (15 min)"
    assert notify.calls == [("notify-hooks.reminder", title, "web/api", "box1/claude-1")]
    assert channel.notes == []


def test_through_the_own_channels_without_it(tmp_path: Path, clock: FakeClock) -> None:
    waiting = card(clock, ref="box1/claude 1")
    clock.advance(900)
    channel = Channel()
    run_pass(make(tmp_path, clock), Backend(clock, waiting), None, [channel], log.get("t"))
    (note,) = channel.notes
    assert note["id"].startswith("n-") and len(note["id"]) == 14
    assert note["kind"] == "notify-hooks.reminder" and note["ref"] == "box1/claude 1"
    assert note["url"] == "/app/agents/box1/claude%201"
    assert note["since"] == waiting.state_since and note["ts"] == iso(clock.now())


def test_the_worker_does_nothing_unless_enabled_and_served(
    tmp_path: Path, clock: FakeClock, receiver
) -> None:
    plugin = Contributor()
    channel = Channel()
    plugin._log, plugin._notify, plugin.channels = log.get("t"), None, (channel,)
    plugin._reminder = make(tmp_path, clock)
    backend = Backend(clock, card(clock))
    clock.advance(900)
    for enabled, served in ((False, backend), (True, None)):
        plugin.settings = parse({"reminder": {"enabled": enabled}})
        plugin._backend = served
        plugin._remind(threading.Event())
    assert channel.notes == []
    plugin.settings, plugin._backend = parse({"reminder": {"enabled": True}}), backend
    plugin._remind(threading.Event())
    assert len(channel.notes) == 1
