from __future__ import annotations

from agentctl_core.kernel.clock import FakeClock

from actl_notify_hooks.gate import MEMORY, Gate

KINDS = ("done", "error")


def make(clock: FakeClock, burst: int = 30) -> Gate:
    return Gate(min_gap_s=10, burst_max=burst, now=clock.monotonic)


def note(kind: str = "done", ref: str | None = "box1/a") -> dict:
    return {"kind": kind, "ref": ref} if ref else {"kind": kind}


def test_only_the_listed_kinds() -> None:
    assert make(FakeClock()).allow("webhook", note("handoff"), KINDS) == "kind"


def test_one_note_per_agent_and_kind_every_ten_seconds() -> None:
    clock = FakeClock()
    gate = make(clock)
    assert gate.allow("webhook", note(), KINDS) is None
    assert gate.allow("webhook", note(), KINDS) == "gap"
    assert gate.allow("webhook", note("error"), KINDS) is None
    assert gate.allow("webhook", note(ref="box1/b"), KINDS) is None
    assert gate.allow("ntfy", note(), KINDS) is None
    clock.advance(9)
    assert gate.allow("webhook", note(), KINDS) == "gap"
    clock.advance(1)
    assert gate.allow("webhook", note(), KINDS) is None


def test_notes_without_an_agent_are_keyed_by_kind() -> None:
    gate = make(FakeClock())
    assert gate.allow("webhook", note(ref=None), KINDS) is None
    assert gate.allow("webhook", note(ref=None), KINDS) == "gap"
    assert gate.allow("webhook", note("error", None), KINDS) is None


def test_the_cap_on_bursts() -> None:
    clock = FakeClock()
    gate = make(clock, burst=2)
    for ref in ("a", "b"):
        assert gate.allow("webhook", note(ref=ref), KINDS) is None
    assert gate.allow("webhook", note(ref="c"), KINDS) == "burst"
    assert gate.allow("ntfy", note(ref="c"), KINDS) is None
    clock.advance(600)
    assert gate.allow("webhook", note(ref="c"), KINDS) is None


def test_the_memory_is_bounded() -> None:
    gate = make(FakeClock(), burst=10**6)
    for number in range(MEMORY + 1):
        assert gate.allow("webhook", note(ref=str(number)), KINDS) is None
    assert len(gate._last) == MEMORY
    assert gate.allow("webhook", note(ref="0"), KINDS) is None  # the oldest was dropped
    assert gate.allow("webhook", note(ref=str(MEMORY)), KINDS) == "gap"
