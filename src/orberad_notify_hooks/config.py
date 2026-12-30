"""The settings of `[plugins.notify-hooks]`, and reading secrets from files and the environment."""

from __future__ import annotations

import math
import os
import re
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from orberad.kernel.errors import OrberadError

from orberad_notify_hooks.http import check_url

CHANNEL_IDS = ("desktop", "webhook", "ntfy")
REMINDER_KIND = "notify-hooks.reminder"
DEFAULT_KINDS = ("permission", "question", "error", "done", REMINDER_KIND)
DEFAULT_WORDS = ("needs_permission", "waiting_input")
SECRET_MAX = 4096

# "--" ends the options: a title that begins with "-" is still a title.
DEFAULT_DESKTOP = {
    "linux": ["notify-send", "-a", "orberad", "-u", "{urgency}", "--", "{title}", "{text}"],
    "darwin": [
        "osascript",
        "-e",
        "on run argv",
        "-e",
        "display notification (item 2 of argv) with title (item 1 of argv)",
        "-e",
        "end run",
        "--",
        "{title}",
        "{text}",
    ],
}
URGENCY = {
    "permission": "critical",
    "question": "critical",
    "error": "critical",
    REMINDER_KIND: "critical",
    "done": "normal",
}  # any other kind: "low"
NTFY_PRIORITY = {"permission": 5, "question": 4, "error": 4, REMINDER_KIND: 4, "done": 3}  # else 2

_HEADER_NAME = re.compile(r"[A-Za-z0-9-]{1,64}\Z")


class SecretError(OrberadError):
    code = "secret"


@dataclass(frozen=True)
class ChannelConf:
    id: str  # "desktop" | "webhook" | "ntfy"
    enabled: bool
    kinds: tuple[str, ...]  # the channel's own list, else the global one
    timeout_s: float
    values: Mapping[str, Any]  # the rest of the table, checked


@dataclass(frozen=True)
class ReminderConf:
    enabled: bool = False
    after_min: float = 15
    repeat_min: float = 60
    max_count: int = 3
    words: tuple[str, ...] = DEFAULT_WORDS


@dataclass(frozen=True)
class Settings:
    kinds: tuple[str, ...] = DEFAULT_KINDS
    min_gap_s: float = 10
    burst_max: int = 30
    include_screen: bool = False
    screen_lines: int = 20
    screen_chars: int = 1500
    link_base: str = ""
    channels: tuple[ChannelConf, ...] = field(default_factory=tuple)  # desktop, webhook, ntfy
    reminder: ReminderConf = field(default_factory=ReminderConf)
    errors: tuple[str, ...] = ()  # wrong values that were replaced by defaults


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _link_base_ok(value: Any) -> bool:
    if value == "":
        return True
    if not isinstance(value, str) or value.endswith("/") or "?" in value or "#" in value:
        return False
    try:
        check_url(value, allow_http=False)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class _Field:
    """One setting, said once: the parser and the JSON schema both come from it."""

    default: Any
    good: Callable[[Any], bool]
    wants: str
    schema: dict[str, Any]


def _flag() -> _Field:
    return _Field(False, lambda v: isinstance(v, bool), "true or false", {"type": "boolean"})


def _text(good: Callable[[Any], bool] | None = None, wants: str = "a text") -> _Field:
    return _Field("", good or (lambda v: isinstance(v, str)), wants, {"type": "string"})


def _words(default: tuple[str, ...]) -> _Field:
    def good(v: Any) -> bool:
        return isinstance(v, (list, tuple)) and all(isinstance(x, str) and x for x in v)

    schema = {"type": "array", "items": {"type": "string"}}
    return _Field(default, good, "a list of texts", schema)


def _number(default: float, low: float, high: float) -> _Field:
    def good(v: Any) -> bool:
        return _is_number(v) and low <= v <= high

    schema = {"type": "number", "minimum": low, "maximum": high}
    return _Field(default, good, f"a number from {low:g} to {high:g}", schema)


