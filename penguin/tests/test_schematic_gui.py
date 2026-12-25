# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the native change review and editor controller. Run in penguin/run -nc -z -r."""
from pathlib import Path
import sys
import tempfile

import pya
from penguin import probe, ui, schematic as sch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples


def settle():
    for _ in range(3):
        pya.QApplication.processEvents()


def review(folder):
    dock = ui.panel
    dock.window.show()
    file = Path(examples.make(folder)["inv"])
    ed = dock.generate(file)
    original = file.read_text()
    before = sch.anchors(ed.top, ed.project)

    def click(widget):
        widget.click()
        settle()

    file.write_text(original + "\n")
    click(dock.buttons["Update"])
    dialog = dock.eco
    assert dialog.dialog.isVisible() and not dialog.changes, dock.status.text
    click(dialog.button)
    assert not dialog.dialog.isVisible() and not sch.stale(ed.project), dialog.hint.text
    assert sch.anchors(ed.top, ed.project) == before

    file.write_text(original.replace("name=M7 ", "name=M8 ").replace("10.2u", "13.6u"))
    click(dock.buttons["Update"])
    assert {c.kind for c in dialog.changes} == {"add", "remove"}
    assert dialog.options == [(("INV_X1", "M7"), "M8")]
    click(dialog.link)
    assert {c.kind for c in dialog.changes} == {"parameters", "rename"}
    click(dialog.button)
    assert "Select" in dialog.hint.text and sch.anchors(ed.top, ed.project) == before

    click(dialog.all)
    file.write_text(file.read_text() + "\n")
    click(dialog.button)
    assert "Reload" in dialog.hint.text and sch.anchors(ed.top, ed.project) == before
    click(dialog.reload)
    click(dialog.link)
    ed.bridge = sch.Bridge(ed.project)
    (ed.bridge._dir / "modified").write_text("1")
    click(dialog.all)
    click(dialog.button)
    assert "unsaved" in dialog.hint.text and sch.anchors(ed.top, ed.project) == before
    ed.bridge.close()
    ed.bridge = None
    click(dialog.reload)
    click(dialog.link)
    i = next(i for i, c in enumerate(dialog.changes) if c.kind == "rename")
    dialog.items.item(i).setSelected(True)
    click(dialog.button)
    assert ed.project.get("pending") and dialog.dialog.isVisible(), dialog.hint.text
    assert {c.kind for c in dialog.changes} == {"parameters"}
    assert sch._instances(ed.top, ed.project)["pg1:M8:0"]
    click(dialog.all)
    click(dialog.button)
    assert not dialog.dialog.isVisible() and not ed.project.get("pending"), dialog.hint.text
    assert ed.project["devices"] == sch.read(file)["devices"]
    dock.window.cm_undo()
    settle()
    dock.tick()
    assert ed.project.get("pending"), dock.status.text
    dock.window.cm_redo()
    settle()
    dock.tick()
    assert not ed.project.get("pending"), dock.status.text
    assert ed.project["devices"] == sch.read(file)["devices"]
    print("Native Xschem change review PASS", flush=True)


