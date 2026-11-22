"""The real UIA backend (uiautomation, Raw view). The only module that imports uiautomation.

UIA COM objects belong to the thread that created them, and mcp runs sync tools in arbitrary
worker threads, so every UIA call runs on one dedicated daemon thread (initialized once for
COM/UIA). The visit callback (uitree.py, pure) runs on that thread too and only touches plain
data. Read-only: nothing here invokes a pattern that changes the UI.

A target app that hangs can block a UIA call for a long time. The caller gives up after its
budget; the stuck worker is then abandoned (daemon, so it never blocks exit) and the next call
gets a fresh one, so one hung app can't wedge every later ui_tree.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout

from desktop_hands.uitree import VISIT_CAP, RawNode
from desktop_hands.winapi import Rect

log = logging.getLogger("desktop_hands")

VALUE_PATTERN_ID = 10002  # uiautomation.PatternId.ValuePattern
CHILDREN_CAP = 2000       # siblings read under one node (a huge list, or a looping provider)
ANCESTRY_CAP = 64
GRACE_SECONDS = 2.0       # on top of the walk budget before the worker counts as stuck


class UiaError(RuntimeError):
    pass


def _init_uia() -> None:
    import uiautomation as auto

    auto.InitializeUIAutomationInCurrentThread()


class _Worker:
    def __init__(self, init=_init_uia) -> None:
        self.init = init
        self.jobs: queue.Queue = queue.Queue()
        self.stuck = False
        self.thread = threading.Thread(target=self._run, name="desktop-hands-uia", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            self.init()
        except Exception as exc:  # every job on this worker will fail with this
            init_error: Exception | None = exc
        else:
            init_error = None
        while True:
            fn, args, future = self.jobs.get()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                if init_error is not None:
                    raise UiaError(f"UIA init failed ({type(init_error).__name__})")
                future.set_result(fn(*args))
            except BaseException as exc:
                future.set_exception(exc)

    def submit(self, fn, *args) -> Future:
        future: Future = Future()
        self.jobs.put((fn, args, future))
        return future


class UiaBackend:
    def __init__(self, init=_init_uia) -> None:
        self._init = init
        self._worker = _Worker(init)
        self._lock = threading.Lock()

    def _call(self, fn, args, seconds: float, cancel: threading.Event | None = None):
        with self._lock:
            if self._worker.stuck:
                self._worker = _Worker(self._init)
            worker = self._worker
        future = worker.submit(fn, *args)
        try:
            return future.result(timeout=seconds + GRACE_SECONDS)
        except FutureTimeout:
            if cancel is not None:
                cancel.set()  # the walk stops at its next node and visits nothing more
            worker.stuck = True
            log.warning("UIA call timed out; the worker is replaced")
            raise UiaError("UIA call timed out") from None

    def walk(self, hwnd: int, max_depth: int, visit, seconds: float,
             visit_cap: int = VISIT_CAP, cancel: threading.Event | None = None) -> bool:
        """Depth-first over the Raw view from the window's root element. Returns True if the walk
        finished, False if `visit` stopped it, a cap was hit, time ran out or `cancel` was set.
        Raises UiaError on a timeout or when the window has no UIA element."""
        cancel = cancel if cancel is not None else threading.Event()
        deadline = time.monotonic() + seconds
        return self._call(_walk, (hwnd, max_depth, visit, deadline, visit_cap, cancel), seconds,
                          cancel)

    def hit_at(self, x: int, y: int, seconds: float = 5.0) -> dict:
        """What UIA hit-testing finds at physical (x, y): {"chain": runtime ids of the hit
        element and its ancestors, innermost first; "type": its control type; "rect": its
        rect}."""
        return self._call(_hit_at, (x, y), seconds)


def _walk(hwnd, max_depth, visit, deadline, visit_cap, cancel) -> bool:
    import uiautomation as auto

    root = auto.ControlFromHandle(hwnd)
    if root is None:
        raise UiaError("no UIA element for that window")
    count = 0

    def out_of_budget() -> bool:
        return cancel.is_set() or time.monotonic() > deadline

    # Iterative DFS: (control, depth). Children are pushed in reverse to keep document order.
    stack = [(root, 0)]
    while stack:
        if out_of_budget() or count >= visit_cap:
            return False
        ctrl, depth = stack.pop()
        count += 1
        try:
            children = []
            cut = False
            if depth < max_depth:
                child = ctrl.GetFirstChildControl()
                while child is not None:
                    if len(children) >= CHILDREN_CAP or out_of_budget():
                        cut = True
                        break
                    children.append(child)
                    child = child.GetNextSiblingControl()
            else:
                cut = ctrl.GetFirstChildControl() is not None
            raw = _raw(ctrl, depth, cut)
        except Exception:  # the element vanished mid-walk (COMError and friends): skip it
            continue
        if cancel.is_set() or not visit(raw):
            return False
        stack.extend((c, depth + 1) for c in reversed(children))
    return True


def _hit_at(x: int, y: int) -> dict:
    import uiautomation as auto

    ctrl = auto.ControlFromPoint(x, y)
    if ctrl is None:
        return {"chain": [], "type": "", "rect": None}
    r = ctrl.BoundingRectangle
    hit = {"type": ctrl.ControlTypeName, "rect": Rect(r.left, r.top, r.right, r.bottom)}
    chain: list[tuple] = []
    while ctrl is not None and len(chain) < ANCESTRY_CAP:
        try:
            chain.append(tuple(ctrl.GetRuntimeId() or ()))
            ctrl = ctrl.GetParentControl()
        except Exception:
            break
    return {"chain": chain, **hit}


def _raw(ctrl, depth: int, cut: bool) -> RawNode:
    r = ctrl.BoundingRectangle
    password = bool(ctrl.IsPassword)

    def value():
        if password:
            return None
        try:
            pattern = ctrl.GetPattern(VALUE_PATTERN_ID)
            return pattern.Value if pattern else None
        except Exception:
            return None

    return RawNode(runtime_id=tuple(ctrl.GetRuntimeId() or ()),
                   control_type=ctrl.ControlTypeName, name=ctrl.Name or "",
                   rect=Rect(r.left, r.top, r.right, r.bottom), offscreen=bool(ctrl.IsOffscreen),
                   password=password, depth=depth, cut_children=cut, value=value)
