"""Screenshots and coordinate mapping. Pure logic over an `api` object; Pillow only encodes.

Contract: docs/spec-tools.md, "Coordinate space" and "Images". All screen coordinates are
physical pixels (the process is per-monitor-v2 DPI aware). v1 captures the primary monitor only.
Nothing here writes an image to disk.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image as PILImage

from desktop_hands.guards import Refused
from desktop_hands.winapi import Rect

LONG_EDGE = {"small": 768, "default": 1280, "full": None}
REFUSE_OFF_PRIMARY = "window not on the primary monitor (v1 is primary-monitor only)"


@dataclass(frozen=True)
class Shot:
    id: str
    origin_x: int  # physical screen coordinates of the image's top-left pixel
    origin_y: int
    phys_w: int    # captured region, physical pixels
    phys_h: int
    img_w: int     # the image Claude sees
    img_h: int
    foreground: int | None = None  # the window in front when it was taken

    @property
    def scale(self) -> float:
        """Physical pixels per image pixel (1.0 for a full-size image)."""
        return self.phys_w / self.img_w


def scaled_size(w: int, h: int, long_edge: int | None) -> tuple[int, int]:
    """Fit the long edge to `long_edge`, keeping the aspect ratio. Never upscales."""
    if long_edge is None or max(w, h) <= long_edge:
        return w, h
    f = long_edge / max(w, h)
    return max(1, round(w * f)), max(1, round(h * f))


class ScreenshotStore:
    """Issues screenshot ids and maps their pixels to the screen.

    Any action makes every earlier id stale (`invalidate`, called by the guard pipeline right
    before it acts), so a coordinate can't come from a screen that may have changed.
    """

    def __init__(self) -> None:
        self._issued = 0
        self._valid: dict[str, Shot] = {}
        self.latest: Shot | None = None

    def invalidate(self) -> None:
        self._valid.clear()
        self.latest = None

    def register(self, region: Rect, size: str, foreground: int | None = None) -> Shot:
        phys_w, phys_h = region.right - region.left, region.bottom - region.top
        img_w, img_h = scaled_size(phys_w, phys_h, LONG_EDGE[size])
        self._issued += 1
        shot = Shot(f"s{self._issued}", region.left, region.top, phys_w, phys_h, img_w, img_h,
                    foreground)
        self._valid[shot.id] = shot
        self.latest = shot
        return shot

    def get(self, shot_id: str) -> Shot:
        shot = self._valid.get(shot_id)
        if shot is not None:
            return shot
        if _issued_number(shot_id, self._issued):
            raise Refused(f"stale screenshot_id {shot_id}, take a new screenshot")
        raise Refused(f"unknown screenshot_id {shot_id!r}, take a new screenshot")

    def to_physical(self, shot_id: str, x: float, y: float) -> tuple[int, int]:
        """Screenshot pixel → physical screen pixel (the centre of the covered block)."""
        shot = self.get(shot_id)
        if not (0 <= x < shot.img_w and 0 <= y < shot.img_h):
            raise Refused(f"point ({x}, {y}) outside screenshot {shot.id} "
                          f"({shot.img_w}x{shot.img_h})")
        px = min(shot.phys_w - 1, int((x + 0.5) * shot.phys_w / shot.img_w))
        py = min(shot.phys_h - 1, int((y + 0.5) * shot.phys_h / shot.img_h))
        return shot.origin_x + px, shot.origin_y + py


def _issued_number(shot_id: str, issued: int) -> bool:
    if not (isinstance(shot_id, str) and shot_id.startswith("s") and shot_id[1:].isdigit()):
        return False
    return 1 <= int(shot_id[1:]) <= issued


def take(api, store: ScreenshotStore, size: str) -> tuple[Shot, bytes]:
    """Capture the primary monitor, register an id, return the PNG at the size's long edge."""
    region = api.primary_monitor()
    before = api.foreground()
    rgb = api.capture(region)
    # A foreground change mid-capture leaves no window the image is reliably "in front" for.
    foreground = before if api.foreground() == before else None
    shot = store.register(region, size, foreground)
    img = PILImage.frombytes("RGB", (shot.phys_w, shot.phys_h), rgb)
    if (shot.img_w, shot.img_h) != (shot.phys_w, shot.phys_h):
        img = img.resize((shot.img_w, shot.img_h), PILImage.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return shot, buf.getvalue()


def intersects(a: Rect, b: Rect) -> bool:
    return a.left < b.right and b.left < a.right and a.top < b.bottom and b.top < a.bottom


def primary_refusal(api, hwnd: int) -> str | None:
    """Part of rule 5: a target window that doesn't intersect the primary monitor is refused."""
    if not intersects(api.rect(hwnd), api.primary_monitor()):
        return REFUSE_OFF_PRIMARY
    return None