def cross_probe(folder):
    dock = ui.panel
    peer = dock.ed
    ed = dock.generate(Path(folder) / "InverterChain.sch")
    ed.bridge = sch.Bridge(ed.project)
    incoming = ed.bridge._dir / "to-klayout"
    panel = dock.placement
    for bad in ("Mx1/M7\nx2/M2", "Mx1\nx1", "Mx1\nunknown"):
        incoming.write_text(bad)
        dock.tick()
        assert panel.group is None and not panel.dialog.isVisible()
    incoming.write_text("Mx2\nx1")
    dock.tick()
    assert panel.selection() == [0, 1] and len(dock.focus) == 2
    assert not (ed.bridge._dir / "to-xschem").exists()
    incoming.write_text("C")
    dock.tick()
    assert not panel.selection() and not dock.focus
    panel.dialog.hide()
    dock.call(probe.choose, dock, ["x1/M7.G", "x2/M7.G"])
    dialog = dock.pins
    assert len(dialog.rows) == 2
    dialog.search.text = "x1/M7.G"
    assert dialog.rows == ["x1/M7.G"]
    dialog.items.currentRow = 0
    dialog.button.click()
    assert len(dock.focus) == 1 and dock.net.currentText == "A"
    message = ed.bridge._dir / "to-xschem"
    assert message.read_text() == "Tx1/M7.G"
    path = pya.ObjectInstPath()
    path.cv_index = ed.view.active_cellview_index
    path.top = ed.top.cell_index()
    child = sch._instances(ed.top, ed.project)["pg1:x2:block"]
    device = sch._instances(child.cell, sch.child_project(ed.project, "INV_X1"))["pg1:M2:0"]
    for inst in (child, device):
        path.append_path(pya.InstElement.new_i(inst))
    ed.view.object_selection = [path]
    # KLayout's Python setter does not emit its native selection signal.
    dock.selection_changed()
    assert message.read_text() == "Ix2/M2"
    message.unlink()
    peer.selection_callback()
    assert not message.exists(), "inactive view echoed active selection"
    # A newer unbound text supersedes a queued linked probe.
    ed.bridge.highlight_terminal("x2/M2.G")
    view = ed.view
    layer = ed.top.layout().layer(*ed.base.tech.labels["M2"])
    view.transaction("Unlinked M2 label")
    metal = ed.top.layout().layer(*ed.base.tech.layers["M2"])
    ed.top.shapes(metal).insert(pya.Box(-93000, -93000, -87000, -87000))
    shape = ed.top.shapes(layer).insert(pya.Text("Y", pya.Trans(-90000, -90000)))
    view.commit()
    assert not ed.guard.vetoed, ed.rejected
    dock.tick()
    raw = pya.ObjectInstPath()
    raw.cv_index, raw.top = view.active_cellview_index, ed.top.cell_index()
    raw.layer, raw.shape = layer, shape
    view.object_selection = [raw]
    dock.selection_changed()
    assert not message.exists() and "Unassigned" in dock.status.text, dock.status.text
    view.clear_object_selection()
    dock.window.cm_undo()
    dock.tick()
    (ed.bridge._dir / "to-klayout").write_text("Tx2/M2.G")
    dock.tick()
    assert dock.net.currentText == "MID"
    assert len(dock.focus) == 1
    # Exercise the real selection signal with a mouse click on the pad.
    dialog.dialog.hide()
    ed.view.clear_object_selection()
    app, qt = pya.QApplication, pya.Qt
    point = next(a.point for a in ed.base.anchors if a.label == "port.VDD") + pya.Vector(-500, -500)
    ed.view.zoom_box(pya.Box(point, point).enlarged(6000).to_dtype(ed.dbu))
    settle()
    canvas = next(v for v in app.allWidgets() if v.isVisible() and v.objectName == "canvas")
    pixel = ed.view.viewport_trans() * point.to_dtype(ed.dbu)
    scale = ed.view.viewport_width() / canvas.width
    pos = pya.QPointF(round(pixel.x / scale), canvas.height - 1 - round(pixel.y / scale))
    for event, button, state in ((pya.QEvent.MouseMove, qt.NoButton, qt.NoButton),
                                 (pya.QEvent.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                                 (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)):
        app.sendEvent(canvas, pya.QMouseEvent(event, pos, button, state, qt.NoModifier))
        settle()
    assert message.read_text() == "Tp1.p", (message.read_text(), dock.status.text)
    print("Native Xschem terminal probe PASS", flush=True)


def probe_after_update(folder):
    """An ECO can change a child occurrence's net without changing its pin ID."""
    dock = ui.panel
    source = Path(folder) / "InverterChain.sch"
    ed = dock.generate(source)
    ed.bridge = sch.Bridge(ed.project)
    outgoing = ed.bridge._dir / "to-xschem"
    incoming = ed.bridge._dir / "to-klayout"
    dock.call(probe.choose, dock, ["x2/M2.G", "x1/M2.G"])
    pins = dock.pins
    pins.search.text = "x2/M2.G"
    assert pins.rows == ["x2/M2.G"] and "MID" in pins.items.item(0).text
    pins.items.currentRow = 0
    source.write_text(source.read_text().replace("name=p6 lab=MID", "name=p6 lab=A"))
    assert sch.stale(ed.project)

    dock.buttons["Update"].click()
    review = dock.eco
    assert len(review.changes) == 1 and review.changes[0].pin == "A"
    review.all.click()
    review.button.click()
    settle()
    assert not review.dialog.isVisible(), review.hint.text
    assert next(a.net for a in ed.base.anchors if a.label == "x2/M2.G") == "A"
    pins.button.click()
    assert "Select again" in dock.status.text and not outgoing.exists(), dock.status.text

    dock.call(probe.choose, dock, ["x2/M2.G", "x1/M2.G"])
    pins.search.text = "x2/M2.G"
    assert pins.rows == ["x2/M2.G"] and "MID" not in pins.items.item(0).text
    pins.items.currentRow = 0
    pins.button.click()
    assert outgoing.read_text() == "Tx2/M2.G" and dock.net.currentText == "A"
    outgoing.unlink()
    pins.dialog.hide()
    dock.window.cm_undo()
    settle()
    dock.tick()
    assert sch.stale(ed.project)
    incoming.write_text("NMID")
    assert ed.bridge.poll() is None
    ed.bridge.highlight_terminal("x2/M2.G")
    assert not outgoing.exists()
    dock.window.cm_redo()
    settle()
    dock.tick()
    assert not sch.stale(ed.project)
    assert ed.bridge.poll() is None
    incoming.write_text("Nx2/A")
    assert ed.bridge.poll() == "A"
    print("Native stale probe rejection and redo PASS", flush=True)


with tempfile.TemporaryDirectory(prefix="penguin-eco-gui-") as work:
    review(work)
    cross_probe(work)
    probe_after_update(work)
