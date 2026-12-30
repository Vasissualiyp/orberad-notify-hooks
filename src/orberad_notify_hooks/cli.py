"""`orberad notify-hooks`: what is configured, and a test note through the channels."""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from typing import Any, TextIO

from orberad.kernel import redact
from orberad.kernel.clock import iso
from orberad.kernel.text import one_line

from orberad_notify_hooks import contributor
from orberad_notify_hooks.channels import Channel
from orberad_notify_hooks.config import CHANNEL_IDS

EXIT_OK, EXIT_NONE_ENABLED, EXIT_FAILED = 0, 2, 3


class Command:
    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("action", nargs="?", choices=["test"], help="send a test note")
        parser.add_argument("--channel", choices=CHANNEL_IDS, help="with test: this one only")

    def run(self, args: argparse.Namespace, out: TextIO) -> int:
        if args.action == "test":
            return _test(args, out)
        if args.channel:
            print("orberad: --channel goes with test", file=sys.stderr)
            return EXIT_NONE_ENABLED
        return _status(args, out)


def _state() -> dict[str, Any]:
    settings = contributor.settings
    channels = []
    for channel in contributor.channels:
        why = channel.ready()
        channels.append(
            {
                "id": channel.id,
                "enabled": channel.conf.enabled,
                "ready": why is None,
                "why": why,
                "kinds": list(channel.conf.kinds),
            }
        )
    reminder = settings.reminder
    return {
        "channels": channels,
        "reminder": {
            "enabled": reminder.enabled,
            "after_min": reminder.after_min,
            "repeat_min": reminder.repeat_min,
            "max_count": reminder.max_count,
        },
        "errors": list(settings.errors),
    }


def _channel_line(found: dict[str, Any]) -> str:
    name = f"{found['id']:<8} "
    if not found["enabled"]:
        return name + "off"
    if found["ready"]:
        return name + f"on   {'ready':<10} {' '.join(found['kinds'])}"
    return name + f"on   {'not ready':<10} {found['why']}"


def _reminder_line(reminder: dict[str, Any]) -> str:
    if not reminder["enabled"]:
        return "reminder off"
    text = f"reminder on   after {reminder['after_min']:g} min"
    if not reminder["repeat_min"]:
        return text + ", once"
    return text + f", every {reminder['repeat_min']:g} min, at most {reminder['max_count']} times"


def _status(args: argparse.Namespace, out: TextIO) -> int:
    state = _state()
    if args.json:
        print(json.dumps(state), file=out)
        return EXIT_OK
    lines = [_channel_line(found) for found in state["channels"]]
    lines.append(_reminder_line(state["reminder"]))
    lines += [f"setting: {error}" for error in state["errors"]]
    for line in lines:
        print(line, file=out)
    return EXIT_OK


def _try(channel: Channel) -> str | None:
    """None when the test note went out, else why not."""
    note = {
        "id": "n-test" + secrets.token_hex(4),
        "kind": "test",
        "title": "orberad test notification",
        "text": "If you can read this, the channel works.",
        "ts": iso(),
    }
    why = channel.ready()
    if why is None:
        try:
            channel.deliver(note)
        except Exception as error:
            why = one_line(redact.text(str(error)), 200)
    return why


def _test(args: argparse.Namespace, out: TextIO) -> int:
    chosen = [c for c in contributor.channels if c.conf.enabled and args.channel in (None, c.id)]
    results = []
    for channel in chosen:
        error = _try(channel)
        results.append({"id": channel.id, "ok": error is None, "error": error})
    if args.json:
        print(json.dumps({"results": results}), file=out)
    else:
        for found in results:
            said = "sent" if found["ok"] else f"failed: {found['error']}"
            print(f"{found['id']:<8} {said}", file=out)
    if not results:
        print("no channel is enabled: see [plugins.notify-hooks] in the README", file=sys.stderr)
        return EXIT_NONE_ENABLED
    return EXIT_OK if all(found["ok"] for found in results) else EXIT_FAILED
