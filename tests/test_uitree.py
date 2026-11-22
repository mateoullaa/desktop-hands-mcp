"""Task 10: ui_tree and click_element over a fake UIA tree. Nothing touches the real desktop."""

import json
import re

import anyio
import pytest
from mcp.client.client import Client

from desktop_hands import sendinput as si
from desktop_hands import uitree
from desktop_hands.denylist import REFUSE_NO_CAPTURE
from desktop_hands.guards import Refused
from desktop_hands.server import build_server, invalidate_ids
from desktop_hands.state import REFUSE_STOPPED
from desktop_hands.uitree import REFUSE_STALE, ElementStore
from desktop_hands.winapi import Rect
from tests.fakes import FakeNode, FakeUia, FakeWindow
from tests.test_actions import CODE, NOTEPAD, Rig, mouse

SAVE = Rect(100, 50, 180, 90)


def notepad_tree():
    return FakeNode((1,), "WindowControl", "task.txt - Notepad", Rect(0, 0, 1920, 1080), children=[
        FakeNode((2,), "PaneControl", "", Rect(0, 0, 1920, 1080), children=[
            FakeNode((3,), "ButtonControl", "Save", SAVE),
            FakeNode((4,), "EditControl", "", Rect(0, 100, 1920, 1000), value="Córdoba"),
            FakeNode((5,), "EditControl", "Password", Rect(0, 0, 10, 10), password=True,
                     value="hunter2"),
            FakeNode((6,), "TextControl", "hidden", Rect(0, 0, 10, 10), offscreen=True),
            FakeNode((7,), "TextControl", "", Rect(0, 0, 10, 10)),
            FakeNode((8,), "EditControl", "Notes", Rect(0, 0, 10, 10), value="x" * 500),
            FakeNode((10,), "ButtonControl", "Empty", Rect(5, 5, 5, 40)),
        ]),
    ])


def uia_rig(tmp_path, extra=(), trees=None):
    rig = Rig(tmp_path, extra=extra)
    rig.uia = FakeUia(trees if trees is not None else {NOTEPAD: notepad_tree()})
    rig.elements = ElementStore()
    rig.actions.uia, rig.actions.elements = rig.uia, rig.elements
    rig.guards.before_act = invalidate_ids(rig.shots, rig.elements)
    return rig


@pytest.fixture
def rig(tmp_path):
    return uia_rig(tmp_path)


def names(tree):
    return [(n["role"], n["name"]) for n in tree["nodes"]]


# --- ui_tree ---------------------------------------------------------------------------------

def test_ui_tree_keeps_named_or_interactive_on_screen_nodes(rig):
    tree = rig.actions.ui_tree(NOTEPAD)
    assert names(tree) == [("Window", "task.txt - Notepad"), ("Button", "Save"), ("Edit", ""),
                           ("Edit", "Password"), ("Edit", "Notes")]
    assert tree["truncated"] is False and tree["window"] == NOTEPAD
    assert len({n["id"] for n in tree["nodes"]}) == 5


def test_values_only_when_short_and_never_for_passwords(rig):
    nodes = {n["name"] or n["role"]: n for n in rig.actions.ui_tree(NOTEPAD)["nodes"]}
    assert nodes["Edit"]["value"] == "Córdoba"
    assert "value" not in nodes["Password"] and (5,) not in rig.uia.value_reads
    assert "value" not in nodes["Notes"]  # 500 characters: too long


def test_rects_in_the_latest_screenshot_space(rig):
    tree = rig.actions.ui_tree(NOTEPAD)
    save = next(n for n in tree["nodes"] if n["name"] == "Save")
    assert tree["rect_space"] == "physical" and tree["screenshot_id"] is None
    assert save["rect"] == {"left": 100, "top": 50, "right": 180, "bottom": 90}
    sid = rig.shot()  # 1280x720 over 1920x1080: 1.5 physical px per image px
    tree = rig.actions.ui_tree(NOTEPAD)
    save = next(n for n in tree["nodes"] if n["name"] == "Save")
    assert tree["rect_space"] == "screenshot" and tree["screenshot_id"] == sid
    assert save["rect"] == {"left": 67, "top": 33, "right": 120, "bottom": 60}


def test_max_nodes_truncates_and_says_so(tmp_path):
    many = FakeNode((1,), "PaneControl", "", Rect(0, 0, 900, 900), children=[
        FakeNode((i,), "ButtonControl", f"b{i}", Rect(0, 0, 20, 20)) for i in range(10, 20)])
    rig = uia_rig(tmp_path, trees={NOTEPAD: many})
    tree = rig.actions.ui_tree(NOTEPAD, max_nodes=3)
    assert len(tree["nodes"]) == 3 and tree["truncated"] is True
    tree = rig.actions.ui_tree(NOTEPAD, max_nodes=10)
    assert len(tree["nodes"]) == 10 and tree["truncated"] is False  # exactly full is not cut


