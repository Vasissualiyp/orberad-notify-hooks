"""The three channels: desktop, webhook and ntfy. A channel only tells; it changes no agent."""

from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from logging import Logger
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError
from agentctl_core.kernel.text import one_line, strip_ansi

from actl_notify_hooks.config import (
    DEFAULT_DESKTOP,
    NTFY_PRIORITY,
    URGENCY,
    ChannelConf,
    SecretError,
    Settings,
    secret,
)
from actl_notify_hooks.gate import Gate
from actl_notify_hooks.http import check_url, post_json

LOG_EVERY_S = 60.0
_PLACEHOLDER = re.compile(r"\{(title|text|urgency|kind|link)\}")

Note = dict[str, Any]


class ChannelFailed(ActlError):
    code = "channel"


def screen_text(raw: str, *, lines: int, chars: int) -> str:
    """The end of a pane, without escape sequences, redacted and cut: the last `lines` lines, and
    of those the last `chars` characters (the newest output is what matters)."""
    # Redact before cutting: a secret that spans lines must not lose the line that marks it.
    clean = redact.text(strip_ansi(raw).rstrip())
    return "\n".join(clean.split("\n")[-lines:])[-chars:]


def link(settings: Settings, note: Mapping[str, Any]) -> str | None:
    url = note.get("url")
    if settings.link_base and isinstance(url, str) and url.startswith("/app/"):
        return settings.link_base + url
    return None


def _header_value(value: str, setting: str) -> str:
    # http.client would quote a bad value in its error, so check it here without quoting it.
    if not (value.isascii() and value.isprintable()):
        raise SecretError(f"{setting}: the value has characters a header cannot carry")
    return value


class Channel:
    id = ""

    def __init__(
        self,
        conf: ChannelConf,
        settings: Settings,
        gate: Gate,
        *,
        log: Logger,
        screen: Callable[[str], str | None] | None = None,
    ) -> None:
        self.conf, self.settings, self.gate = conf, settings, gate
        self.log, self.screen = log, screen
        self._logged = float("-inf")
        self._bursting = False

    def ready(self) -> str | None:
        """None when it can send; else why not."""
        if not self.conf.enabled:
            return "off"
        try:
            return self._missing()
        except SecretError as error:
            return f"secret: {error}"

    def _missing(self) -> str | None:
        raise NotImplementedError

    def send(self, note: Note, target: dict[str, Any]) -> None:
        """The `core.notify_channels` callable. Never raises."""
        try:
            why = self.ready()
            if why is not None:
                if why != "off":
                    self._warn(self._explain(why))
                return
            refused = self.gate.allow(self.id, note, self.conf.kinds)
            if refused == "burst" and not self._bursting:
                self._bursting = True
                self.log.warning("notify-hooks: %s: too many notes, dropping some", self.id)
            if refused is None:
                self._bursting = False
                self.deliver(note)
        except Exception as error:
            self._warn(one_line(str(error), 200))

    def _explain(self, why: str) -> str:
        return why

    def _warn(self, reason: str) -> None:
        now = time.monotonic()
        if now - self._logged >= LOG_EVERY_S:
            self._logged = now
            self.log.warning("notify-hooks: %s failed: %s", self.id, reason)

    def deliver(self, note: Note) -> None:
        """Send one note now; raises when it cannot."""
        raise NotImplementedError

    def _screen(self, note: Note) -> tuple[str | None, str | None]:
        """(the pane text, the error code): both None unless include_screen applies."""
        ref = note.get("ref")
        if not (self.settings.include_screen and self.screen and ref):
            return None, None
        try:
            raw = self.screen(ref)
        except Exception as error:
            return None, str(getattr(error, "code", "error"))
        if raw is None:
            return None, None
        lines, chars = self.settings.screen_lines, self.settings.screen_chars
        return screen_text(raw, lines=lines, chars=chars), None


