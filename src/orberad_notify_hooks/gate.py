"""Which notes a channel carries: its kinds, a gap per agent and kind, and a cap on bursts."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Collection, Mapping
from typing import Any

BURST_WINDOW_S = 600.0
MEMORY = 5000  # gap keys kept; the oldest are dropped


class Gate:
    def __init__(self, *, min_gap_s: float, burst_max: int, now: Callable[[], float]) -> None:
        self._min_gap, self._burst_max, self._now = min_gap_s, burst_max, now
        self._lock = threading.Lock()
        self._last: dict[tuple[str, str, str], float] = {}  # (channel, ref, kind) -> time
        self._sent: dict[str, deque[float]] = {}  # channel -> times in the burst window

    def allow(self, channel: str, note: Mapping[str, Any], kinds: Collection[str]) -> str | None:
        """None: send it (and it is counted). Else "kind", "gap" or "burst"."""
        kind = str(note.get("kind", ""))
        if kind not in kinds:
            return "kind"
        key = (channel, str(note.get("ref") or ""), kind)
        with self._lock:
            now = self._now()
            last = self._last.get(key)
            if last is not None and now - last < self._min_gap:
                return "gap"
            sent = self._sent.setdefault(channel, deque())
            while sent and now - sent[0] >= BURST_WINDOW_S:
                sent.popleft()
            if len(sent) >= self._burst_max:
                return "burst"
            sent.append(now)
            self._last.pop(key, None)
            self._last[key] = now
            while len(self._last) > MEMORY:
                del self._last[next(iter(self._last))]
        return None
