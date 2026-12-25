# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic dock input and fresh-process official verification for Edit cell."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import pya
from penguin import child_context, editor, occurrences, schematic, streams, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import draw
import examples
from penguin import ui

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region


def enter(dock, name):
    dock.scope.currentText = name
    dock.buttons["Edit cell"].click()
    assert dock.ed.top.name == name, dock.status.text
    return dock.ed


def select(context, name):
    context.choice.currentIndex = next(i for i, item in enumerate(context.items)
                                       if item.path.endswith("/" + name))
    return context.current()


def mirrored(dock, source):
    parent = dock.generate(source)
    instances = schematic._instances(parent.top, parent.project)
    second = instances["pg1:x2:block"]
    second.trans = T(1, True, 500000, 500000)
    trans = second.trans
    parent.refresh()
    a, b = P(40000, 0), P(50000, 3000)
    draw.box(parent, "Y", "M1", trans * a, trans * b)
    original = verify.revision(parent.top)
    child = enter(dock, second.cell.name)
    context = dock.context
    item = select(context, "x2")
    dock.net.currentText = "A"
    assert "Shared ×2" in context.info.text and "Child A → Parent MID" in context.info.text
    assert "InverterChain/x2" in context.choice.currentText and item.transform.is_mirror()
    assert "Mirror · 90°" in context.choice.currentText, context.choice.currentText
    polygons = list(child_context.backdrop(parent.top, item))
    assert len(polygons) == len(context.markers) and any(p.bbox() == B(a, b) for p in polygons)
    assert not child.base.has_conductor("M1", B(a, b).center())
    faults = occurrences.check(child, {"M1": R(B(a, b))}, True, "A")
    assert any("/x2" in f.message and "MID" in f.message and "Y" in f.message for f in faults), faults
    # Bypass the preview to exercise the independent parent commit guard.
    try:
        with child.change("guard control"):
            editor.put(child.top, "A", {"M1": R(B(a, b))})
    except ValueError as exc:
        assert "Short" in str(exc) and "MID" in str(exc) and "Y" in str(exc), exc
    else:
        raise AssertionError("Parent accepted a short at commit")
    assert verify.revision(parent.top) == original
    enter(dock, parent.top.name)
    assert not context.markers and not context.items
    print("Mirrored parent-only veto from other caller, marker and retry PASS")


def direct_child(dock, source):
    parent = dock.generate(source)
    instances = schematic._instances(parent.top, parent.project)
    first, second = (instances[f"pg1:x{i}:block"] for i in (1, 2))
    first.trans = T(1, True, 500000, 500000)
    second.trans = T(1, True, 500000, 1000000)
    parent.refresh()
    original = verify.revision(parent.top)
    child = enter(dock, first.cell.name)
    adds = child.base.via(P(2000, 202000))
    adds["M2"] += R(B(0, 200000, 503000, 204000))
    assert not child.base.check("A", adds)
    parent.view.transaction("direct commit while editing a child")
    editor.put(child.top, "A", adds)
    parent.view.commit()
    site = B(500000, 200000, 503000, 204000)
    assert parent.guard.vetoed and parent.last_fault.box == first.trans * site, parent.rejected
    assert parent.last_fault.layer == "M2" and "x1 ↔ InverterChain/x2" in parent.rejected
    assert verify.revision(parent.top) == original
    dock.tick()
    assert dock.ed is child and len(dock.focus) == 1, dock.status.text
    assert "M2 (501.5, 202) µm" in dock.status.text, dock.status.text
    print("Child display PASS", dock.status.text, flush=True)
    enter(dock, parent.top.name)
    assert not dock.focus


