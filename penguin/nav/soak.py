# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with penguin/run -nc -z -r ... under the offscreen Qt platform."""
import csv
import ctypes
import os
import subprocess
import time

import pya
from penguin import editor, stock_preview, ui

# macOS malloc_statistics_t from <malloc/malloc.h>. Sample live allocations
# separately from the high-water mark of pages kept by the system allocator.
class Statistics(ctypes.Structure):
    _fields_ = [("blocks", ctypes.c_uint), ("live", ctypes.c_size_t),
                ("max_live", ctypes.c_size_t), ("allocated", ctypes.c_size_t)]


statistics = Statistics()
sample_heap = ctypes.CDLL(None).malloc_zone_statistics
sample_heap.argtypes = (ctypes.c_void_p, ctypes.POINTER(Statistics))
sample_heap.restype = None

app = pya.QApplication
qt = pya.Qt
event = pya.QEvent
panel = ui.panel
window = panel.window
hooks = stock_preview.hooks


class Spy(pya.EditorHooks):
    """The wire that the stock Path shows, up to the cursor."""
    points = ()

    def create_shape(self, shape, view_trans):
        self.points = [str(p) for p in shape.path.each_point()] if shape.is_path() else []


spy = Spy()
spy.register("penguin.soak")


def settle():
    for _ in range(3):
        app.processEvents()


def location(x, y):
    coord = ed.view.viewport_trans() * pya.DPoint(x, y)
    return pya.QPointF(round(coord.x / dpr), canvas.height - 1 - round(coord.y / dpr))


def send(e):
    app.sendEvent(canvas, e)


def mouse(kind, pos):
    button = qt.NoButton if kind == event.MouseMove else qt.LeftButton
    buttons = qt.LeftButton if kind == event.MouseButtonPress else qt.NoButton
    send(pya.QMouseEvent(kind, pos, button, buttons, qt.NoModifier))


def move(x, y):
    pos = location(x, y)
    start = time.monotonic_ns()
    mouse(event.MouseMove, pos)
    app.processEvents()
    canvas.repaint()
    return time.monotonic_ns() - start


def click(x, y):
    pos = location(x, y)
    mouse(event.MouseMove, pos)
    mouse(event.MouseButtonPress, pos)
    start = time.monotonic_ns()
    mouse(event.MouseButtonRelease, pos)
    app.processEvents()
    canvas.repaint()
    return time.monotonic_ns() - start


def key(code):
    send(pya.QKeyEvent(event.KeyPress, int(code), qt.NoModifier))


def scroll(pos, phase, pixels, angle=0, buttons=qt.NoButton):
    send(pya.QWheelEvent(pos, pos, pya.QPoint(*pixels), pya.QPoint(0, angle),
                         buttons, qt.NoModifier, phase, False))


def pinch(pos):
    device = pya.QPointingDevice.primaryPointingDevice()
    for gesture, scale in [(qt.BeginNativeGesture, 0), (qt.ZoomNativeGesture, 0.1),
                           (qt.ZoomNativeGesture, -0.1), (qt.EndNativeGesture, 0)]:
        send(pya.QNativeGestureEvent(gesture, device, 2, pos, pos, pos, scale, pya.QPointF()))
        app.processEvents()


def middle_drag():
    pos = location(-7, 15)
    end = pya.QPointF(pos.x + 18, pos.y - 9)
    send(pya.QMouseEvent(event.MouseButtonPress, pos, qt.MiddleButton, qt.MiddleButton, qt.NoModifier))
    send(pya.QMouseEvent(event.MouseMove, end, qt.NoButton, qt.MiddleButton, qt.NoModifier))
    send(pya.QMouseEvent(event.MouseButtonRelease, end, qt.MiddleButton, qt.NoButton, qt.NoModifier))
    settle()
    assert location(-7, 15) == end and spy.points


