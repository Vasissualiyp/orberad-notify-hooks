"""The fakes, on top of core's test isolation.

core's `orberad.testing.isolation` (loaded with `-p` in pyproject.toml) gives each test its
own ORBERAD_HOME, HOME and XDG roots, ORBERAD_HOST_NAME=box1, stubs of real tools and no network
beyond this machine. Here a fake notify-send comes first on PATH and no proxy is set.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from fakes.receiver import Receiver

FAKES = Path(__file__).resolve().parent / "fakes" / "bin"


@pytest.fixture(autouse=True)
def fakes(isolated: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PATH", f"{FAKES}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_NOTIFY_LOG", str(tmp_path / "notify.log"))
    return tmp_path


@pytest.fixture
def desktop_calls(tmp_path: Path):
    """The argument lists the fake notify-send got."""

    def read() -> list[list[str]]:
        log = tmp_path / "notify.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return read


@pytest.fixture
def receiver():
    with Receiver() as found:
        yield found


@pytest.fixture
def warnings(caplog: pytest.LogCaptureFixture):
    """What the program's loggers warned."""
    caplog.set_level(logging.WARNING)
    return lambda: [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