def overlap():
    layout = pya.Layout()
    root, row, unit = [layout.create_cell(k) for k in ("TOP", "ROW", "UNIT")]
    root.insert(pya.CellInstArray(row.cell_index(), T(1, True, 40000, 50000)))
    row.insert(pya.CellInstArray(unit.cell_index(), T(), pya.Vector(10000, 0), pya.Vector(), 2, 1))
    parent = SimpleNamespace(top=root, project={}, dirty=False)
    ed = SimpleNamespace(parent=parent, top=unit, project=None)
    metal = unit.shapes(layout.layer(*editor.LAYERS["M1"]))
    metal.insert(B(0, 0, 13000, 2000))
    first, second = child_context.placements(ed)
    assert [p.bbox() for p in child_context.backdrop(root, second)] == [B(-10000, 0, 3000, 2000)]
    metal.clear()
    parent.project = None
    parent.base = editor.snapshot(root, None)
    ed.base = editor.snapshot(unit, None)
    faults = occurrences.check(ed, {"M1": R(B(0, 0, 13000, 2000))}, True, "A")
    short = next(f for f in faults if f.rule == "SHORT")
    assert first.path in short.message and second.path in short.message, short
    assert B(10000, 0, 13000, 2000).contains(short.box.center()), short.box
    assert not occurrences.check(ed, {"M1": R(B(0, 0, 8000, 2000))}, True, "A")
    # Both candidate bounds contain the obstacle. Only member 1's actual
    # lower strip touches it, so member 0 must not appear in the diagnosis.
    strips = {"M1": R(B(0, 0, 5000, 2000)) + R(B(12000, 10000, 17000, 12000))}
    assert not occurrences.check(ed, strips, True, "A")
    obstacle = B(1000, 0, 4000, 2000)
    editor.put(root, "Y", {"M1": R(second.transform * obstacle)})
    parent.base = editor.snapshot(root, None)
    original = verify.revision(root)
    assert not ed.base.check("A", strips)
    fault = next(f for f in occurrences.check(ed, strips, True, "A") if f.rule == "SHORT")
    assert second.path in fault.message and first.path not in fault.message, fault
    assert obstacle.enlarged(1).contains(fault.box.center()), fault.box
    assert unit.is_empty() and verify.revision(root) == original
    print("Overlapping array, active subtree excluded, joint and single-caller contacts PASS")


def partial(dock, child, parent, start, net, folder):
    from penguin import stock_preview
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_stock_gui as gui

    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    gui.results = folder
    gui.StockGui.setUpClass()
    case = gui.StockGui()
    view = case.view = child.view
    view.zoom_box(pya.DBox(-26, 38, 10, 62))
    view.set_config("edit-grid", "0.1")
    view.set_config("edit-snap-to-objects", "false")
    dock.snap.checked = True
    gui.settle()
    case.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
    case.canvas.setFocus()
    case.mode("partial")
    before = verify.revision(parent.top)
    y = start.y * child.dbu
    case.mouse(start.x * child.dbu, y)
    hooks = stock_preview.hooks
    previous = None
    for place, dy in (("x2", 0), ("x1", 0.2)):
        select(dock.context, place)
        case.mouse(-10.1, y + dy, click=False)
        status = dock.status.text
        print(place, status, flush=True)
        assert dock.context.markers and hooks.guides and not hooks.faults, status
        # The snap avoided the violation at the other placement, so it is not told.
        assert "Shared Δx" in status and "M2.S1" not in status, status
        poly, = hooks.move.final[2].values()
        assert poly.bbox().left == -10000, poly
        if previous:
            assert (status, poly) == previous
        previous = status, poly
        assert verify.revision(parent.top) == before
    case.mouse(-10.1, y + 0.2)
    after = verify.revision(parent.top)
    assert after != before and not parent.guard.vetoed
    probe = P(-9900, start.y)

    def check(present):
        local = editor.snapshot(child.top, child.project)
        full = editor.snapshot(parent.top, parent.project)
        assert not local.report(True) and not full.report(True)
        assert local.probe("M2", probe) == ({net} if present else set())
        assert len(dock.context.items) == 2
        for place in dock.context.items:
            expected = {place.parent_net(net)} if present else set()
            assert full.probe("M2", place.transform * probe) == expected
        if present:
            index = child.top.layout().find_layer(*editor.LAYERS["M2"])
            assert any(s.polygon == poly for s in child.top.shapes(index).each())

    check(True)
    case.command("cm_undo")
    assert verify.revision(parent.top) == before
    check(False)
    case.command("cm_redo")
    assert verify.revision(parent.top) == after
    check(True)
    print("Native Partial nearest shared edge and both extractions, Undo/Redo PASS", flush=True)


