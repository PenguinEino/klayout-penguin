# SPDX-License-Identifier: GPL-3.0-or-later
"""A live Penguin dock and Xschem/Tk, with their production timers and mailboxes."""
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import placement, probe, schematic as sch, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrange
import channels
import examples
from test_body_role import geometry
from xschem_live import live_session, settle, wait_for
from penguin import wording

wording.language = "en"


dock = ui.panel
app, qt = pya.QApplication, pya.Qt


def session(root, example="hierarchy", *, quitting=False, parallel=False):
    pdk = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem"
    source = Path(examples.make(root)[example])
    if parallel:
        source.write_text(source.read_text().replace("m=1 ", "m=2 "))
    # Explicitly resolve both occurrences to writable, disposable files.
    (root / "Shared.sym").write_bytes((pdk / "TR-1um_5_stdcell/INV_X1.sym").read_bytes())
    (root / "INV_X1.sch").rename(root / "Shared.sch")
    source.write_text(source.read_text().replace("{INV_X1.sym}", "{./Shared.sym}"))

    return live_session(root, lambda: dock.generate(source), quitting=quitting)


def click(view, point):
    canvas, = [w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas"]
    pixel = view.viewport_trans() * point
    scale = view.viewport_width() / canvas.width
    pos = pya.QPointF(round(pixel.x / scale), canvas.height - 1 - round(pixel.y / scale))
    for event, button, held in ((pya.QEvent.MouseMove, qt.NoButton, qt.NoButton),
                                (pya.QEvent.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                                (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)):
        app.sendEvent(canvas, pya.QMouseEvent(event, pos, button, held, qt.NoModifier))
        app.processEvents()


def visible(tk, instance, pin):
    x, y = map(float, tk(f"lrange [xschem instance_pin_coord {instance} name {pin}] 1 2").split())
    dx, dy, zoom, w, h = map(float, tk("list [xschem get xorigin] [xschem get yorigin] "
                                      "[xschem get zoom] [winfo width .drw] [winfo height .drw]").split())
    return 0 <= x + dx <= w * zoom and 0 <= y + dy <= h * zoom


def away(ed):
    ed.view.zoom_box(pya.DBox(900, 900, 901, 901))
    assert not ed.view.box().touches(ed.top.bbox().to_dtype(ed.dbu))


def focused(ed, label, point):
    wait_for(lambda: dock.status.text == "Probe · " + label and ed.view.box().contains(point), label)
    assert len(dock.focus) == 1 and ed.view.box().center().distance(point) < .2, ed.view.box()


def check_array(ed, tk):
    from penguin import editor
    view, top = ed.view, ed.top
    points = {a.label: a.point.to_dtype(ed.dbu) for a in ed.base.anchors}
    selected = "lindex [xschem selected_set] 0"
    highlighted = "lindex [xschem list_hilights all_nets] 1"
    away(ed)
    before = view.box()
    tk("xschem select instance p2")
    wait_for(lambda: hasattr(dock, "pins") and dock.pins.dialog.isVisible()
             and "port.A[1]" in dock.pins.rows, "bus choices")
    pins = dock.pins
    assert "port.A[0]" in pins.rows and pins.items.currentRow == -1 and view.box() == before
    pins.items.currentRow = pins.rows.index("port.A[1]")
    pins.button.click()
    wait_for(lambda: tk(highlighted) == "A[1]", "first bit")
    pins.dialog.hide()
    tk("xschem unselect_all; xschem select instance {x1[1:0]}")
    wait_for(lambda: pins.dialog.isVisible(), "array choices")
    assert all(f"x1[{i}]/M7.G" in pins.rows for i in (1, 0)), pins.rows
    for i in (1, 0):
        label = f"x1[{i}]/M7.G"
        away(ed)
        pins.items.currentRow = pins.rows.index(label)
        pins.button.click()
        wait_for(lambda: tk("xschem get sch_path") == f".x1[{i}]." and tk(selected) == "M7", label)
        settle()
        focused(ed, label, points[label])
        assert dock.net.currentText == f"A[{i}]" and tk(highlighted) == "A"
        away(ed)
        tk("set menu .menubar.penguin; $menu post 40 40; $menu invoke {M7 · G}; $menu unpost")
        focused(ed, label, points[label])
        assert dock.net.currentText == f"A[{i}]"
    pins.dialog.hide()

    def select(shape, *, wait=True):
        path = pya.ObjectInstPath()
        path.cv_index, path.top = view.active_cellview_index, top.cell_index()
        path.layer, path.shape = shape.layer, shape
        view.object_selection = [path]
        dock.selection_changed()
        if wait:
            settle()

    port = sch._ports(top, ed.project)[sch._uid("p2[1]", "port")]
    select(port)
    assert tk("xschem get sch_path") == "." and tk(highlighted) == "A[0]", dock.status.text
    view.clear_object_selection()
    old = verify.revision(top)
    point = pya.Point(-600000, 700000)
    view.transaction("Hand-drawn M2 island with copied port text")
    metal = top.shapes(top.layout().layer(*editor.LAYERS["M2"])).insert(pya.Box(point, point).enlarged(3000))
    text = top.shapes(top.layout().layer(*editor.LABELS["M2"])).insert(
        pya.Text("A[1]", pya.Trans(point - pya.Point())))
    text.set_property(sch._ID, sch._uid("p2[0]", "port"))
    view.commit()
    settle()
    assert not ed.guard.vetoed and ed.base.probe("M2", point) == {"A[1]"}, ed.rejected
    changed = verify.revision(top)
    pins.button.click()
    assert "Select again" in dock.status.text, dock.status.text
    for shape in (text, metal):
        select(shape)
        assert tk(highlighted) == "A[0]" and "Unassigned" in dock.status.text, dock.status.text
    # Hold the next Tk tick so both actions land in one polling interval.
    # The current highlight must survive, then a fresh selection must work.
    mailbox = ed.bridge._dir / "to-xschem"
    other = sch._ports(top, ed.project)[sch._uid("p2[0]", "port")]
    select(other)
    assert tk(highlighted) == "A[1]"
    tk("after cancel ::penguin::tick")
    select(port, wait=False)
    assert mailbox.read_text() == "Tp2[1].p"
    view.clear_object_selection()
    dock.selection_changed()
    assert not mailbox.exists()
    tk("::penguin::tick")
    settle()
    assert tk(highlighted) == "A[1]"
    select(port)
    assert tk(highlighted) == "A[0]"
    select(other)
    assert tk(highlighted) == "A[1]"
    print("Probe replacement, deselection and fresh Tk delivery PASS", flush=True)
    tk("::penguin::probe_pin {p2[0]} p")
    focused(ed, "p2[0].p", points["port.A[1]"])
    dock.call(dock.show_net)
    assert not view.box().contains(point.to_dtype(ed.dbu)) and verify.revision(top) == changed
    view.clear_object_selection()
    dock.window.cm_undo()
    settle()
    assert verify.revision(top) == old
    print("Bus, array child gates, M2 label and Undo PASS", flush=True)


def check(ed, tk):
    view = ed.view
    points = {a.label: a.point for a in ed.base.anchors}
    # Connected but untagged M1, deliberately well beyond all terminal bounds.
    end = points["port.Y"] + pya.Vector(0, -250000)
    view.transaction("Extend Y")
    ed.top.shapes(ed.top.layout().find_layer(*sch._M1)).insert(pya.Path([points["port.Y"], end], 1800))
    view.commit()
    settle()
    assert ed.base.probe("M1", end + pya.Vector(0, 100)) == {"Y"}, ed.rejected
    original = verify.revision(ed.top)
    selected = "lindex [xschem selected_set] 0"
    highlighted = "lindex [xschem list_hilights all_nets] 1"
    for block, gate, drain in (("x1", "A", "MID"), ("x2", "MID", "Y")):
        path = block + "/M7"
        parent = sch._instances(ed.top, ed.project)[sch._uid(block, "block")]
        child = sch.child_project(ed.project, parent.cell.name)
        device = sch._instances(parent.cell, child)[sch._uid("M7", 0)]
        center = (parent.trans * device.bbox()).center().to_dtype(ed.dbu)
        g = points[path + ".G"].to_dtype(ed.dbu)
        d = points[path + ".D"].to_dtype(ed.dbu)

        # A native Qt mouse click should zoom Tk without recentering Qt.
        tk(f"xschem unselect_all; xschem select instance {block}; xschem descend 1; xschem unselect_all")
        assert Path(tk("xschem get schname")).resolve() == Path(ed.project["source"]).with_name("Shared.sch")
        tk("xschem zoom_box 2000 2000 2020 2020")
        assert not visible(tk, "M7", "G")
        view.max_hier_levels = 2
        view.zoom_fit()
        settle()
        before = view.box()
        click(view, g)
        item, = view.object_selection
        assert item.is_cell_inst() and [sch.instance_name(i.inst()) for i in item.each_inst()] == [block, "M7"]
        wait_for(lambda: tk(selected) == "M7", path)
        settle()
        assert visible(tk, "M7", "G") and tk("xschem get sch_path") == f".{block}."
        assert view.box() == before, ("instance echo", before, view.box())
        view.clear_object_selection()
        view.max_hier()

        tk("xschem select instance M2")
        wait_for(lambda: dock.placement.group == (block + "/M2", path), "scoped group")
        assert len(dock.focus) == 2 and not dock.placement.dialog.isVisible()
        assert view.box().contains(center) and verify.revision(ed.top) == original

        if block == "x2":
            dock.scope.currentText = parent.cell.name
            dock.buttons["Edit cell"].click()
            panel = dock.placement
            assert panel.dialog.isVisible() and panel.selection() == [0, 1], dock.status.text
            assert "x2" in panel.dialog.windowTitle and "all occurrences" in panel.dialog.windowTitle
            dock.call(panel.focus)
            settle()
            assert tk("xschem get sch_path") == ".x2." and tk("lsort [xschem selected_set]") == "M2 M7"
            before_apply = geometry(ed.top)
            arrange.place(panel.ed, [uid for uid, _ in panel.rows], x=100000, gap=30000)
            panel.reload(keep_group=True)
            for i in range(2):
                panel.units.item(i).setSelected(True)
            assert verify.revision(ed.top) != original, panel.hint.text
            assert panel.selection() == [0, 1] and "x2 · edits affect all occurrences" in panel.dialog.windowTitle
            with patch.object(ed.bridge, "_send", wraps=ed.bridge._send) as send:
                dock.call(panel.focus)
                send.assert_called_once()
                message, = send.call_args.args
                assert message.startswith("M") and sorted(message[1:].splitlines()) == ["x2/M2", "x2/M7"], message
            settle()
            assert tk("xschem get sch_path") == ".x2." and tk("lsort [xschem selected_set]") == "M2 M7"
            with patch.object(ed, "bridge", object()):
                try:
                    panel.focus()
                except ValueError as exc:
                    assert "link changed" in str(exc)
                else:
                    raise AssertionError("Show accepted a replacement bridge")
            dock.clear(dock.focus)
            dock.mark(dock.focus, panel.ed.top.bbox(), ui.BLUE)
            newer, = dock.focus
            tk("xschem unselect_all")
            wait_for(lambda: not panel.selection(), "clear shared group after Apply")
            assert "all occurrences" not in panel.dialog.windowTitle
            assert dock.focus == [newer] and not newer._destroyed()
            dock.window.cm_undo()
            settle()
            assert geometry(ed.top) == before_apply
            original = verify.revision(ed.top)  # Undo may reorder GDS instance records.
            dock.scope.currentText = ed.top.name
            dock.buttons["Edit cell"].click()
            assert dock.ed is ed and not panel.dialog.isVisible()

        # A real deselect/reselect of that same device must still be reported.
        tk("xschem unselect_all")
        settle()
        away(ed)
        tk("xschem select instance M7")
        focused(ed, path, center)
        # Return to the parent. Pins must navigate into the correct child.
        tk("xschem unselect_all; xschem go_back; xschem zoom_box 2000 2000 2020 2020")
        assert tk("xschem get sch_path") == "."
        away(ed)
        dock.call(probe.choose, dock, [path + ".G", path + ".D"])
        pins = dock.pins
        pins.search.text = path + ".G"
        assert pins.rows == [path + ".G"]
        pins.items.currentRow = 0
        pins.button.click()
        pins.dialog.hide()
        wait_for(lambda: tk("xschem get sch_path") == f".{block}." and tk(highlighted) == "A"
                 and visible(tk, "M7", "G"), "Tk gate")
        settle()
        focused(ed, path + ".G", g)
        assert dock.net.currentText == gate and tk(selected) == "M7"
        assert tk("xschem get sch_path") == f".{block}."

        away(ed)
        assert tk("set m .menubar.penguin; $m post 40 40; $m entrycget 0 -label") == "M7 · D"
        tk("$m invoke 0; $m unpost")
        focused(ed, path + ".D", d)
        settle()
        assert dock.net.currentText == drain and tk(highlighted) == "Y" and visible(tk, "M7", "D")
        assert dock.status.text == "Probe · " + path + ".D", "terminal echoed as instance"
        print(path, "G", gate, g, "D", drain, d, "instance + both terminal directions PASS", flush=True)

        # An input label and an output wire resolve according to the parent.
        for selection, net in (("instance p1", gate), ("wire 0", drain)):
            away(ed)
            tk("xschem unselect_all; xschem select " + selection)
            wait_for(lambda: dock.net.currentText == net, net)
            area = view.box().to_itype(ed.dbu)
            assert not dock.focus and dock.lines and dock.status.text == "Probe · " + net
            assert all(area.contains(a.point) for a in ed.base.anchors if a.net == net), area
            if net == "Y":
                assert area.contains(end), area
            print(block, selection, net, area, flush=True)
        tk("xschem unselect_all; xschem go_back")

    tk("xschem unselect_all; xschem select instance x2")
    wait_for(lambda: dock.status.text == "Probe · x2", "top instance")
    tk("xschem zoom_box 2000 2000 2020 2020")
    assert not visible(tk, "p7", "p")
    dock.net.currentText = "Y"
    dock.call(dock.show_net)
    wait_for(lambda: tk(highlighted) == "Y" and visible(tk, "p7", "p"), "Tk net zoom")
    settle()
    assert not tk(selected) and not dock.focus and view.box().to_itype(ed.dbu).contains(end)

    # The edit and save occur only in our copy, never in a library.
    tk("xschem unselect_all; xschem select instance x2; xschem descend 1; xschem unselect_all")
    assert Path(tk("xschem get schname")).resolve() == Path(ed.project["source"]).with_name("Shared.sch")
    tk("xschem wire 200 200 300 200")
    wait_for(lambda: ed.bridge.modified, "unsaved wire")
    tk("xschem select instance M7")
    assert tk("$m post 40 40; $m entrycget 0 -state") == "disabled"
    tk("$m unpost")
    dock.buttons["Update"].click()
    assert "unsaved" in dock.status.text and not dock.eco.dialog.isVisible()
    dock.call(dock.show_net)
    settle()
    assert tk("xschem get sch_path") == ".x2." and tk(selected) == "M7" and not dock.focus
    tk("xschem unselect_all; xschem undo; xschem save")
    wait_for(lambda: not ed.bridge.modified, "save")
    assert sch.stale(ed.project)
    away(ed)
    tk("xschem select instance M2; xschem select instance M7")
    settle()
    assert not dock.placement.group
    assert not view.box().touches(ed.top.bbox().to_dtype(ed.dbu)) and not dock.focus
    link = ed.bridge
    dock.buttons["Update"].click()
    assert dock.eco.dialog.isVisible() and not dock.eco.changes, dock.eco.hint.text
    dock.eco.button.click()
    assert ed.bridge is link and not sch.stale(ed.project) and not dock.eco.dialog.isVisible()
    assert not dock.focus
    tk("xschem unselect_all; xschem select instance M7")
    focused(ed, "x2/M7", center)
    assert verify.revision(ed.top) == original
    print("Offscreen net zoom, route isolation, dirty and stale suppression, live recovery PASS", flush=True)


def check_authority(ed, tk, root, in_flight):
    channels.place_and_route(dock)

    def verify_current():
        dock.run_verify(root)
        deadline = time.monotonic() + 90
        while dock.job and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.025)
        assert dock.report and dock.report["lvs_match"] and not dock.report["drc_count"], dock.results.text
        return dock.report

    if in_flight:
        dock.run_verify(root)
        old = dock.job.directory
    else:
        old = Path(verify_current()["directory"])
        dock.show_findings()
        assert dock.findings.dialog.isVisible()
    child = ed.bridge._child
    tk("after idle {quit_xschem}")
    assert child.wait(timeout=5) == 0
    if not in_flight:
        dock.tick()
        assert not dock.report and not dock.findings.dialog.isVisible()
    # Update can precede the next timer poll even if the saved file and
    # layout are byte-identical. Do not revive a job from the dead session.
    dock.buttons["Update"].click()
    assert dock.eco.dialog.isVisible() and not dock.eco.changes
    dock.eco.button.click()
    assert ed.bridge is None and not dock.job and not dock.report, dock.results.text
    assert Path(verify_current()["directory"]) != old
    print("Clean exit, retired", "job" if in_flight else "report", "and fresh signoff PASS", flush=True)


def check_exit(ed, tk, action):
    link = ed.bridge
    child = link._child
    original = verify.revision(ed.top), ed.revision
    if action == "kill":
        tk("xschem select instance x1; xschem select instance x2")
        wait_for(lambda: dock.placement.group == ("x1", "x2"), "selection before exit")
    tk("xschem wire -90 0 -20 0")
    wait_for(lambda: link.modified, "dirty before quit")
    dock.buttons["Xschem"].click()
    assert ed.bridge is link and link._child is child
    dock.buttons["Update"].click()
    assert "unsaved" in dock.status.text
    try:
        dock.run_verify(str(link._dir))
    except ValueError as exc:
        assert "Xschem" in str(exc), exc
    else:
        raise AssertionError("verification accepted dirty schematic")
    assert not dock.job and (verify.revision(ed.top), ed.revision) == original

    if action == "kill":
        child.kill()
        assert child.wait(timeout=5) < 0
    else:
        if action == "save":
            tk("xschem save")
            wait_for(lambda: not link.modified, "saved before quit")
        tk("after idle {quit_xschem}")
        if action == "discard":
            wait_for(lambda: tk("winfo exists .__tk__messagebox.ok") == "1", "discard dialog")
            assert "UNSAVED" in tk(".__tk__messagebox.msg cget -text")
            tk("after idle {.__tk__messagebox.ok invoke}")
        assert child.wait(timeout=5) == 0
    dock.tick()
    print(action, "modified", link.modified, "stale", sch.stale(ed.project),
          "status", dock.results.text, flush=True)
    assert not link.modified and sch.stale(ed.project) == (action == "save")
    assert "disconnected" in dock.results.text
    if action == "kill":
        dock.call(dock.placement.swap_units)
        assert "disconnected" in dock.placement.hint.text, dock.placement.hint.text
        assert (verify.revision(ed.top), ed.revision) == original
    dock.buttons["Xschem"].click()
    assert "disconnected" in dock.status.text and ed.bridge is link
    try:
        ed.fresh()
    except ValueError as exc:
        assert "disconnected" in str(exc)
    else:
        raise AssertionError("exit skipped review")
    dock.buttons["Update"].click()
    assert dock.eco.dialog.isVisible() and not dock.eco.changes, dock.status.text
    if action == "kill":
        source = Path(ed.project["source"])
        source.write_text(source.read_text() + "\n")
        dock.eco.button.click()
        assert "Reload" in dock.eco.hint.text and ed.bridge is link
        assert (verify.revision(ed.top), ed.revision) == original
        dock.eco.reload.click()
    dock.eco.button.click()
    dock.tick()
    ed.fresh()
    assert ed.bridge is None and verify.revision(ed.top) == original[0]
    print(action, "review and recovery PASS", flush=True)
def mirror(ed, tk):
    panel = dock.placement
    ids = [sch._uid(name, 0) for name in ("M1", "M2")]

    def state():
        units = sch._instances(ed.top, ed.project)
        return [(str(units[uid].trans), placement.staged(units[uid])) for uid in ids]

    def choose():
        tk("xschem unselect_all; xschem select instance M2; xschem select instance M1")
        wait_for(lambda: panel.group == ("M1", "M2"), "mirror selection")
        assert panel.dialog.isVisible() and panel.selection() == [0, 1]
        assert len(dock.focus) == 2 and [uid for uid, _ in panel.rows] == ids

    original = verify.revision(ed.top)
    # A failed extraction may leave a newer Findings marker on a dirty editor.
    ed.invalidate()
    dock.mark(dock.focus, ed.top.bbox(), ui.BLUE)
    newer, = dock.focus
    ed.pending_focus = dock._focus_context(ed)
    with patch.object(dock, "refresh"):
        (ed.bridge._dir / "to-klayout").write_text("MM1\nM2")
        dock.tick()
        assert ed.dirty and not panel.group and dock.focus == [newer]
    dock.tick()
    assert not ed.dirty and not panel.group and not panel.dialog.isVisible()
    choose()
    assert verify.revision(ed.top) == original and all(stage for _, stage in state())
    arrange.place(ed, ids[:1], x=100000, y=100000)
    before = state()
    assert [stage for _, stage in before] == [False, True]
    panel.reload(keep_group=True)
    tk("xschem unselect_all")
    settle()
    choose()
    dock.call(panel.swap_units)
    assert "Select two placed units" in panel.hint.text and state() == before, panel.hint.text
    tk("xschem unselect_all; ::penguin::update")
    # Consume the deselection before exercising layout-to-schematic Show.
    wait_for(lambda: not panel.group, "clear group")
    for i in range(2):
        panel.units.item(i).setSelected(True)
    dock.call(panel.focus)
    wait_for(lambda: tk("lsort [xschem selected_set]") == "M1 M2", "Show group")
    away(ed)
    settle()
    assert not panel.group and not ed.view.box().touches(ed.top.bbox().to_dtype(ed.dbu))
    tk("xschem unselect_all")
    settle()
    choose()
    arrange.reflect(ed, *ids, "X", 160000)
    after = state()
    dock.call(panel.swap_units)
    swapped = state()
    assert [trans for trans, _ in swapped] == [trans for trans, _ in reversed(after)], panel.hint.text
    dock.window.cm_undo()
    assert state() == after
    dock.window.cm_redo()
    assert state() == swapped and not dock.focus
    tk("xschem wire 200 200 300 200")
    wait_for(lambda: ed.bridge.modified, "unsaved mirror")
    dock.call(panel.swap_units)
    assert state() == swapped and "Save Xschem" in panel.hint.text, panel.hint.text
    print("Live mixed staged group, Show without echo, Swap and Undo/Redo PASS", flush=True)


def array(ed, tk):
    panel = dock.placement
    before = verify.revision(ed.top)
    dock.buttons["Place"].click()
    panel.units.item(0).setSelected(True)
    select = "xschem select instance M2; xschem select instance M1"
    tk(select)
    wait_for(lambda: "Kept placement" in panel.hint.text, "protect explicit row")
    assert panel.selection() == [0]
    panel.units.clearSelection()
    tk("xschem unselect_all")
    settle()
    tk(select)
    wait_for(lambda: panel.group == ("M1", "M2"), "parallel mirror selection")
    assert panel.selection() == list(range(4)) and len(dock.focus) == 4
    assert verify.revision(ed.top) == before
    print("Live parallel group and protected subset PASS", flush=True)


if __name__ == "__main__":
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    dock.window.resize(1400, 960)
    dock.window.show()
    # Clicks reach the devices inside a block. Penguin's default takes the whole block.
    pya.Application.instance().set_config("edit-top-level-selection", "false")
    with tempfile.TemporaryDirectory(prefix="penguin-array-") as folder, session(Path(folder), example="array") as pair:
        check_array(*pair)
    for in_flight in (True, False):
        with tempfile.TemporaryDirectory(prefix="penguin-authority-") as folder, session(Path(folder), quitting=True) as pair:
            check_authority(*pair, Path(folder), in_flight)
    for action in ("discard", "save", "kill"):
        with tempfile.TemporaryDirectory(prefix="penguin-quit-") as folder, session(Path(folder), quitting=True) as pair:
            check_exit(*pair, action)
    with tempfile.TemporaryDirectory(prefix="penguin-live-") as folder, session(Path(folder)) as pair:
        check(*pair)
    with tempfile.TemporaryDirectory(prefix="penguin-mirror-") as folder, session(Path(folder), "mirror") as pair:
        mirror(*pair)
    with tempfile.TemporaryDirectory(prefix="penguin-parallel-") as folder, session(Path(folder), "mirror", parallel=True) as pair:
        array(*pair)
