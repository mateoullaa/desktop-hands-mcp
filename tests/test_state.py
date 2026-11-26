import os

import pytest

from desktop_hands.state import REFUSE_LIMIT, RunState, StopFlag


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture
def clock():
    return FakeClock()


# --- run window ---------------------------------------------------------------------------

def test_no_run_before_first_action(clock):
    assert not RunState(clock).run_active()


def test_run_ends_after_two_minutes_idle(clock):
    run = RunState(clock)
    run.count_step()
    clock.advance(119.9)
    assert run.run_active()
    clock.advance(0.1)
    assert not run.run_active()


def test_each_action_extends_the_run(clock):
    run = RunState(clock)
    for _ in range(5):
        run.count_step()
        clock.advance(100)  # each gap < 120 s, total 500 s
    assert run.run_active()
    assert run.steps == 5


def test_normal_end_resets_the_counter(clock):
    run = RunState(clock)
    for _ in range(39):
        run.count_step()
    clock.advance(120)
    assert run.steps == 0
    assert run.count_step() == (1, 39)


# --- step limit + latch -------------------------------------------------------------------

def test_limit_latches_at_40(clock):
    run = RunState(clock)
    results = [run.count_step() for _ in range(40)]
    assert results[0] == (1, 39)
    assert results[-1] == (40, 0)
    assert run.latched
    assert run.count_step() == REFUSE_LIMIT
    assert REFUSE_LIMIT == "step limit reached (40), reconnect via /mcp"


def test_wait_does_not_clear_the_latch(clock):
    run = RunState(clock)
    for _ in range(40):
        run.count_step()
    clock.advance(10 * 60)  # far past the 2-minute run window
    assert not run.run_active()
    assert run.count_step() == REFUSE_LIMIT
    assert run.latched


def test_refused_calls_do_not_extend_the_run(clock):
    run = RunState(clock)
    for _ in range(40):
        run.count_step()
    clock.advance(60)
    run.count_step()  # refused
    clock.advance(60)
    assert not run.run_active()


def test_latch_is_in_memory_only(clock):
    run = RunState(clock)
    for _ in range(40):
        run.count_step()
    assert RunState(clock).count_step() == (1, 39)  # restart = new instance


# --- STOPPED ------------------------------------------------------------------------------

def test_stopped_absent_by_default(tmp_path):
    assert not StopFlag(tmp_path / ".desktop-hands" / "STOPPED").is_set()


def test_stopped_survives_a_restart(tmp_path):
    path = tmp_path / ".desktop-hands" / "STOPPED"
    StopFlag(path).set("hotkey")
    assert path.is_file()
    assert StopFlag(path).is_set()  # a fresh instance = a restarted server


def test_stopped_only_cleared_by_deleting_the_file(tmp_path):
    path = tmp_path / "STOPPED"
    assert not hasattr(StopFlag, "clear") and not hasattr(StopFlag, "reset")
    StopFlag(path).set("takeover")
    os.remove(path)  # what Mateo does
    assert not StopFlag(path).is_set()


def test_stopped_holds_in_memory_if_the_write_fails(tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    flag = StopFlag(blocker / "STOPPED")
    with pytest.raises(OSError):
        flag.set("hotkey")
    assert flag.is_set()


def test_stopped_fails_closed_when_unreadable(tmp_path, monkeypatch):
    def broken_stat(_):
        raise PermissionError("denied")

    monkeypatch.setattr("desktop_hands.state.os.stat", broken_stat)
    assert StopFlag(tmp_path / "STOPPED").is_set()


def test_stopped_file_has_no_screen_content(tmp_path):
    path = tmp_path / "STOPPED"
    StopFlag(path).set("hotkey")
    assert path.read_text(encoding="utf-8").strip().endswith(" hotkey")


# --- the file is the source of truth (Mateo, 2026-11-26) -------------------------------------

def test_deleting_the_file_unlocks_the_same_process(tmp_path):
    """No reconnect: the running server's own flag clears when Mateo deletes the file."""
    flag = StopFlag(tmp_path / "STOPPED")
    flag.set("hotkey")
    assert flag.is_set()
    os.remove(flag.path)
    assert not flag.is_set()


def test_a_failed_write_still_holds_after_the_file_is_gone(tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    flag = StopFlag(blocker / "STOPPED")
    with pytest.raises(OSError):
        flag.set("takeover")
    blocker.unlink()  # no file anywhere: memory is the only record, and it holds
    assert flag.is_set()