def _whole(default: int, low: int, high: int) -> _Field:
    def good(v: Any) -> bool:
        return type(v) is int and low <= v <= high

    schema = {"type": "integer", "minimum": low, "maximum": high}
    return _Field(default, good, f"a whole number from {low} to {high}", schema)


def _texts(*names: str) -> dict[str, _Field]:
    return {name: _text() for name in names}


_TOP = {
    "kinds": _words(DEFAULT_KINDS),
    "min_gap_s": _number(10, 0, 3600),
    "burst_max": _whole(30, 1, 1000),
    "include_screen": _flag(),
    "screen_lines": _whole(20, 1, 100),
    "screen_chars": _whole(1500, 100, 4000),
    "link_base": _text(_link_base_ok, "https://host with no / at the end"),
}
_COMMON = {"enabled": _flag(), "kinds": _words(()), "timeout_s": _number(5, 0.1, 60)}
_HEADER = _text(
    lambda v: isinstance(v, str) and (v == "" or bool(_HEADER_NAME.match(v))), "a header name"
)
_CHANNELS = {
    "desktop": {"command": _words(())},
    "webhook": {
        **_texts("url", "url_file", "url_env", "header_file", "header_env"),
        "header": _HEADER,
        "allow_http": _flag(),
    },
    "ntfy": {
        **_texts("server", "topic", "topic_file", "topic_env", "token_file", "token_env"),
        "allow_http": _flag(),
    },
}
_REMINDER = {
    "enabled": _flag(),
    "after_min": _number(15, 1, 1440),
    "repeat_min": _Field(
        60,
        lambda v: _is_number(v) and (v == 0 or 5 <= v <= 1440),
        "0 or a number from 5 to 1440",
        {"type": "number", "minimum": 0, "maximum": 1440},
    ),
    "max_count": _whole(3, 1, 20),
    "words": _words(DEFAULT_WORDS),
}


def _read(
    data: Any,
    fields: Mapping[str, _Field],
    prefix: str,
    errors: list[str],
    tables: tuple[str, ...] = (),
) -> dict[str, Any]:
    """One table: wrong values are noted by name and replaced by the default."""
    if data is not None and not isinstance(data, Mapping):
        errors.append(f"{prefix.rstrip('.')} must be a table")
    data = data if isinstance(data, Mapping) else {}
    found = {}
    for name, how in fields.items():
        value = data.get(name, how.default)
        if name in data and not how.good(value):
            errors.append(f"{prefix}{name} must be {how.wants}; using the default")
            value = how.default
        found[name] = tuple(value) if isinstance(value, list) else value
    for name in sorted(set(data) - set(fields) - set(tables), key=str):
        errors.append(f"unknown setting {prefix}{str(name)[:40]}")
    return found


def parse(section: Mapping[str, Any]) -> Settings:
    """Never raises: what is wrong is replaced by the default and listed in `errors`."""
    errors: list[str] = []
    top = _read(section, _TOP, "", errors, tables=(*CHANNEL_IDS, "reminder"))
    channels = []
    for ident, own in _CHANNELS.items():
        values = _read(section.get(ident), {**_COMMON, **own}, f"{ident}.", errors)
        enabled, kinds, timeout = (values.pop(name) for name in _COMMON)
        channels.append(ChannelConf(ident, enabled, kinds or top["kinds"], timeout, values))
    reminder = ReminderConf(**_read(section.get("reminder"), _REMINDER, "reminder.", errors))
    return Settings(**top, channels=tuple(channels), reminder=reminder, errors=tuple(errors))


def secret(
    values: Mapping[str, Any], name: str, env: Mapping[str, str] | None = None
) -> str | None:
    """The value of `url`, `topic`, `header` or `token`; None when nothing is set.

    Only `url` and `topic` may be written in the settings themselves. Errors name the setting,
    never its value or what was read.
    """
    if name in ("url", "topic") and values.get(name):
        return str(values[name])
    path = values.get(f"{name}_file")
    if path:
        return _from_file(str(path), f"{name}_file")
    variable = values.get(f"{name}_env")
    if not variable:
        return None
    found = (os.environ if env is None else env).get(str(variable), "").strip()
    if not found:
        raise SecretError(f"{name}_env: the environment variable is unset or empty")
    return found


