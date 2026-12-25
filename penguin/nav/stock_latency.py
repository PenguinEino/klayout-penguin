# SPDX-License-Identifier: GPL-3.0-or-later
"""Stock Qt editor input to canvas paint, run only via stock_latency.sh."""
import csv
import hashlib
import math
import os
from pathlib import Path
import time

import pya
from penguin import editor, schematic, stock_preview, ui, verify

if not __debug__:
    raise RuntimeError("Canvas checks require Python assertions")

app, qt, event = pya.QApplication, pya.Qt, pya.QEvent
P, B, R = pya.Point, pya.Box, pya.Region
window = pya.MainWindow.instance()
panel = ui.panel
hooks = stock_preview.hooks
clock = time.monotonic_ns
output = Path(os.environ["STOCK_OUT"])
case = os.environ["STOCK_CASE"]
rounds = int(os.environ.get("STOCK_ROUNDS", 20))
bank = int(os.environ.get("STOCK_INSTANCES", 16))
smart = int(os.environ.get("STOCK_SMART", 0))
corrections = int(os.environ.get("STOCK_CORRECTIONS", 0))
assert smart in (0, 1) and corrections in (0, 1)
assert not corrections or smart
assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
assert rounds > 0 and bank >= 2


def settle():
    for _ in range(4):
        app.processEvents()


class Dispatch(pya.QObject):
    paints = inputs = 0
    entered = 0

    def eventFilter(self, obj, ev):
        kind = ev.type()
        if kind == event.Paint:
            self.paints += 1
            self.entered = clock()
        elif kind in (event.MouseButtonPress, event.MouseButtonRelease, event.MouseButtonDblClick, event.MouseMove):
            self.inputs += 1
        return False


