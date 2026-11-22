"""`ui_tree` and element ids (task 10). Pure logic over a UIA backend (uia.UiaBackend for real,
a fake in tests).

Contract: docs/spec-tools.md, "`ui_tree` and element ids". The backend walks the Raw view
depth-first and hands each node to a `visit` callback; this module filters, limits, maps rects to
the latest screenshot's pixel space and issues element ids.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Callable

from desktop_hands.capture import ScreenshotStore
from desktop_hands.guards import Refused
from desktop_hands.winapi import Rect

DEFAULT_DEPTH, MAX_DEPTH = 8, 15
DEFAULT_NODES, MAX_NODES = 300, 600
VISIT_CAP = 5000          # nodes visited per walk, returned or not
FIND_DEPTH = 30           # click_element re-resolves deeper than ui_tree shows
NAME_MAX = 200
VALUE_MAX = 100
MOVE_TOLERANCE_PX = 2
WALK_SECONDS = 10.0

# Control types that count as interactive even when unnamed (uiautomation's ControlTypeName).
INTERACTIVE = frozenset({
    "ButtonControl", "CheckBoxControl", "ComboBoxControl", "DataItemControl", "DocumentControl",
    "EditControl", "HyperlinkControl", "ListItemControl", "MenuItemControl",
    "RadioButtonControl", "ScrollBarControl", "SliderControl", "SpinnerControl",
    "SplitButtonControl", "TabItemControl", "TreeItemControl",
})

REFUSE_STALE = "stale element, call ui_tree again"
REFUSE_NOT_AT_CENTRE = ("click_element: something else is at the element's centre (covered, "
                        "scrolled under, or hit-testing can't confirm it): take a screenshot "
                        "and use click instead")

# A field whose name looks secret never shows its value, even when IsPassword is false (a web
# field masked with CSS).
SECRET_NAME = re.compile(r"\b(password|passcode|passphrase|pin|contraseña|clave|secret|"
                         r"cvv|cvc|token)\b", re.IGNORECASE)


@dataclass
class RawNode:
    """One node as the backend sees it. `value` is a callable because reading ValuePattern costs
    a cross-process call: only kept, non-password nodes pay for it."""
    runtime_id: tuple
    control_type: str
    name: str
    rect: Rect               # physical pixels
    offscreen: bool
    password: bool
    depth: int
    cut_children: bool       # it has children the depth limit hid
    value: Callable[[], "str | None"] = lambda: None


@dataclass(frozen=True)
class Element:
    hwnd: int
    runtime_id: tuple
    rect: Rect
    name: str = ""
    control_type: str = ""
    ancestors: tuple = ()  # runtime ids from the window root down to the parent


def _empty(r: Rect) -> bool:
    return r.right <= r.left or r.bottom <= r.top


class ElementStore:
    """element_id → Element. An id belongs to the latest ui_tree of its window: a newer ui_tree
    of that window, or any action (invalidate), makes it stale. Thread-safe: the UIA worker adds
    ids while tool threads read and invalidate."""

    def __init__(self) -> None:
        self._issued = 0
        self._live: dict[str, Element] = {}
        self._lock = threading.Lock()

    def new_snapshot(self, hwnd: int) -> None:
        with self._lock:
            self._live = {k: e for k, e in self._live.items() if e.hwnd != hwnd}

    def add(self, el: Element, cancel: threading.Event | None = None) -> str | None:
        """None (no id) once `cancel` is set: a walk the caller gave up on issues nothing."""
        with self._lock:
            if cancel is not None and cancel.is_set():
                return None
            self._issued += 1
            eid = f"e{self._issued}"
            self._live[eid] = el
            return eid

    def invalidate(self) -> None:
        with self._lock:
            self._live.clear()

    def get(self, eid, hwnd) -> Element:
        with self._lock:
            el = self._live.get(eid) if isinstance(eid, str) else None
            issued = self._issued
        if el is None:
            if _issued(eid, issued):
                raise Refused(REFUSE_STALE)
            raise Refused(f"unknown element_id {eid!r}, call ui_tree")
        if el.hwnd != hwnd:
            raise Refused("element_id belongs to another window")
        return el


def _issued(eid, issued: int) -> bool:
    return (isinstance(eid, str) and eid.startswith("e") and eid[1:].isdigit()
            and 1 <= int(eid[1:]) <= issued)


def _clamp(value, default: int, top: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(1, min(value, top))


def to_image_rect(shots: ScreenshotStore, r: Rect) -> dict:
    """Physical rect → the pixel space of the latest screenshot (physical if there is none)."""
    shot = shots.latest
    if shot is None:
        return {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom}
    s = shot.scale
    return {"left": round((r.left - shot.origin_x) / s), "top": round((r.top - shot.origin_y) / s),
            "right": round((r.right - shot.origin_x) / s),
            "bottom": round((r.bottom - shot.origin_y) / s)}


def build_tree(backend, hwnd: int, shots: ScreenshotStore, store: ElementStore,
               max_depth=DEFAULT_DEPTH, max_nodes=DEFAULT_NODES) -> dict:
    """Walk, filter and issue ids. On any failure the window's ids are dropped, and a walk the
    caller gave up on (timeout) is cancelled: it issues no more ids."""
    max_depth = _clamp(max_depth, DEFAULT_DEPTH, MAX_DEPTH)
    max_nodes = _clamp(max_nodes, DEFAULT_NODES, MAX_NODES)
    store.new_snapshot(hwnd)
    nodes: list[dict] = []
    state = {"visited": 0, "cut": False, "full": False}
    cancel = threading.Event()

    path: list[tuple] = []  # runtime ids from the root down to the current node (DFS order)

    def visit(raw: RawNode) -> bool:
        if cancel.is_set():
            return False
        del path[raw.depth:]
        ancestors = tuple(path)
        path.append(tuple(raw.runtime_id))
        state["visited"] += 1
        if state["visited"] > VISIT_CAP:
            state["cut"] = True
            return False
        if raw.cut_children:
            state["cut"] = True
        name = (raw.name or "").strip()
        if raw.offscreen or _empty(raw.rect) or not (name or raw.control_type in INTERACTIVE):
            return True
        if len(nodes) >= max_nodes:
            state["full"] = True  # a node we'd have kept: the limit really cut something
            return False
        rid = tuple(raw.runtime_id)
        # No id without a runtime id: re-resolving it later could match a different element.
        eid = (store.add(Element(hwnd, rid, raw.rect, name, raw.control_type, ancestors), cancel)
               if rid else None)
        node = {"id": eid, "role": raw.control_type.removesuffix("Control"),
                "name": name[:NAME_MAX], "rect": to_image_rect(shots, raw.rect)}
        if not raw.password and not SECRET_NAME.search(name):
            value = raw.value()
            if isinstance(value, str) and value and len(value) <= VALUE_MAX:
                node["value"] = value
        nodes.append(node)
        return True

    try:
        completed = backend.walk(hwnd, max_depth, visit, WALK_SECONDS, cancel=cancel)
    except BaseException:
        cancel.set()
        store.new_snapshot(hwnd)
        raise
    truncated = state["cut"] or state["full"] or not completed
    return {"window": hwnd, "nodes": list(nodes), "truncated": truncated,
            "screenshot_id": shots.latest.id if shots.latest else None,
            "rect_space": "screenshot" if shots.latest else "physical"}


def resolve(backend, el: Element) -> Rect | None:
    """click_element: find the element again by runtime id. Its current rect, or None if it is
    gone, offscreen, empty, or no longer the same kind of element (a recycled container keeps
    its runtime id but may now hold another item)."""
    found: dict = {}
    cancel = threading.Event()

    def visit(raw: RawNode) -> bool:
        if cancel.is_set():
            return False
        if tuple(raw.runtime_id) == el.runtime_id:
            found["raw"] = raw
            return False
        return True

    try:
        backend.walk(el.hwnd, FIND_DEPTH, visit, WALK_SECONDS, visit_cap=VISIT_CAP,
                     cancel=cancel)
    except BaseException:
        cancel.set()
        raise
    raw = found.get("raw")
    if raw is None or raw.offscreen or _empty(raw.rect):
        return None
    if raw.control_type != el.control_type or (raw.name or "").strip() != el.name:
        return None
    return raw.rect


def at_centre(backend, el: Element) -> bool:
    """Nothing else covers the element's centre, not even something inside the same window
    (an in-page overlay). UIA hit-testing at the centre must find one of:
    - the element or a descendant (its runtime id is in the hit's ancestor chain);
    - the same element through another provider (some apps expose one control under two
      runtime ids): the same control type and the same rect within MOVE_TOLERANCE_PX;
    - one of the element's own ancestors (hit-testing often stops at a container).
    Measured on a real window (2026-11-22): the runtime-id test alone accepted 3 of 10 visible
    buttons, so it can't be the only test."""
    x, y = centre(el.rect)
    hit = backend.hit_at(x, y)
    if el.runtime_id in hit["chain"]:
        return True
    rect = hit.get("rect")
    if rect is not None and hit.get("type") == el.control_type and not moved(rect, el.rect):
        return True
    return bool(hit["chain"]) and hit["chain"][0] in el.ancestors


EDITOR_TYPES = frozenset({"DocumentControl", "EditControl"})
BLANK, CONTENT, UNKNOWN = "blank", "content", "unknown"


def editor_state(backend, hwnd: int) -> str:
    """launch_app notepad: is the new window an empty document? Windows 11 Notepad restores the
    previous session's tabs, so a "new" window can open showing an old file (2026-11-22).

    CONTENT: more than one tab, or an on-screen editor holding text, or a password editor.
    BLANK: the walk finished, found at most one tab and at least one on-screen editor, and every
    editor's value reads as whitespace only. UNKNOWN: anything else (no editor yet, an unreadable
    value, a cut walk). Values are read inside `visit`, on the backend's UIA thread."""
    seen = {"tabs": 0, "editors": 0, "content": False, "unreadable": False}

    def visit(raw: RawNode) -> bool:
        if raw.control_type == "TabItemControl":
            seen["tabs"] += 1
            if seen["tabs"] > 1:
                seen["content"] = True
                return False
        elif raw.control_type in EDITOR_TYPES and not raw.offscreen and not _empty(raw.rect):
            seen["editors"] += 1
            if raw.password:
                seen["content"] = True
                return False
            value = raw.value()
            if not isinstance(value, str):
                seen["unreadable"] = True
            elif value.strip():
                seen["content"] = True
                return False
        return True

    completed = backend.walk(hwnd, FIND_DEPTH, visit, WALK_SECONDS, visit_cap=VISIT_CAP)
    if seen["content"]:
        return CONTENT
    if completed and seen["editors"] and not seen["unreadable"]:
        return BLANK
    return UNKNOWN


def moved(a: Rect, b: Rect) -> bool:
    return any(abs(x - y) > MOVE_TOLERANCE_PX
               for x, y in ((a.left, b.left), (a.top, b.top), (a.right, b.right),
                            (a.bottom, b.bottom)))


def centre(r: Rect) -> tuple[int, int]:
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2