def _from_file(path: str, setting: str) -> str:
    try:
        # O_NONBLOCK: opening a named pipe must not wait for a writer.
        fd = os.open(os.path.expanduser(path), os.O_RDONLY | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise SecretError(f"{setting}: not a regular file")
            if info.st_mode & 0o077:
                raise SecretError(f"{setting}: others can read the file (chmod 600)")
            raw = os.read(fd, SECRET_MAX + 1)
        finally:
            os.close(fd)
    except (OSError, ValueError) as error:
        reason = getattr(error, "strerror", None) or "bad path"
        raise SecretError(f"{setting}: cannot read the file ({reason})") from None
    if len(raw) > SECRET_MAX:
        raise SecretError(f"{setting}: the file is larger than {SECRET_MAX} bytes")
    try:
        value = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise SecretError(f"{setting}: the file is not text") from None
    if not value:
        raise SecretError(f"{setting}: the file is empty")
    return value


# The Settings page: (title, description) of each setting it may change. Left out on purpose is all
# that says what runs, what is read or where notes go (desktop.command, *_file, *_env, addresses,
# topic, header, allow_http, link_base): only config.toml sets it, never a signed-in page.
_PAGE = {
    "kinds": ("Kinds of notes", "The note kinds the channels carry, one per line."),
    "min_gap_s": ("Gap per agent and kind (s)", "One note per agent and kind per channel."),
    "burst_max": ("Most notes per 10 minutes", "Per channel; further notes are dropped."),
    "include_screen": ("Add the agent's screen", "Webhook and ntfy only; redacted and cut."),
    "screen_lines": ("Screen lines", "How many of the last lines of the screen are sent."),
    "screen_chars": ("Screen characters", "The last this many characters of those lines."),
    "desktop.enabled": ("Desktop notifications", "On the machine that runs the server."),
    "desktop.kinds": ("Desktop: kinds", "Empty: the kinds of notes above."),
    "desktop.timeout_s": ("Desktop: time limit (s)", "For the notification command."),
    "webhook.enabled": ("Webhook", "Post each note as JSON to webhook.url of config.toml."),
    "webhook.kinds": ("Webhook: kinds", "Empty: the kinds of notes above."),
    "webhook.timeout_s": ("Webhook: time limit (s)", "For the whole request."),
    "ntfy.enabled": ("ntfy", "Publish each note to ntfy.server of config.toml."),
    "ntfy.kinds": ("ntfy: kinds", "Empty: the kinds of notes above."),
    "ntfy.timeout_s": ("ntfy: time limit (s)", "For the whole request."),
    "reminder.enabled": ("Reminder", "When an agent has waited for a person too long."),
    "reminder.after_min": ("Reminder: after (min)", "How long an agent waits before the first."),
    "reminder.repeat_min": ("Reminder: repeat (min)", "0 for once; else 5 to 1440."),
    "reminder.max_count": ("Reminder: at most", "Reminders per wait."),
    "reminder.words": ("Reminder: states", "Card states that count as waiting, one per line."),
}


def _all_fields() -> dict[str, _Field]:
    found = dict(_TOP)
    for ident, own in _CHANNELS.items():
        found |= {f"{ident}.{name}": how for name, how in {**_COMMON, **own}.items()}
    return found | {f"reminder.{name}": how for name, how in _REMINDER.items()}


def _schema() -> dict[str, Any]:
    fields = _all_fields()
    properties = {}
    for name, (title, description) in _PAGE.items():
        how = fields[name]
        default = list(how.default) if isinstance(how.default, tuple) else how.default
        rule = {**how.schema, "title": title, "description": description}
        rule |= {"default": default, "x-restart": True}
        properties[name] = rule
    return {"type": "object", "title": "Notification hooks", "properties": properties}


SCHEMA: dict[str, Any] = _schema()
