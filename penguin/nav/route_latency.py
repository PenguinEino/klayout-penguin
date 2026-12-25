# SPDX-License-Identifier: GPL-3.0-or-later
"""Walk around in the stock Path through the actual Qt canvas. See route_latency.sh."""
import csv
import math
import os
from pathlib import Path
from time import monotonic_ns as clock

import pya
from penguin import editor, router, schematic, stock_preview, ui, verify

app, qt, event = pya.QApplication, pya.Qt, pya.QEvent
B, R = pya.Box, pya.Region
panel = ui.panel
window = panel.window
case = os.environ["ROUTE_CASE"]
hooks = stock_preview.hooks
bank = 16
assert case in ("inverter", "bank") and os.environ["QT_QPA_PLATFORM"] == "offscreen"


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
    # A separate M1 corridor beside the PDK design keeps the two Ls reproducible.
    tx = math.floor(top.bbox().left * ly.dbu) - 29

    def metal(net, box):
        editor.put(top, net, {"M1": R(box.moved(tx * 1000, 0))})

    metal("A", B(-20000, -2000, -16000, 2000))
    metal("Y", B(-1000, -5000, 1000, 5000))
    ring = R(B(10000, -8000, 24000, 8000)) - R(B(12000, -6000, 22000, 6000))
    editor.put(top, "Y", {"M1": ring.moved(tx * 1000, 0)})
    ed = panel.add_editor(view, top, project)
    panel.snap.checked = False
    panel.detour.checked = True
    panel.mode.currentText = "Enforce"
    assert ed.protect and ed.mode == "Enforce"
    for key, value in (("edit-grid", "0.1"), ("edit-snap-to-objects", "false"), ("edit-path-width", "2"),
                       ("combine-mode", "add"), ("edit-path-ext-type", "flush"),
                       ("edit-connect-angle-mode", "any")):
        view.set_config(key, value)
    it = view.begin_layers()
    while (it.current().source_layer, it.current().source_datatype) != editor.LAYERS["M1"]:
        it.next()
    view.current_layer = it
    view.switch_mode("path")
    view.zoom_box(pya.DBox(tx - 22, -13, tx + 26, 13))
    settle()
    canvas, = (w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
    canvas.setFocus()
    settle()
    dpr = view.viewport_width() / canvas.width
    assert dpr == float(os.environ["QT_SCALE_FACTOR"]) and window.synchronous
    count = sum(1 for layer in ly.layer_indices() for _ in top.begin_shapes_rec(layer).each())
    print(f"source={source.relative_to(root)} sha256={verify.digest(source)}", flush=True)
    print(f"{case} cell={top.name} shapes={count} levels={top.hierarchy_levels()} dbu={ly.dbu} "
          f"tool=Path snap=off walk=on canvas={canvas.width}x{canvas.height} dpr={dpr} edit_origin_um=({tx},0) box_um={view.box()} "
          f"gds_sha256={verify.revision(top)}", flush=True)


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


# Observe the real search without changing the graph, checks or fallback.
pop, route = router.heappop, router.route
pops = expanded = 0
neighbors = router._neighbors
legs, outcomes = [], []


def count_expansions(*args):
    global expanded
    expanded += 1
    return neighbors(*args)


def count_pop(queue):
    global pops
    pops += 1
    return pop(queue)


def trace_route(*args):
    leg = route(*args)
    legs.append(leg)
    return leg


def trace_show(faults, summary, *args, **kwargs):
    show(faults, summary, *args, **kwargs)
    outcomes.append((bool(faults), [v.rule for v in hooks.faults]))


class Spy(pya.EditorHooks):
    drawn = ()

    def path_route(self, path, view_trans):
        return pya.Path()

    def create_shape(self, shape, view_trans):
        self.drawn = list(shape.path.each_point()) if shape.is_path() else []


def cursor():
    return spy.drawn[-1]


def measure(kind, x, y):
    global pops, expanded
    move = mouse(x, y, event.MouseMove)
    pops = expanded = 0
    legs.clear()
    outcomes.clear()
    inputs = dispatch.inputs
    start = clock()
    app.sendEvent(canvas, move)
    sent = clock()
    if kind == "straight" and not legs:
        legs.append(spy.drawn[-2:])  # A clear segment never asks the router.
    assert len(legs) == len(outcomes) == 1, (legs, outcomes, panel.status.text)
    old = dispatch.paints
    while dispatch.paints == old:
        app.processEvents()
        if clock() - start > 2_000_000_000:
            raise RuntimeError(f"No paint after {kind}: {panel.status.text}")
    end = clock()
    assert dispatch.inputs == inputs + 1 and start <= sent <= dispatch.entered <= end
    leg, = legs
    (blocked, rules), = outcomes
    assert (expanded > 0) == (kind != "straight"), (kind, pops, leg)
    assert blocked == (kind == "enclosed"), (kind, outcomes, panel.status.text)
    if blocked:
        assert not leg and "SHORT" in rules
    else:
        assert not rules and leg[0] == points[-1] and leg[-1] == cursor()
        if kind == "straight":
            assert len(leg) == 2 and not pops
        else:
            assert len(leg) >= 4 and pops
    assert (cursor().y == points[-1].y) == (kind in ("straight", "wall"))
    assert not ed.dirty
    return [x, y, str(cursor()), expanded, pops, " ".join(map(str, leg)), blocked, str(rules),
            start, sent, dispatch.entered, end, dispatch.paints - old]


fixture()
dispatch = Dispatch()
canvas.installEventFilter(dispatch)
router._neighbors = count_expansions
router.heappop, router.route = count_pop, trace_route
show = hooks._show
hooks._show = trace_show
spy = Spy()
spy.register("penguin.route-latency")
click(-18, 0)
click(-12, 0)
points = [pya.Point(tx * 1000 + x, 0) for x in (-18000, -12000)]
before = verify.revision(top)
with open(os.environ["ROUTE_OUT"], "x") as stream:
    log = csv.writer(stream, lineterminator="\n")
    log.writerow(["round", "sample", "case", "x_um", "y_um", "cursor_dbu", "expanded", "pops", "leg", "blocked",
                  "rules", "input_ns", "sent_ns", "paint_enter_ns", "dispatch_return_ns", "paints"])
    for i in range(int(os.environ["ROUTE_ROUNDS"])):
        for j in range(8):
            dx = j * 0.2
            for kind, x, y in (("straight", -7 + dx, 0), ("wall", 4 + dx, 0),
                               ("both_L", 4 + dx, 2), ("enclosed", 16 + dx, 1)):
                log.writerow([i, j, kind] + measure(kind, x, y))
        stream.flush()
assert verify.revision(top) == before
outcomes.clear()
click(17, 1)
assert outcomes and all(blocked and "SHORT" in rules for blocked, rules in outcomes)
assert "Rejected" in panel.status.text, panel.status.text
assert verify.revision(top) == before
print("Verified rejected click", panel.status.text, flush=True)
canvas.removeEventFilter(dispatch)
router._neighbors, router.heappop, router.route = neighbors, pop, route
hooks._show = show


# Time from the click to the end of its handling, on the route on display.
def commit(x, y):
    app.sendEvent(canvas, mouse(x, y, event.MouseMove))
    settle()
    begin = clock()
    for kind in (event.MouseButtonPress, event.MouseButtonRelease):
        app.sendEvent(canvas, mouse(x, y, kind))
    return clock() - begin


delays = []
for i in range(int(os.environ["ROUTE_ROUNDS"])):
    delays.append(commit(4 + i % 8 * 0.2, 2))
    app.sendEvent(canvas, pya.QKeyEvent(event.KeyPress, int(qt.Key_Backspace), qt.NoModifier))
    settle()
delays.sort()
print(f"click n={len(delays)} p50={delays[len(delays) // 2] / 1e6:.3f}ms "
      f"p95={delays[math.ceil(len(delays) * .95) - 1] / 1e6:.3f}ms max={delays[-1] / 1e6:.3f}ms", flush=True)
click(5, 2)
drawn = [p.dup() for p in spy.drawn]
app.sendEvent(canvas, pya.QKeyEvent(event.KeyPress, int(qt.Key_Return), qt.NoModifier))
settle()
# The guard compares with the state before, so the existing DFFS short stays out of it.
panel.tick()
assert editor.snapshot(top, ed.project).probe("M1", drawn[2]) == {"A"}, panel.status.text
after = verify.revision(top)
window.cm_undo()
settle()
assert verify.revision(top) == before != after
window.cm_redo()
settle()
assert verify.revision(top) == after
print("Verified legal detour with undo/redo", flush=True)