def fixture():
    global top, view, canvas, ed, dpr, tx
    window.resize(1400, 960)
    window.show()
    window.synchronous = True
    cv = window.create_layout("TR-1um", 1)
    view = window.current_view()
    ly = cv.layout()
    root = Path(os.environ["PDK_ROOT"]) / "TR-1um"
    if case == "inverter":
        source = root / editor.PROCESS.demo_schematic
        project = schematic.read(source)
        top = ly.create_cell(project["cell"])
        schematic.apply(top, project)
        assert {"A", "Y"} <= set(schematic.nets(project)), schematic.nets(project)
    else:
        project = None
        source = root / "STDLIB/LogicCells/gds/DFFS.gds"
        ly.read(str(source))
        child = ly.cell("DFFS")
        row = ly.create_cell("ROW")
        row.insert(pya.CellInstArray(child.cell_index(), pya.Trans(), pya.Vector(120000, 0), pya.Vector(), 2, 1))
        top = ly.create_cell("BANK")
        assert bank % 2 == 0
        for index in range(bank // 2):
            top.insert(pya.CellInstArray(row.cell_index(), pya.Trans(0, bool(index % 2), 0, 160000 * index)))
    cv.cell = top
    assert ly.dbu == 0.001
    # Test tracks beside the design. The upper pair includes an untagged
    # extension that derives its ownership solely from contact with A.
    tx = math.floor(top.bbox().left * ly.dbu) - 25
    for y in (0, 7000):
        for net, x in (("A", -12000), ("Y", 12000)):
            cx = x + tx * 1000
            editor.put(top, net, {"M1": R(B(cx - 3000, y - 2000, cx + 3000, y + 2000))})
    top.shapes(ly.layer(*editor.LAYERS["M1"])).insert(B(tx * 1000 - 9000, 6000, tx * 1000 - 3000, 8000))
    ed = panel.add_editor(view, top, project)
    # Direct shorts must be rejected even when automatic corrections are on.
    if smart:
        assert panel.snap.checked, "Smart snap is not the profile default"
    else:
        panel.snap.checked = False
    panel.mode.currentText = "Enforce"
    assert ed.protect and ed.mode == "Enforce"
    # The 0.1 µm spacing controls require two independently rounded mouse
    # coordinates for a drag. Keep one logical pixel below half a grid step.
    view.zoom_box(pya.DBox(tx - 19, -12, tx + 19, 12) if corrections else
                  pya.DBox(tx - 21, -16, tx + 65, 35))
    node = view.begin_layers()
    while not node.at_end():
        item = node.current()
        if (item.source_layer, item.source_datatype) == editor.LAYERS["M1"]:
            view.current_layer = node
            break
        node.next()
    assert not node.at_end()
    for key, value in (("edit-grid", "0.1" if corrections else "0.5"), ("edit-snap-to-objects", "false"),
                       ("combine-mode", "add"), ("edit-path-width", "2")):
        view.set_config(key, value)
    if corrections:
        view.set_config("edit-path-ext-type", "flush")
        view.set_config("edit-connect-angle-mode", "any")
    settle()
    canvas, = (w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
    canvas.setFocus()
    settle()
    dpr = view.viewport_width() / canvas.width
    assert dpr == float(os.environ["QT_SCALE_FACTOR"]) and window.synchronous
    count = sum(1 for layer in ly.layer_indices() for _ in top.begin_shapes_rec(layer).each())
    print(f"source={source.relative_to(root)} sha256={verify.digest(source)}", flush=True)
    print(f"{case} cell={top.name} shapes={count} levels={top.hierarchy_levels()} dbu={ly.dbu} "
          f"smart={smart} corrections={corrections} canvas={canvas.width}x{canvas.height} dpr={dpr} edit_origin_um=({tx},0) box_um={view.box()} "
          f"gds_sha256={verify.revision(top)}", flush=True)


def state():
    # Undo may change the order of GDS records. Preserve shape multiplicity,
    # physical layers, hierarchy, transforms and net properties.
    ly = top.layout()
    cells = []
    for cell in ly.each_cell():
        shapes = sorted((layer, str(shape), editor.tag(shape, editor.NET)) for layer in ly.layer_indices()
                        for shape in cell.shapes(layer).each())
        cells.append((cell.name, sorted(str(inst) for inst in cell.each_inst()), shapes))
    return hashlib.sha256(repr(sorted(cells)).encode()).hexdigest()


def mouse(x, y, kind):
    pixel = view.viewport_trans() * pya.DPoint(x + tx, y)
    pos = pya.QPointF(round(pixel.x / dpr), canvas.height - 1 - round(pixel.y / dpr))
    assert 0 <= pos.x < canvas.width and 0 <= pos.y < canvas.height
    button = qt.NoButton if kind == event.MouseMove else qt.LeftButton
    buttons = qt.NoButton if kind in (event.MouseMove, event.MouseButtonRelease) else qt.LeftButton
    return pya.QMouseEvent(kind, pos, button, buttons, qt.NoModifier)


def click(x, y):
    for kind in (event.MouseMove, event.MouseButtonPress, event.MouseButtonRelease):
        app.sendEvent(canvas, mouse(x, y, kind))
        settle()


def prepare(mode, bare, x):
    y = 7 if bare else 0
    if mode == "move":
        view.switch_mode("select")
        settle()
        click(-6 if bare else -12, y)
        selected, = view.object_selection
        assert editor.tag(selected.shape, editor.NET) == ("" if bare else "A")
    view.switch_mode(mode)
    settle()
    assert view.mode_name() == mode
    if mode == "move":
        click(-6 if bare else -12, y)
    elif mode == "partial":
        click(-3 if bare else -9, y)
    elif mode == "polygon":
        click(-10, -1)
        click(-10, 1)
        click(7.6 if corrections else x, 1)
    else:
        click(-10, -1 if mode == "box" else 0)
    settle()


def measure(events, *, paste=False):
    # The filter observes paint entry. Only after Qt returns from sending
    # the event or from the enclosing event dispatch has painting completed.
    # Never synthesize a paint, call repaint()/grab(), or time an idle loop
    # without observing a new canvas paint.
    delivered, previous = dispatch.inputs, hooks.message
    spent = time.process_time_ns()
    begin = clock()
    for e in events:
        app.sendEvent(canvas, e)
    sent = clock()
    assert dispatch.inputs - delivered == len(events), (dispatch.inputs, delivered, len(events))
    # Only accept a fresh dispatch of the canvas after the matching live
    # feedback or terminal callback. An earlier paint does not qualify.
    if len(events) == 1:
        active = hooks._paste_ed if paste else hooks.ed
        assert active is ed and hooks.message is not previous and hooks.message
    else:
        assert hooks.ed is None and not view.is_transacting()
    old = dispatch.paints
    while dispatch.paints == old:
        app.processEvents()
        if clock() - begin > 2_000_000_000:
            raise RuntimeError(f"No canvas paint {view.mode_name()} {panel.status.text}")
    end = clock()
    # The time of all threads. Waiting for a core on a busy Mac does not count.
    spent = time.process_time_ns() - spent
    assert begin <= sent <= dispatch.entered <= end
    return begin, sent, dispatch.entered, end, dispatch.paints - old, spent


def run(mode, candidate, i):
    bad = candidate == "short"
    bare = mode in ("move", "partial") and not corrections and bool(i % 2)
    y = 7 if bare else 0
    if corrections:
        # Right edge x=7.6 exactly satisfies M1.S1 against Y starting at
        # x=9.0. Move drags the center of a 6 µm wide box. Compare the
        # requested 7.7 edge with a direct click on the legal boundary.
        x = (7.7 if candidate == "spacing" else 7.6) - (3 if mode == "move" else 0)
        y = {"box": 1, "polygon": -1}.get(mode, 0)
    elif mode == "move":
        x = 10 + (i % 5) * 0.5 if bad else (-6.5 if bare else -12.5) - (i % 4) * 0.5
    else:
        x = 10 + (i % 5) * 0.5 if bad else (i % 5) * 0.5
        y += {"box": 1, "polygon": -1}.get(mode, 0)
    prepare(mode, bare, x)
    before = verify.revision(top)
    hover = measure([mouse(x, y, event.MouseMove)])
    status = panel.status.text
    assert hooks.ed is ed and hooks.message == status, (mode, status)
    assert "unavailable" not in status and "at commit only" not in status, status
    if bad:
        assert hooks.faults and hooks.faults[0].rule == "SHORT", status
        # Red marks appear only after a click since #315, so only the check itself is asked.
        assert hooks.faults[0].nets == ("A", "Y"), status
    else:
        assert not hooks.faults and not hooks.markers and "pending commit" in status, status
    if corrections:
        assert ("snapped" in status) == (candidate == "spacing"), (mode, candidate, status)
    assert verify.revision(top) == before and state() == initial, "Hover changed the layout"
    settle()
    # Click the already measured location. Path and Polygon use a double
    # click to end the path. Only measure the terminal click that commits.
    final = event.MouseButtonPress
    if mode in ("path", "polygon") and not bad:  # A click into a short is refused at once.
        for kind in (event.MouseButtonPress, event.MouseButtonRelease):
            app.sendEvent(canvas, mouse(x, y, kind))
            settle()
        final = event.MouseButtonDblClick
        assert verify.revision(top) == before and hooks.ed is ed
    commit = measure([mouse(x, y, final), mouse(x, y, event.MouseButtonRelease)])
    after = state()
    assert hooks.ed is None and not view.is_transacting(), (mode, panel.status.text)
    assert bool(ed.guard.vetoed) == bad and (after == initial) == bad, (mode, ed.rejected, status)
    if corrections:
        left = {"move": 1600, "partial": -15000}.get(mode, -10000)
        half = 2000 if mode in ("move", "partial") else 1000
        expected = B(tx * 1000 + left, -half, tx * 1000 + 7600, half)
        shapes = top.shapes(top.layout().find_layer(*editor.LAYERS["M1"]))
        assert any(s.polygon == pya.Polygon(expected) for s in shapes.each()), (mode, status, expected)
        assert ed.base.probe("M1", expected.center()) == {"A"}
    elif not bad:
        assert ed.base.probe("M1", P(round((tx + x) * 1000), y * 1000)) == {"A"}, (mode, status)
    for action, timing in (("preview", hover), ("commit", commit)):
        writer.writerow([mode, "manual" if bare else "tagged", candidate, i,
                         x, y, action, *timing, status, after])
    log.flush()
    panel.tick()
    view.cancel()
    window.cm_unselect_all()
    if not bad:
        window.cm_undo()
    settle()
    panel.tick()
    settle()
    assert state() == initial


# stock_rollback.py also invokes this script with runpy.run_path.
if __name__ in ("__main__", "<run_path>"):
    assert case in ("inverter", "bank")
    fixture()
    initial = state()
    print("state_sha256=" + initial, flush=True)
    dispatch = Dispatch()
    canvas.installEventFilter(dispatch)
    try:
        with output.open("x") as log:
            writer = csv.writer(log, lineterminator="\n")
            writer.writerow(["tool", "source", "candidate", "iteration", "x_um", "y_um", "action",
                             "input_ns", "sent_ns", "paint_enter_ns", "dispatch_return_ns", "paints", "cpu_ns",
                             "preview_status", "post_commit_sha256"])
            for tool in ("box", "path", "polygon", "move", "partial"):
                for i in range(rounds):
                    for candidate in (("spacing", "boundary") if corrections else ("short", "legal")):
                        run(tool, candidate, i)
    finally:
        canvas.removeEventFilter(dispatch)
