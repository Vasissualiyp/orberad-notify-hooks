"""Notification hooks: desktop, webhook and ntfy notifications, and a reminder when an agent
waits too long."""

from __future__ import annotations

import threading
from typing import Any

from orberad.kernel.contrib import (
    CliCommand,
    NotifyChannel,
    NotifyKind,
    SettingsSchema,
    Worker,
)

from orberad_notify_hooks.channels import Channel, Desktop, Ntfy, Webhook
from orberad_notify_hooks.config import REMINDER_KIND, SCHEMA, Settings, parse
from orberad_notify_hooks.gate import Gate
from orberad_notify_hooks.reminder import Reminder, run_pass

__version__ = "0.1.0"


class Contributor:
    id = "notify-hooks"
    owner = "notify-hooks"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    settings: Settings
    channels: tuple[Channel, ...]

    def register(self, api: Any) -> None:
        self.settings = parse(dict(api.settings))
        self._log = api.log
        self._backend: Any = None
        self._notify: Any = None
        gate = Gate(
            min_gap_s=self.settings.min_gap_s,
            burst_max=self.settings.burst_max,
            now=api.clock.monotonic,
        )
        self.channels = tuple(
            kind(conf, self.settings, gate, log=api.log)
            for kind, conf in zip((Desktop, Webhook, Ntfy), self.settings.channels, strict=True)
        )
        clock = api.clock
        self._reminder = Reminder(
            self.settings.reminder,
            api.store("reminders"),
            now=lambda: self._backend.now() if self._backend else clock.now(),
        )
        for channel in self.channels:
            api.points.contribute("core.notify_channels", NotifyChannel(channel.id, channel.send))
        api.points.contribute("core.notify_kinds", NotifyKind(REMINDER_KIND, "Still waiting"))
        api.points.contribute(
            "core.workers", Worker("notify-hooks-reminder", self._remind, every=60)
        )
        command = CliCommand(
            "notify-hooks",
            "desktop, webhook and ntfy notifications",
            "orberad_notify_hooks.cli:Command",
            inside_agent="refuse",
        )
        api.points.contribute("core.cli", command)
        api.points.contribute("core.settings", SettingsSchema("notify-hooks", "server", SCHEMA))
        api.on_ready(self._ready)

    def _ready(self, booted: Any) -> None:
        self._backend = booted.services.get("core.backend")
        self._notify = booted.services.get("core.notify", ">=1,<2")
        if self._backend is not None:
            for channel in self.channels:
                channel.screen = self._screen

    def _screen(self, ref: str) -> str:
        return self._backend.screen(ref, lines=self.settings.screen_lines, ansi=False).text

    def _remind(self, stop: threading.Event) -> None:
        if self.settings.reminder.enabled and self._backend is not None:
            run_pass(self._reminder, self._backend, self._notify, self.channels, self._log)


contributor = Contributor()