def pan_route(alternate):
    pos = location(-7, 20)
    old = ed.view.viewport_trans()
    points = spy.points[:-1]  # Without the cursor, which may meet the canvas elsewhere now.
    if alternate:
        ed.view.set_config("mouse-wheel-mode", "1")
    else:
        send(pya.QMouseEvent(event.MouseButtonPress, pos, qt.RightButton, qt.RightButton, qt.NoModifier))
    # Some Cocoa updates indicate the held button only on the press event.
    scroll(pos, qt.ScrollBegin, (11, -13))
    scroll(pos, qt.ScrollUpdate, (-3, 1), buttons=qt.NoButton if alternate else qt.RightButton)
    if not alternate:
        send(pya.QMouseEvent(event.MouseButtonRelease, pos, qt.RightButton, qt.NoButton, qt.NoModifier))
    scroll(pos, qt.ScrollMomentum, (4, -1))
    scroll(pos, qt.ScrollEnd, (0, 0))
    if alternate:
        ed.view.set_config("mouse-wheel-mode", "0")
    settle()
    move(-7, 20)  # A slanted wire is a polygon on the grid, which has no points to compare.
    assert abs(ed.view.viewport_trans().mag / old.mag - 1) < 1e-6 and spy.points[:-1] == points
    assert location(-7, 20) == pya.QPointF(pos.x + 12, pos.y - 13), (pos, location(-7, 20))


def zoom_route(kind, pos, factor):
    old = ed.view.viewport_trans()
    points = spy.points[:-1]  # Without the cursor, which may meet the canvas elsewhere now.
    target = old.inverted() * pya.DPoint(pos.x * dpr, (canvas.height - 1 - pos.y) * dpr)
    if kind == "scroll":
        scroll(pos, qt.ScrollBegin, (0, 0))
        scroll(pos, qt.ScrollUpdate, (1, 5), 10)
        assert abs(ed.view.viewport_trans().mag / old.mag - 1.05) < 1e-6
        # Use the original position so that a second recenter is visible.
        scroll(pos, qt.ScrollUpdate, (0, -5), -10)
        scroll(pos, qt.ScrollEnd, (0, 0))
    elif kind == "wheel":
        scroll(pos, qt.NoScrollPhase, (0, 8), 120)
    else:
        pinch(pos)
    settle()
    move(-7, 20)
    trans = ed.view.viewport_trans()
    actual = trans * target
    center = pya.DPoint(canvas.width * dpr / 2, canvas.height * dpr / 2)
    assert actual.distance(center) / dpr <= 2, (kind, actual, center)
    assert abs(trans.mag / old.mag - factor) < 1e-6 and spy.points[:-1] == points, (kind, old, trans)


def wires():
    """Everything that the stock Path drew. The generated cell has no paths."""
    shapes = ed.top.shapes(ed.top.layout().layer(*editor.LAYERS["M1"]))
    return sorted(str(shape.path) for shape in shapes.each() if shape.is_path())


def start_path():
    node = ed.view.begin_layers()
    while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
        node.next()
    ed.view.current_layer = node
    ed.view.switch_mode("path")


def finish(x, y):
    """The last corner and Return, until the canvas shows the finished wire."""
    pos = location(x, y)
    start = time.monotonic_ns()
    for kind in (event.MouseMove, event.MouseButtonPress, event.MouseButtonRelease):
        mouse(kind, pos)
    key(qt.Key_Return)
    app.processEvents()
    canvas.repaint()
    return time.monotonic_ns() - start


def compare(geometry):
    settle()
    panel.tick()
    settle()
    assert wires() == geometry, (wires(), geometry)
    assert len(ed.base.flightlines()) == initial_lines - len(geometry)
    assert len(panel.lines) == len(ed.base.flightlines())
    assert not ed.view.is_transacting() and not hooks.faults
    assert panel.issues.count == len(ed.issues)


