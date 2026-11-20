import ctypes

import pytest

from desktop_hands.winapi import (
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 as PMV2,
    DpiAwarenessError,
    set_dpi_awareness,
)
from tests.fakes import FakeUser32

HANDLE = ctypes.c_void_p(PMV2).value  # (DPI_AWARENESS_CONTEXT)-4 as an unsigned handle


def test_sets_per_monitor_v2():
    u = FakeUser32(set_ok=True)
    set_dpi_awareness(u)
    assert u.calls == [f"set:{HANDLE}"]


def test_accepts_already_per_monitor_v2():
    u = FakeUser32(set_ok=False, already=True)
    set_dpi_awareness(u)
    assert u.calls == [f"set:{HANDLE}", "get", "equal"]


def test_fails_closed_on_any_other_mode():
    with pytest.raises(DpiAwarenessError):
        set_dpi_awareness(FakeUser32(set_ok=False, already=False))
