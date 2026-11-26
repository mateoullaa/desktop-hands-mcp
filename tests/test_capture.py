import io
import math

import pytest
from PIL import Image as PILImage

from desktop_hands import capture
from desktop_hands.capture import REFUSE_OFF_PRIMARY, ScreenshotStore, scaled_size
from desktop_hands.guards import Refused
from desktop_hands.winapi import Rect
from tests.fakes import FakeWin32, FakeWindow
from tests.test_guards import make_guards

# Primary monitors as a per-monitor-v2 process sees them: physical pixels at each DPI scale.
# A logical-pixel leak would show up as 1536x864 / 2048x1152 / 1920x1080 instead.
MONITORS = {
    "100%": Rect(0, 0, 1920, 1080),
    "125%": Rect(0, 0, 2560, 1440),
    "150%": Rect(0, 0, 2880, 1800),
    "125% 1080p": Rect(0, 0, 1920, 1080),  # the user's PC: 1536x864 logical without awareness
}
EXPECTED = {  # image size per (dpi, size)
    ("100%", "small"): (768, 432), ("100%", "default"): (1280, 720),
    ("100%", "full"): (1920, 1080),
    ("125%", "small"): (768, 432), ("125%", "default"): (1280, 720),
    ("125%", "full"): (2560, 1440),
    ("150%", "small"): (768, 480), ("150%", "default"): (1280, 800),
    ("150%", "full"): (2880, 1800),
    ("125% 1080p", "small"): (768, 432), ("125% 1080p", "default"): (1280, 720),
    ("125% 1080p", "full"): (1920, 1080),
}


@pytest.mark.parametrize("dpi,size", list(EXPECTED))
def test_scaling_per_dpi_and_size(dpi, size):
    mon = MONITORS[dpi]
    api = FakeWin32([], primary=mon)
    store = ScreenshotStore()
    shot, png = capture.take(api, store, size)

    assert api.captures == [mon]  # the whole primary monitor, in physical pixels
    assert (shot.img_w, shot.img_h) == EXPECTED[(dpi, size)]
    assert PILImage.open(io.BytesIO(png)).size == EXPECTED[(dpi, size)]

    # Corners and centre land on the matching physical pixels.
    ox, oy = store.to_physical(shot.id, 0, 0)
    assert 0 <= ox < math.ceil(shot.scale) and 0 <= oy < math.ceil(shot.scale)
    px, py = store.to_physical(shot.id, shot.img_w - 1, shot.img_h - 1)
    assert mon.right - math.ceil(shot.scale) <= px < mon.right
    assert mon.bottom - math.ceil(shot.scale) <= py < mon.bottom
    cx, cy = store.to_physical(shot.id, shot.img_w // 2, shot.img_h // 2)
    assert abs(cx - mon.right / 2) <= shot.scale and abs(cy - mon.bottom / 2) <= shot.scale

    # Any physical point survives physical → image → physical within one image pixel.
    for tx, ty in [(1, 1), (333, 777), (mon.right - 2, mon.bottom - 2)]:
        ix, iy = int(tx / shot.scale), int(ty / shot.scale)
        bx, by = store.to_physical(shot.id, ix, iy)
        assert abs(bx - tx) <= shot.scale and abs(by - ty) <= shot.scale


def test_full_size_is_one_to_one():
    store = ScreenshotStore()
    shot, _ = capture.take(FakeWin32([], primary=MONITORS["125%"]), store, "full")
    assert shot.scale == 1.0
    assert store.to_physical(shot.id, 1234, 567) == (1234, 567)


def test_never_upscales():
    assert scaled_size(640, 480, 1280) == (640, 480)
    assert scaled_size(1080, 1920, 768) == (432, 768)  # portrait: the long edge is the height


def test_origin_is_applied():
    store = ScreenshotStore()
    shot = store.register(Rect(100, 50, 1100, 550), "full")
    assert store.to_physical(shot.id, 0, 0) == (100, 50)


def test_ids_are_unique():
    store = ScreenshotStore()
    a, b = store.register(MONITORS["100%"], "small"), store.register(MONITORS["100%"], "default")
    assert a.id != b.id
    assert store.latest == b
    store.get(a.id)  # both valid until an action


def test_stale_id_is_refused_after_an_action(tmp_path):
    store = ScreenshotStore()
    guards = make_guards(tmp_path, before_act=store.invalidate)
    old = store.register(MONITORS["100%"], "default")
    guards.action(1, lambda: {})
    with pytest.raises(Refused, match=f"stale screenshot_id {old.id}, take a new screenshot"):
        store.to_physical(old.id, 10, 10)
    new = store.register(MONITORS["100%"], "full")  # a screenshot taken after the action
    assert store.to_physical(new.id, 10, 10) == (10, 10)


def test_refused_action_does_not_make_ids_stale(tmp_path):
    store = ScreenshotStore()
    guards = make_guards(tmp_path, before_act=store.invalidate, focus=lambda w: "focus check failed")
    shot = store.register(MONITORS["100%"], "default")
    with pytest.raises(Refused):
        guards.action(1, lambda: {})
    store.get(shot.id)  # no input was sent, so the screen the id describes is still current


@pytest.mark.parametrize("bad", ["s99", "x1", "", "1", None])
def test_unknown_id_is_refused(bad):
    store = ScreenshotStore()
    store.register(MONITORS["100%"], "default")
    with pytest.raises(Refused, match="unknown screenshot_id"):
        store.get(bad)


@pytest.mark.parametrize("x,y", [(-1, 0), (0, -1), (1280, 0), (0, 720), (5000, 5000)])
def test_point_outside_the_image_is_refused(x, y):
    store = ScreenshotStore()
    shot = store.register(MONITORS["100%"], "default")  # 1280x720
    with pytest.raises(Refused, match="outside screenshot"):
        store.to_physical(shot.id, x, y)


@pytest.mark.parametrize("rect,on_primary", [
    (Rect(100, 100, 900, 700), True),
    (Rect(-200, -50, 300, 400), True),        # partly on the primary
    (Rect(1900, 1000, 2600, 1500), True),     # one corner overlaps
    (Rect(1920, 0, 3840, 1080), False),       # wholly on a monitor to the right
    (Rect(-1920, 0, 0, 1080), False),         # wholly on a monitor to the left
    (Rect(0, 1080, 1920, 2160), False),       # below, touching edge only
])
def test_off_primary_window_is_refused(rect, on_primary):
    api = FakeWin32([FakeWindow(5, rect=rect)], primary=MONITORS["100%"])
    expected = None if on_primary else REFUSE_OFF_PRIMARY
    assert capture.primary_refusal(api, 5) == expected