def routed(dock, source, folder):
    parent = dock.generate(source)
    second = schematic._instances(parent.top, parent.project)["pg1:x2:block"]
    second.trans = T(2, True, 0, 0)
    parent.refresh()
    channels.place_and_route(dock)
    # Extend the mirrored caller's GND bar into the free margin, leaving
    # a vertical parent-only stop for the child's A stub.
    for box in (B(-16000, 54000, 15000, 57400), B(-16000, 48000, -12000, 57400)):
        placed = second.trans * box
        draw.box(parent, "GND", "M2", placed.p1, placed.p2)
    original = verify.revision(parent.top)
    child = enter(dock, second.cell.name)
    item = select(dock.context, "x2")
    assert item.transform.is_mirror()
    box = min((p.bbox() for p in child.base.layers["M2"].each_merged()), key=lambda b: b.left)
    a = P(box.left + 1000, box.center().y)
    b = P(box.left - 4000, a.y)
    name, = child.base.probe("M2", a)
    dock.net.currentText = name
    draw.wire(child, name, "M2", [a, b], 3000)
    edited = verify.revision(parent.top)
    assert edited != original and dock.context.current().path == item.path

    def check(present):
        local = editor.snapshot(child.top, child.project)
        full = editor.snapshot(parent.top, parent.project)
        assert not local.report(True) and not full.report(True)
        assert local.probe("M2", b) == ({name} if present else set())
        assert len(dock.context.items) == 2
        for place in dock.context.items:
            expected = {place.parent_net(name)} if present else set()
            assert full.probe("M2", place.transform * b) == expected

    check(True)
    dock.window.cm_undo()
    dock.tick()
    assert verify.revision(parent.top) == original
    check(False)
    dock.window.cm_redo()
    dock.tick()
    assert verify.revision(parent.top) == edited
    check(True)
    partial(dock, child, parent, b, name, folder)
    enter(dock, parent.top.name)
    streams.export(parent, folder / "chain.gds")
    print("Shared legal M2 route, extraction, Undo/Redo PASS", flush=True)
    subprocess.run(["klayout", "-e", "-nc", "-z", "-r", str(Path(__file__).resolve())],
                   env=dict(os.environ, PENGUIN_CONTEXT_REOPEN=str(folder)), check=True, timeout=180)
    assert (folder / "verified").is_file()


def reopen(folder):
    layout = pya.Layout()
    path = folder / "chain.gds"
    layout.read(str(path))
    top = layout.top_cell()
    project = schematic.load(streams.sidecar(path), top)
    assert not editor.snapshot(top, project).report(True)
    result = verify.run(top, project, folder / "official")
    assert result["drc_count"] == 0 and result["lvs_match"] and not result.get("port_error"), result
    print("Restart DRC 0, strict LVS PASS", result["layout_sha256"], flush=True)
    (folder / "verified").touch()


if "PENGUIN_CONTEXT_REOPEN" in os.environ:
    reopen(Path(os.environ["PENGUIN_CONTEXT_REOPEN"]))
else:
    from penguin import ui
    folder = Path(tempfile.mkdtemp(prefix="context-", dir=os.environ.get("PENGUIN_RESULTS")))
    print("Evidence in", folder, flush=True)
    source = examples.make(folder)["hierarchy"]
    # These checks read the aids that are off by default.
    ui.panel.details.checked = True
    direct_child(ui.panel, source)
    mirrored(ui.panel, source)
    overlap()
    routed(ui.panel, source, folder)
