# SPDX-License-Identifier: GPL-3.0-or-later
"""Private Xvfb, real Xschem and the offscreen child occurrence chooser."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from penguin import probe, schematic, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrange
from test_live_bridge import away, click, dock, focused, geometry, session, settle, wait_for
from penguin import wording

wording.language = "en"


def enter(root, scope):
    inst = schematic._instances(root.top, root.project)["pg1:" + scope + ":block"]
    dock.scope.currentText = inst.cell.name
    dock.buttons["Edit cell"].click()
    child = dock.ed
    assert child.parent is root and child.bridge is None
    dock.context.select_occurrence(scope)
    if root.bridge:
        assert dock.probe_prefix(child) == scope + "/"
    return child


def check(root, tk):
    link = root.bridge
    process = link._child
    before = verify.revision(root.top)
    child = enter(root, "x2")
    tk("wm withdraw .")
    with patch("subprocess.Popen", side_effect=AssertionError("duplicate Xschem")) as launch:
        dock.buttons["Xschem"].click()
        launch.assert_not_called()
    wait_for(lambda: tk("wm state .") == "normal", "redisplay linked session")
    assert child.probe_bridge is link and link._child is process
    view = child.view
    view.max_hier_levels = 1
    view.zoom_fit()
    settle()
    points = {a.label: a.point.to_dtype(child.dbu) for a in child.base.anchors}
    selected = "lindex [xschem selected_set] 0"
    # Synthetic bus envelopes over the real parent session. x1/Y and x2/A
    # share MID at the root but must remain separate when editing x2.
    def bus(prefix):
        schematic._write(link._dir / "to-klayout", "B" + prefix + "A\n" + prefix + "Y")
        return link.poll_terminal(dock.probe_prefix(child))

    assert bus("x1/") is None
    assert bus("x2/") == ("A", "Y")
    tk("after cancel ::penguin::tick")
    dock.net.currentText = "A"
    dock.call(dock.show_net)
    mailbox = link._dir / "to-xschem"
    assert mailbox.read_text() == "Nx2/A"
    dock.selection_changed()
    assert not mailbox.exists()
    tk("::penguin::tick")
    view.zoom_fit()
    settle()
    click(view, points["M7.G"])
    wait_for(lambda: tk("xschem get sch_path") == ".x2." and tk(selected) == "M7", "native child selection")
    view.clear_object_selection()
    view.max_hier()
    dock.call(probe.choose, dock, ["M2.G", "M2.D"])
    pins = dock.pins
    pins.search.text = "M2.G"
    pins.items.currentRow = 0
    pins.button.click()
    pins.dialog.hide()
    wait_for(lambda: tk(selected) == "M2" and tk("xschem get sch_path") == ".x2.", "child pin")
    tk("set m .menubar.penguin; $m post 40 40; $m invoke 0; $m unpost")
    focused(child, "M2.D", points["M2.D"])
    tk("xschem unselect_all; xschem select instance p1")
    wait_for(lambda: dock.net.currentText == "A" and not dock.focus, "local A rather than parent MID")
    dock.net.currentText = "Y"
    dock.call(dock.show_net)
    wait_for(lambda: not (link._dir / "to-xschem").exists()
             and tk("lindex [xschem list_hilights all_nets] 1") == "Y", "child-local Show net")
    assert tk("xschem get sch_path") == ".x2."
    away(child)
    tk("xschem unselect_all; xschem go_back; xschem select instance x1; "
       "xschem descend 1; xschem unselect_all; xschem select instance M7")
    wait_for(lambda: (link._dir / "reading").read_text() == "Ix1/M7", "sibling delivery")
    assert not dock.focus and not view.box().touches(child.top.bbox().to_dtype(child.dbu))
    dock.context.select_occurrence("x1")
    tk("xschem unselect_all; ::penguin::update; xschem select instance M7")
    unit = schematic._instances(child.top, child.project)["pg1:M7:0"]
    focused(child, "M7", unit.bbox().center().to_dtype(child.dbu))
    print("One Xschem, redisplay, native and reverse instance, pin, net and sibling isolation PASS", flush=True)

    tk("xschem unselect_all; xschem go_back; xschem wire 200 200 300 200")
    wait_for(lambda: link.modified, "dirty parent")
    dock.buttons["Update"].click()
    assert dock.ed is child and "unsaved" in dock.status.text

    def refused():
        try:
            arrange.place(child, ["pg1:M7:0"], x=100000)
        except ValueError as exc:
            assert "Xschem" in str(exc), exc
        else:
            raise AssertionError("edited child against stale parent")
        assert verify.revision(root.top) == before
    refused()
    tk("xschem select instance x2; ::penguin::update; xschem unselect_all; xschem undo; xschem save")
    wait_for(lambda: not link.modified, "saved parent")
    source = Path(root.project["source"])
    source.write_text(source.read_text() + "\n")
    assert schematic.stale(root.project)
    refused()
    tk("xschem select instance x1; ::penguin::update")
    dock.buttons["Update"].click()
    assert dock.ed is root and dock.eco.ed is root and not dock.eco.changes, dock.status.text
    dock.eco.button.click()
    settle()
    assert root.bridge is link and not schematic.stale(root.project) and not dock.focus
    child = enter(root, "x2")
    child.fresh()
    panel = dock.placement
    dock.buttons["Place"].click()
    panel.units.item(0).setSelected(True)
    dock.call(panel.focus)
    wait_for(lambda: tk("xschem get sch_path") == ".x2." and tk(selected) == panel.rows[0][1], "manual child Show")
    assert link._child is process and verify.revision(root.top) == before
    original = geometry(root.top)
    arrange.place(child, ["pg1:M7:0"], x=100000)
    assert geometry(root.top) != original
    dock.window.cm_undo()
    dock.tick()
    assert geometry(root.top) == original and root.bridge is link
    print("Unsaved and external parent blocked, Update at root, no stale replay, manual child Show PASS", flush=True)


def recover(root, tk):
    old = root.bridge
    enter(root, "x2")
    tk("after idle {quit_xschem}")
    assert old._child.wait(timeout=5) == 0
    dock.tick()
    assert "disconnected" in dock.results.text
    dock.buttons["Xschem"].click()
    assert root.bridge is old and "disconnected" in dock.status.text
    dock.buttons["Update"].click()
    assert dock.ed is root and dock.eco.ed is root and not dock.eco.changes
    dock.eco.button.click()
    assert root.bridge is None and not old._dir.exists()
    child = enter(root, "x2")
    dock.buttons["Xschem"].click()
    new = root.bridge
    assert new is not old and new is child.probe_bridge and child.bridge is None
    try:
        wait_for(lambda: tk("winfo exists .menubar.penguin") == "1", "reopened Tk menu")
        assert Path(tk("xschem get schname 0")).resolve() == Path(root.project["source"]).resolve()
        dock.buttons["Xschem"].click()
        assert root.bridge is new and new._child.poll() is None
        # Queue without a dock tick, then leave the occurrence. The top
        # must not replay this child selection on its first tick.
        tk("xschem select instance x2; xschem descend 1; xschem unselect_all; xschem select instance M7; ::penguin::update")
        incoming = new._dir / "to-klayout"
        assert incoming.read_text() == "Ix2/M7"
        dock.scope.currentText = root.top.name
        dock.buttons["Edit cell"].click()
        settle()
        assert dock.ed is root and root.bridge is new and not incoming.exists() and not dock.focus
        tk("xschem unselect_all; ::penguin::update; xschem select instance M7")
        wait_for(lambda: dock.status.text == "Probe · x2/M7" and dock.focus, "fresh parent delivery")
        tk("after idle {exit 0}")
        assert new._child.wait(timeout=5) == 0
        print("Child disconnect, reviewed relaunch, pending suppression and fresh parent delivery PASS", flush=True)
    finally:
        new.close()
        if new._child.poll() is None:
            new._child.kill()
            new._child.wait(timeout=5)


assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
dock.window.resize(1400, 960)
dock.window.show()
with tempfile.TemporaryDirectory() as tmp, session(Path(tmp)) as pair:
    check(*pair)
with tempfile.TemporaryDirectory() as tmp, session(Path(tmp), quitting=True) as pair:
    recover(*pair)
