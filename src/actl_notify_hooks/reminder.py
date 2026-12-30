"""The reminder: an agent that has waited for a person too long is mentioned again."""

from __future__ import annotations

import math
import secrets
from collections.abc import Callable, Sequence
from logging import Logger
from typing import Any
from urllib.parse import quote

from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.text import one_line
from agentctl_core.model.types import Card

from actl_notify_hooks.channels import Channel
from actl_notify_hooks.config import REMINDER_KIND, ReminderConf

PHRASE = {"needs_permission": "needs permission", "waiting_input": "asked a question"}


def _entry_of(entry: Any, since: str) -> bool:
    """Whether a stored entry belongs to this wait and is whole (a file edited by hand is not)."""
    if not isinstance(entry, dict) or entry.get("since") != since:
        return False
    count, at = entry.get("count"), entry.get("at")
    numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (count, at))
    return numbers and math.isfinite(at)


class Reminder:
    def __init__(self, conf: ReminderConf, store: JsonStore, *, now: Callable[[], float]) -> None:
        self.conf, self.store, self.now = conf, store, now

    def _waits(self, card: Card) -> bool:
        return card.word in self.conf.words and not (
            card.sub or card.parent or card.mark or card.dismissed
        )

    def due(self, cards: Sequence[Card]) -> list[dict[str, Any]]:
        """The reminders to send now; they are booked in the store."""
        now = self.now()
        found: list[dict[str, Any]] = []

        def book(data: dict) -> dict | None:
            old = data.get("waits")
            old = old if isinstance(old, dict) else {}
            waits = {}
            for card in filter(self._waits, cards):
                entry = old.get(card.ref)
                if not _entry_of(entry, card.state_since):
                    entry = None
                if not card.host_stale and self._due(card, entry, now):
                    count = entry["count"] + 1 if entry else 1
                    entry = {"since": card.state_since, "at": now, "count": count}
                    found.append(self._reminder(card, count, now))
                if entry:  # a machine out of reach keeps what was counted
                    waits[card.ref] = entry
            return None if waits == old else {**data, "waits": waits}

        self.store.update(book)
        return found

    def _due(self, card: Card, entry: dict | None, now: float) -> bool:
        start = parse(card.state_since)
        if not start or now - start < self.conf.after_min * 60:
            return False
        if entry is None:
            return True
        repeat = self.conf.repeat_min * 60
        return repeat > 0 and now - entry["at"] >= repeat and entry["count"] < self.conf.max_count

    def _reminder(self, card: Card, count: int, now: float) -> dict[str, Any]:
        minutes = int((now - parse(card.state_since)) // 60)
        phrase = PHRASE.get(card.word, "is waiting")
        return {
            "ref": card.ref,
            "title": one_line(
                f"{card.name or card.sid} still waits: {phrase} ({minutes} min)", 120
            ),
            "text": card.place,
            "since": card.state_since,
            "count": count,
        }


def as_note(reminder: dict[str, Any], now: float) -> dict[str, Any]:
    """A note shaped like the ones core hands to channels."""
    url = "/app/agents/" + "/".join(quote(p, safe="") for p in reminder["ref"].split("/"))
    return {
        "id": "n-" + secrets.token_hex(6),
        "kind": REMINDER_KIND,
        "title": reminder["title"],
        "text": reminder["text"],
        "ref": reminder["ref"],
        "url": url,
        "since": reminder["since"],
        "ts": iso(now),
    }


def run_pass(
    reminder: Reminder, backend: Any, notify: Any, channels: Sequence[Channel], log: Logger
) -> None:
    """One pass of the worker: through core's notifications, else through our own channels."""
    for found in reminder.due(backend.fleet().cards):
        try:
            if notify is not None:
                notify.note(REMINDER_KIND, found["title"], found["text"], ref=found["ref"])
                continue
            note = as_note(found, reminder.now())
            for channel in channels:
                channel.send(note, {"device": None})
        except Exception as error:
            log.warning("notify-hooks: reminder failed: %s", one_line(str(error), 200))