class Desktop(Channel):
    id = "desktop"

    def command(self) -> list[str]:
        return list(self.conf.values.get("command") or DEFAULT_DESKTOP.get(sys.platform, []))

    def _missing(self) -> str | None:
        argv = self.command()
        if not argv:
            return "set desktop.command"
        if shutil.which(argv[0]) is None:
            return f"missing program {argv[0]}"
        return None

    def _explain(self, why: str) -> str:
        if why.startswith("missing program"):
            return "desktop notifications need notify-send (libnotify) or a desktop.command"
        return why

    def deliver(self, note: Note) -> None:
        kind = str(note.get("kind", ""))
        words = {
            "title": one_line(note.get("title"), 200),
            "text": one_line(note.get("text"), 200),
            "urgency": URGENCY.get(kind, "low"),
            "kind": kind,
            "link": link(self.settings, note) or "",
        }
        # One pass, so a title that says "{text}" stays as it is. Never a shell.
        argv = [
            _PLACEHOLDER.sub(lambda m: words[m[1]], word).replace("\0", "")
            for word in self.command()
        ]
        try:
            done = subprocess.run(  # noqa: S603 - the owner's command; agent text is one argument
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=self.conf.timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            # its own message would quote the whole command, agent text included
            raise ChannelFailed(f"{argv[0]} took more than {self.conf.timeout_s:g} s") from None
        except OSError as error:
            raise ChannelFailed(f"cannot run {argv[0]}: {error.strerror}") from None
        if done.returncode != 0:
            first = done.stderr.decode(errors="replace").strip().partition("\n")[0]
            raise ChannelFailed(f"{argv[0]} exited {done.returncode}: {one_line(first, 150)}")


class _Http(Channel):
    def _post(self, url: str, body: Mapping[str, Any], headers: Mapping[str, str]) -> None:
        from actl_notify_hooks import __version__

        sent = {
            "Content-Type": "application/json",
            "User-Agent": f"actl-notify-hooks/{__version__}",
            **headers,
        }
        allow = self.conf.values["allow_http"]
        post_json(url, body, sent, timeout=self.conf.timeout_s, allow_http=allow)

    def _check(self, url: str) -> str | None:
        try:
            check_url(url, allow_http=self.conf.values["allow_http"])
        except ValueError as error:
            return str(error)
        return None


class Webhook(_Http):
    id = "webhook"

    def _headers(self) -> dict[str, str]:
        name = self.conf.values.get("header")
        value = secret(self.conf.values, "header")
        if not name:
            if value is not None:
                raise SecretError("header: a value is set but no header name")
            return {}
        if value is None:
            raise SecretError("header: set header_file or header_env")
        return {name: _header_value(value, "header")}

    def _missing(self) -> str | None:
        url = secret(self.conf.values, "url")
        if url is None:
            return "no url"
        self._headers()
        return self._check(url)

    def body(self, note: Note) -> dict[str, Any]:
        ref = note.get("ref")
        body = {
            "v": 1,
            "id": note.get("id") or "n-" + secrets.token_hex(6),
            "kind": note.get("kind"),
            "title": note.get("title"),
            "text": note.get("text", ""),
        }
        if ref:
            body["ref"] = ref
            if "/" in ref:
                body["host"] = ref.partition("/")[0]
        if found := link(self.settings, note):
            body["link"] = found
        if note.get("since"):
            body["since"] = note["since"]
        body["ts"] = note.get("ts") or iso()
        screen, error = self._screen(note)
        if screen is not None:
            body["screen"] = screen
        if error is not None:
            body["screen_error"] = error
        return body

    def deliver(self, note: Note) -> None:
        url = secret(self.conf.values, "url")
        if url is None:
            raise ChannelFailed("no url")
        self._post(url, self.body(note), self._headers())


class Ntfy(_Http):
    id = "ntfy"

    def _headers(self) -> dict[str, str]:
        token = secret(self.conf.values, "token")
        if token is None:
            return {}
        return {"Authorization": "Bearer " + _header_value(token, "token")}

    def _missing(self) -> str | None:
        server = self.conf.values.get("server")
        if not server:
            return "no server"
        if secret(self.conf.values, "topic") is None:
            return "no topic"
        self._headers()
        return self._check(server)

    def deliver(self, note: Note) -> None:
        topic = secret(self.conf.values, "topic")
        if topic is None:
            raise ChannelFailed("no topic")
        kind = str(note.get("kind", ""))
        message = note.get("text", "")
        screen, _error = self._screen(note)
        if screen:
            message = f"{message}\n\n{screen}"
        body = {
            "topic": topic,
            "title": note.get("title"),
            "message": message,
            "priority": NTFY_PRIORITY.get(kind, 2),
            "tags": [kind],
        }
        if found := link(self.settings, note):
            body["click"] = found
        self._post(self.conf.values["server"], body, self._headers())
