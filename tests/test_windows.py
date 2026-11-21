from desktop_hands.denylist import Config, Denylist
from desktop_hands.windows import list_windows
from desktop_hands.winapi import Rect
from tests.fakes import FakeWin32, FakeWindow


def _list(api):
    return list_windows(api, Denylist(api, Config()))


def test_filters_hidden_cloaked_tool_and_untitled():
    api = FakeWin32([
        FakeWindow(1, title="kept"),
        FakeWindow(2, visible=False),
        FakeWindow(3, cloaked=True),
        FakeWindow(4, tool=True),
        FakeWindow(5, title=""),
        FakeWindow(6, title="also kept", minimized=True),
    ])
    assert [w["id"] for w in _list(api)] == [1, 6]


def test_fields_and_foreground():
    api = FakeWin32([
        FakeWindow(10, title="a", pid=7, process="msedge.exe", class_name="Chrome_WidgetWin_1",
                   rect=Rect(-8, -8, 1928, 1048)),
        FakeWindow(11, title="b", pid=8, process=None, minimized=True),
    ], foreground=10)
    a, b = _list(api)
    assert a == {
        "id": 10, "title": "a", "no_capture": False, "process": "msedge.exe", "pid": 7,
        "class_name": "Chrome_WidgetWin_1",
        "rect": {"left": -8, "top": -8, "right": 1928, "bottom": 1048},
        "minimized": False, "foreground": True,
    }
    assert b["foreground"] is False and b["minimized"] is True
    assert b["process"] is None  # unreadable process name is reported, not guessed


def test_empty_desktop():
    assert _list(FakeWin32([])) == []