def test_max_depth_truncates_and_is_clamped(tmp_path):
    node = FakeNode((99,), "ButtonControl", "deepest", Rect(0, 0, 20, 20))
    for i in range(20):  # a 20-level chain of named panes
        node = FakeNode((i,), "PaneControl", f"p{i}", Rect(0, 0, 20, 20), children=[node])
    rig = uia_rig(tmp_path, trees={NOTEPAD: node})
    tree = rig.actions.ui_tree(NOTEPAD, max_depth=3)
    assert len(tree["nodes"]) == 4 and tree["truncated"] is True
    tree = rig.actions.ui_tree(NOTEPAD, max_depth=1000)
    assert len(tree["nodes"]) == uitree.MAX_DEPTH + 1 and tree["truncated"] is True


@pytest.mark.parametrize("bad", [0, -5, True, "8", None])
def test_bad_limits_fall_back_to_sane_values(rig, bad):
    tree = rig.actions.ui_tree(NOTEPAD, max_depth=bad, max_nodes=bad)
    assert tree["nodes"]


def test_ui_tree_counts_no_step(rig):
    rig.actions.ui_tree(NOTEPAD)
    assert rig.run.steps == 0 and rig.user32.events == []


def test_ui_tree_refusals(tmp_path):
    rig = uia_rig(tmp_path)
    with pytest.raises(Refused, match="unknown target_window"):
        rig.actions.ui_tree(4242)
    rig.stop.set("hotkey")
    with pytest.raises(Refused, match=REFUSE_STOPPED):
        rig.actions.ui_tree(NOTEPAD)


def test_ui_tree_refused_while_a_no_capture_window_is_visible(tmp_path):
    keepass = FakeWindow(8, title="db", process="KeePass.exe", rect=Rect(0, 0, 200, 200))
    rig = uia_rig(tmp_path, extra=[keepass])
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_CAPTURE)):
        rig.actions.ui_tree(NOTEPAD)
    assert rig.uia.walks == 0


def test_ui_tree_refused_on_a_minimized_confidential_window(tmp_path):
    keepass = FakeWindow(8, title="db", process="KeePass.exe", minimized=True)
    rig = uia_rig(tmp_path, extra=[keepass], trees={8: notepad_tree()})
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_CAPTURE)):
        rig.actions.ui_tree(8)  # the global check passes (minimized); the window check doesn't
    assert rig.uia.walks == 0


def test_ui_tree_backend_failure_is_a_plain_refusal(rig):
    rig.uia.fail = True
    with pytest.raises(Refused, match="ui_tree failed"):
        rig.actions.ui_tree(NOTEPAD)


# --- element ids -----------------------------------------------------------------------------

def save_id(tree):
    return next(n["id"] for n in tree["nodes"] if n["name"] == "Save")


def test_a_newer_ui_tree_of_the_same_window_makes_ids_stale(tmp_path):
    rig = uia_rig(tmp_path, trees={NOTEPAD: notepad_tree(), CODE: notepad_tree()})
    old = save_id(rig.actions.ui_tree(NOTEPAD))
    other = save_id(rig.actions.ui_tree(CODE))  # another window: NOTEPAD's ids survive
    assert rig.elements.get(old, NOTEPAD)
    rig.actions.ui_tree(NOTEPAD)
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.elements.get(old, NOTEPAD)
    assert rig.elements.get(other, CODE)