window.synchronous = True
window.resize(1400, 900)
window.show()
panel.demo()
panel.demo()
settle()
assert len(panel.editors) == window.views() == 2
iterations = int(os.environ.get("SOAK_ROUNDS", "160"))
with open(os.environ["SOAK_CSV"], "x") as out:
    log = csv.writer(out, lineterminator="\n")
    log.writerow(["round", "tab", "dpr", "width", "height", "rotation", "box_um",
                  "preview_ns", "commit_ns", "rss_kib", "heap_blocks", "heap_live_bytes", "heap_allocated_bytes"])
    for i in range(iterations):
        tab = i % 2
        window.current_view_index = tab
        settle()
        panel.tick()
        ed = panel.require()
        assert ed is panel.editors[tab]
        rotation = ("r0", "r90", "m0", "m45")[i % 4]
        ed.view.set_config("global-trans", rotation + " *1 0,0")
        ed.view.zoom_fit()
        start_path()
        settle()
        canvas, = (w for w in app.allWidgets() if w.objectName == "canvas" and w.isVisible())
        dpr = ed.view.viewport_width() / canvas.width
        assert dpr == ed.view.viewport_height() / canvas.height == float(os.environ["QT_SCALE_FACTOR"])
        assert str(ed.view.viewport_trans()).split()[0] == rotation, str(ed.view.viewport_trans())
        if i == 0:
            layout = ed.top.layout()
            shapes = sum(1 for layer in layout.layer_indices()
                         for _ in ed.top.begin_shapes_rec(layer).each())
            print(f"cell={ed.top.name} shapes={shapes} levels_below_top={ed.top.hierarchy_levels()}"
                  f" dbu={ed.dbu} dpr={dpr} synchronous={window.synchronous}", flush=True)
        initial_lines = len(ed.base.flightlines())
        assert initial_lines and not wires()
        click(-7, 5.7)
        move(-7, 12)
        before = list(spy.points)
        assert len(before) == 2, (panel.status.text, before)
        click(-7, 15)
        move(-7, 18)
        assert len(spy.points) == 3, (panel.status.text, spy.points)
        key(qt.Key_Backspace)
        move(-7, 12)
        assert spy.points == before, (before, spy.points, panel.status.text)
        key(qt.Key_Escape)
        compare([])
        start_path()  # Escape also leaves the tool.
        click(-7, 5.7)
        move(-7, 12)
        assert spy.points == before, (before, spy.points)
        middle_drag()
        move(-7, 12)
        if i < 4:
            pan_route(alternate=True)
        pan_route(alternate=False)
        zoom_route("scroll", location(-7, 15), 1)
        zoom_route("wheel", location(-7, 17), 1.04)
        zoom_route("pinch", location(-7, 20), 0.99)
        previews = []
        for y in (10, 13, 17, 20, 22, 25, 28, 30.9):
            previews.append(move(-7, y))
            assert spy.points[0] == before[0] and not hooks.faults, (spy.points, panel.status.text)
        committed = finish(-7, 30.9)
        done = wires()
        assert done, panel.status.text
        compare(done)
        # Move the cursor off the route so transient selection cannot make
        # identical committed and redone layouts look different.
        mouse(event.MouseMove, pya.QPointF(8, 8))
        ed.view.clear_transient_selection()
        window.cm_select_all()
        assert ed.view.has_selection()
        window.cm_unselect_all()
        assert not ed.view.has_selection()
        settle()
        image = canvas.grab().toImage()
        window.cm_undo()
        compare([])
        assert image != canvas.grab().toImage()
        window.cm_redo()
        compare(done)
        # Undo removes the cursor of the tool until the pointer moves again.
        mouse(event.MouseMove, pya.QPointF(8, 8))
        ed.view.clear_transient_selection()
        settle()
        assert image == canvas.grab().toImage(), (i, rotation, "redo canvas")
        window.cm_undo()
        compare([])
        app.sendPostedEvents(None, int(event.DeferredDelete))
        sample_heap(None, ctypes.byref(statistics))
        rss = int(subprocess.check_output(["/bin/ps", "-o", "rss=", "-p", str(os.getpid())]))
        transaction = [committed, rss, statistics.blocks, statistics.live, statistics.allocated]
        for j, latency in enumerate(previews):
            log.writerow([i, tab, dpr, canvas.width, canvas.height, rotation, str(ed.view.box()), latency]
                         + (transaction if not j else [""] * len(transaction)))
        out.flush()
print("Soak complete", iterations, "rounds")