def test_any_action_makes_ids_stale(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.actions.focus(NOTEPAD, "Notepad")
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.run.steps == 1 and mouse(rig.user32.events) == []  # the refusal cost no step


@pytest.mark.parametrize("eid,match", [("e999", "unknown element_id"), ("x", "unknown"),
                                       (None, "unknown"), ("e0", "unknown")])
def test_unknown_element_ids(rig, eid, match):
    rig.actions.ui_tree(NOTEPAD)
    with pytest.raises(Refused, match=match):
        rig.actions.click_element(NOTEPAD, "Save", eid)


# --- click_element ---------------------------------------------------------------------------

def test_click_element_clicks_the_centre(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    result, _ = rig.actions.click_element(NOTEPAD, "Save button", eid)
    move, down, up = mouse(rig.user32.events)
    assert (move[1], move[2]) == si.normalize(140, 70, 1920, 1080)
    assert (down[4], up[4]) == (si.MOUSEEVENTF_LEFTDOWN, si.MOUSEEVENTF_LEFTUP)
    assert result["step"] == 1 and rig.api.foreground() == NOTEPAD


def test_click_element_refuses_a_moved_element(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    button = rig.uia.trees[NOTEPAD].children[0].children[0]
    button.rect = Rect(SAVE.left + 3, SAVE.top, SAVE.right + 3, SAVE.bottom)  # 3 px > tolerance
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_click_element_tolerates_a_tiny_shift(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    button = rig.uia.trees[NOTEPAD].children[0].children[0]
    button.rect = Rect(SAVE.left + 2, SAVE.top - 1, SAVE.right + 2, SAVE.bottom)
    rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert len(mouse(rig.user32.events)) == 3


def test_click_element_refuses_a_vanished_element(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.trees[NOTEPAD].children[0].children.pop(0)
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_click_element_refuses_an_element_now_offscreen(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.trees[NOTEPAD].children[0].children[0].offscreen = True
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.actions.click_element(NOTEPAD, "Save button", eid)


def test_click_element_with_another_windows_id_is_refused(tmp_path):
    rig = uia_rig(tmp_path, trees={NOTEPAD: notepad_tree(), CODE: notepad_tree()})
    eid = save_id(rig.actions.ui_tree(CODE))
    with pytest.raises(Refused, match="belongs to another window"):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.run.steps == 0


def test_click_element_still_checks_the_point(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.api.at[(140, 70)] = CODE
    with pytest.raises(Refused, match="another window covers"):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_click_element_lookup_failure_refuses(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.fail = True
    with pytest.raises(Refused, match="UIA lookup failed"):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_click_element_on_a_no_input_window_is_refused(tmp_path):
    rig = uia_rig(tmp_path, trees={CODE: notepad_tree()})
    eid = save_id(rig.actions.ui_tree(CODE))  # reading VS Code is allowed; acting is not
    with pytest.raises(Refused, match="NO-INPUT: VS Code"):
        rig.actions.click_element(CODE, "Save button", eid)
    assert rig.user32.events == []


# --- over MCP --------------------------------------------------------------------------------

def test_ui_tree_over_mcp(rig):
    server = build_server(rig.api, rig.guards, rig.shots, rig.deny, rig.known,
                          actions=rig.actions, lock=rig.lock)

    async def go():
        async with Client(server) as client:
            tree = await client.call_tool("ui_tree", {"window": NOTEPAD, "max_nodes": 2})
            eid = (tree.structured_content or json.loads(tree.content[0].text))["nodes"][1]["id"]
            click = await client.call_tool("click_element", {"target_window": NOTEPAD,
                                                             "target": "Save", "element_id": eid})
            return tree, click

    tree, click = anyio.run(go)
    data = tree.structured_content or json.loads(tree.content[0].text)
    assert [n["name"] for n in data["nodes"]] == ["task.txt - Notepad", "Save"]
    assert data["truncated"] is True
    assert not click.is_error and json.loads(click.content[0].text)["ok"]


# --- fixes from the task 10 review -----------------------------------------------------------

def test_a_failed_walk_drops_its_ids_and_a_late_visit_adds_none(rig):
    from desktop_hands.uitree import RawNode
    captured = {}

    class Breaks(FakeUia):
        def walk(self, hwnd, max_depth, visit, seconds, visit_cap=5000, cancel=None):
            captured["visit"] = visit
            visit(RawNode((3,), "ButtonControl", "Save", SAVE, False, False, 1, False))
            raise RuntimeError("UIA call timed out")

    rig.actions.uia = Breaks()
    with pytest.raises(Refused, match="ui_tree failed"):
        rig.actions.ui_tree(NOTEPAD)
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.elements.get("e1", NOTEPAD)  # the id issued before the failure is gone
    # The abandoned worker keeps calling visit: it stops at once and issues nothing.
    late = RawNode((4,), "ButtonControl", "Late", SAVE, False, False, 1, False)
    assert captured["visit"](late) is False
    with pytest.raises(Refused, match="unknown element_id"):
        rig.elements.get("e2", NOTEPAD)


def test_no_id_for_an_empty_runtime_id(tmp_path):
    tree = FakeNode((1,), "PaneControl", "", Rect(0, 0, 900, 900), children=[
        FakeNode((), "ButtonControl", "No id", Rect(0, 0, 20, 20)),
        FakeNode((7,), "ButtonControl", "Has id", Rect(30, 0, 50, 20))])
    rig = uia_rig(tmp_path, trees={NOTEPAD: tree})
    nodes = rig.actions.ui_tree(NOTEPAD)["nodes"]
    assert [(n["name"], n["id"] is None) for n in nodes] == [("No id", True), ("Has id", False)]
    with pytest.raises(Refused, match="unknown element_id"):
        rig.actions.click_element(NOTEPAD, "button", None)


def test_click_element_refuses_when_something_else_is_at_its_centre(rig):
    """An in-page overlay (same window, so the point check passes) covers the button."""
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    # The overlay (a sibling, not an ancestor), then the pane and the window.
    rig.uia.at[(140, 70)] = {"chain": [(77,), (2,), (1,)], "type": "PaneControl",
                             "rect": Rect(0, 0, 900, 900)}
    with pytest.raises(Refused, match="something else is at the element's centre"):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_click_element_accepts_a_descendant_at_its_centre(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.at[(140, 70)] = {"chain": [(31,), (3,), (2,), (1,)], "type": "TextControl",
                             "rect": Rect(110, 60, 170, 80)}  # the button's own label
    rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert len(mouse(rig.user32.events)) == 3


def test_click_element_refuses_a_recycled_container(rig):
    """Virtualized lists reuse containers: same runtime id and rect, different item."""
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.trees[NOTEPAD].children[0].children[0].name = "Delete"
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_ui_tree_rechecks_no_capture_after_the_walk(rig):
    real_walk = rig.uia.walk

    def walk_then_password_manager_opens(*args, **kw):
        result = real_walk(*args, **kw)
        rig.api.add_window(FakeWindow(8, title="db", process="KeePass.exe",
                                      rect=Rect(0, 0, 200, 200)))
        return result

    rig.uia.walk = walk_then_password_manager_opens
    with pytest.raises(Refused, match=re.escape(REFUSE_NO_CAPTURE)):
        rig.actions.ui_tree(NOTEPAD)
    with pytest.raises(Refused, match=REFUSE_STALE):
        rig.elements.get("e1", NOTEPAD)  # nothing from that walk stays usable


@pytest.mark.parametrize("name,shown", [("PIN", False), ("Card CVV", False), ("Clave", False),
                                        ("Spinner", True), ("Pinned notes", True)])
def test_values_of_secret_looking_fields_are_never_shown(tmp_path, name, shown):
    tree = FakeNode((1,), "EditControl", name, Rect(0, 0, 90, 20), value="1234")
    rig = uia_rig(tmp_path, trees={NOTEPAD: tree})
    node = rig.actions.ui_tree(NOTEPAD)["nodes"][0]
    assert ("value" in node) is shown


# --- the real backend's worker, with COM init stubbed out (no UIA, no desktop) ---------------

def test_a_hung_uia_call_times_out_and_the_worker_is_replaced():
    import threading

    from desktop_hands import uia
    backend = uia.UiaBackend(init=lambda: None)
    release = threading.Event()
    first = backend._worker
    with pytest.raises(uia.UiaError, match="timed out"):
        backend._call(lambda: release.wait(10), (), 0.05)
    assert first.stuck
    assert backend._call(lambda: "fresh", (), 1.0) == "fresh"  # a new worker answers
    assert backend._worker is not first and first.thread.daemon
    release.set()


def test_a_timed_out_walk_is_cancelled():
    import threading

    from desktop_hands import uia
    backend = uia.UiaBackend(init=lambda: None)
    cancel = threading.Event()
    with pytest.raises(uia.UiaError):
        backend._call(lambda: threading.Event().wait(5), (), 0.05, cancel)  # > grace
    assert cancel.is_set()


def test_a_failed_uia_init_fails_every_call():
    from desktop_hands import uia

    def broken():
        raise OSError("no COM")

    backend = uia.UiaBackend(init=broken)
    with pytest.raises(uia.UiaError, match="UIA init failed"):
        backend._call(lambda: 1, (), 1.0)


def test_click_element_accepts_the_same_element_under_another_runtime_id(rig):
    """Some apps expose one control through two providers: same type and rect, other id."""
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.at[(140, 70)] = {"chain": [(900,), (2,), (1,)], "type": "ButtonControl",
                             "rect": Rect(SAVE.left + 1, SAVE.top, SAVE.right, SAVE.bottom + 1)}
    rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert len(mouse(rig.user32.events)) == 3


def test_click_element_accepts_a_hit_on_its_own_ancestor(rig):
    """Hit-testing often stops at a container: the pane that holds the button."""
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.at[(140, 70)] = {"chain": [(2,), (1,)], "type": "PaneControl",
                             "rect": Rect(0, 0, 1920, 1080)}
    rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert len(mouse(rig.user32.events)) == 3


@pytest.mark.parametrize("hit", [
    {"chain": [(55,), (2,), (1,)], "type": "ButtonControl", "rect": Rect(130, 60, 150, 80)},
    {"chain": [(56,), (2,), (1,)], "type": "EditControl", "rect": SAVE},  # same rect, other type
    {"chain": [], "type": "", "rect": None},                              # nothing at all
])
def test_click_element_refuses_another_element_at_its_centre(rig, hit):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    rig.uia.at[(140, 70)] = hit
    with pytest.raises(Refused, match="something else is at the element's centre"):
        rig.actions.click_element(NOTEPAD, "Save button", eid)
    assert rig.user32.events == []


def test_elements_record_their_ancestors(rig):
    eid = save_id(rig.actions.ui_tree(NOTEPAD))
    assert rig.elements.get(eid, NOTEPAD).ancestors == ((1,), (2,))
