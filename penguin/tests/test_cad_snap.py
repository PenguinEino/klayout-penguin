# SPDX-License-Identifier: GPL-3.0-or-later
"""#57 Smart snap: guides before the first click and legal corrections in stock tools.

All fixtures are synthetic TR-1um M1 rectangles placed before the guard
attaches. Every edit afterwards is a Qt event on the offscreen canvas.
A test-only EditorHooks records the exact candidate each native tool
delivers, so the preview can be compared with the committed shape.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, landmarks, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

# These checks read the aids that are off by default.
ui.panel.details.checked = True

# Reuse the native snap helpers without creating their results folder.
_results = os.environ.pop("PENGUIN_RESULTS", None)
try:
    import test_native_snap as native
finally:
    if _results is not None:
        os.environ["PENGUIN_RESULTS"] = _results
if _results:
    gui.results = Path(tempfile.mkdtemp(prefix="cad-snap-", dir=_results))

app, window = gui.app, gui.window
panel, hooks = ui.panel, stock_preview.hooks
P, V, B, R, T = pya.Point, pya.Vector, pya.Box, pya.Region, pya.Trans

# A wide (14 x 12 µm) same-net pad. B starts 3 µm above A, beyond M1.SW 2 µm.
PAD = B(-12000, -13000, 2000, -1000)
# A 2 µm path centered at x=-3 leaves 1.1 µm to B. M1.S1 requires 1.4 µm.
NEAR = B(-900, 2000, 5000, 12000)
FAR = B(9000, -7000, 15000, 7000)
START, END, SHIFT = P(-3000, -6000), P(-3000, 10000), V(-300, 0)


class Candidates(pya.EditorHooks):
    """Copy each native candidate. Never constrain or veto anything."""

    def __init__(self):
        super().__init__()
        self.seen = []

    def create_shape(self, shape, view_trans):
        self.seen.append(shape.polygon.dup())


spy = Candidates()
spy.register("penguin.test-cad-snap")


def um(p):
    return p.x / 1000, p.y / 1000


def same(a, b):
    return (R(a) ^ R(b)).is_empty()


class CadSnap(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key
    state = gui.StockGui.state
    position, press_here = native.NativeSnap.position, native.NativeSnap.press_here

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def setUp(self):
        self.marks = []
        original = panel.mark

        def mark(items, shape, color, width=2, fill=False):
            original(items, shape, color, width, fill)
            self.marks.append((items, items[-1], shape.dup(), fill))

        panel.mark = mark
        self.addCleanup(delattr, panel, "mark")
        self.addCleanup(setattr, panel.snap, "checked", True)

    def start(self, nets, path_width="2", grid="0.1"):
        gui.no_width_yet()
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("CADSNAP")
        cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        for net, shape in nets.items():
            editor.put(self.top, net, {"M1": R(shape)})
        issues = editor.snapshot(self.top, None).report(True)
        self.assertEqual([i for i in issues if i.rule != "OPEN"], [], "fixture must start legal")
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-24, -14, 24, 14))
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        for key, value in (("edit-grid", grid), ("edit-snap-to-objects", "false"),
                           ("edit-path-width", path_width), ("combine-mode", "add"),
                           ("edit-path-ext-type", "flush"), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.mode.currentText = "Enforce"
        panel.protected.checked = True
        panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()
        self.pixel = landmarks.pixel_size(self.ed)
        # The fixtures below put a landmark 0.2 µm away (inside the 10 pixel
        # radius) and 0.7 µm away (outside it).
        self.assertLess(0.2, 10 * self.pixel)
        self.assertGreater(0.7, 10 * self.pixel)

    def ruler(self, a, b):
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(*um(a)), pya.DPoint(*um(b))
        ruler.outline = pya.Annotation.OutlineDiag
        self.view.insert_annotation(ruler)
        gui.settle()

    def width_guide(self):
        live = [m for m in hooks.guides if not m._destroyed()]
        self.assertTrue(live, "no Smart snap guide before the first click")
        boxes = [shape for items, marker, shape, fill in self.marks
                 if items is hooks.guides and marker in live and fill and isinstance(shape, B)]
        self.assertEqual(len(boxes), 1, panel.status.text)
        return boxes[0]

    def guide_at(self, center, half):
        guide, expected = self.width_guide(), B(center, center).enlarged(half)
        self.assertEqual(guide, expected, f"guide {guide} != {expected} · {panel.status.text}")

    def hover(self, p):
        self.mouse(*um(p), click=False)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.view.is_transacting())
        self.assertFalse(self.view.has_selection())

    def added(self):
        self.assertEqual(self.shapes.size(), len(self.original) + 1, self.ed.rejected)
        shape, = [s for s in self.shapes.each() if not editor.tag(s, editor.NET)]
        return shape

    def legal(self):
        issues = editor.snapshot(self.top, None).report(True)
        self.assertEqual([i for i in issues if i.rule != "OPEN"], [])

    def undo_redo(self):
        self.assertFalse(hooks.markers)
        self.assertFalse(self.ed.guard.vetoed)
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    def rejected(self):
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertEqual(self.state(), self.original)

    def owners(self, *points):
        work = editor.snapshot(self.top, None)
        return [set(work.probe("M1", p)) for p in points]

    # Path: only the free end moves to meet M1.S1. The start stays where it was clicked (#409).

    def beside(self, t):
        start, end = t * START, t * END
        self.start({"A": t * PAD, "B": t * NEAR})
        self.mode("path")
        self.hover(start)
        self.assertIn("µm", panel.status.text)
        self.guide_at(start, 1000)
        self.mouse(*um(start))
        self.hover(end)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertFalse(hooks.markers)
        path = hooks.steer.result.path
        first, *_, last = path.each_point()
        self.assertEqual((first, last), (start, t * (END + SHIFT)))
        self.assertEqual(path.width, 2000)
        preview = spy.seen[-1]
        self.mouse(*um(end), double=True)
        added = self.added()
        self.assertTrue(same(added.polygon, preview))
        self.assertTrue(added.polygon.inside(start))
        self.legal()
        self.assertEqual(self.owners(start, last, t * NEAR.center()), [{"A"}, {"A"}, {"B"}])
        self.undo_redo()

    def test_path_start_stays_upward(self):
        self.beside(T.R0)

    def test_path_start_stays_when_mirrored(self):
        self.beside(T.M90)

    def test_path_start_stays_downward(self):
        self.beside(T.R180)

    def test_path_start_stays_horizontal(self):
        self.beside(T.R90)

    def test_path_start_stays_ortho(self):
        """Without slopes the wire goes aside in the pad of its net first."""
        self.start({"A": PAD, "B": NEAR})
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mode("path")
        self.mouse(*um(START))
        self.hover(END)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertEqual(next(hooks.steer.result.path.each_point()), START)
        self.mouse(*um(END), double=True)
        for shape in self.shapes.each():
            if str(shape) not in self.original:
                self.assertTrue(shape.polygon.inside(START))
        self.legal()

    def test_path_backspace_keeps_the_start(self):
        self.start({"A": PAD, "B": NEAR})
        self.mode("path")
        self.mouse(*um(START))
        self.hover(END)
        self.mouse(*um(END))
        self.hover(P(-8000, 10000))
        self.assertEqual(next(hooks.steer.result.path.each_point()), START)
        self.key(gui.qt.Key_Backspace)
        end = P(-3000, -1500)  # Not near the border of B's keepout, which attracts the end (#294).
        self.hover(end)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertNotIn("snapped", panel.status.text)
        preview = spy.seen[-1]
        self.assertTrue(same(preview, pya.Path([START, end], 2000).polygon()), str(preview))
        self.mouse(*um(end), double=True)
        path = self.added()
        self.assertEqual(list(path.path.each_point()), [START, end])
        self.legal()
        self.undo_redo()

    def test_path_at_the_edge_of_its_pad(self):
        # The start is on A's left edge.
        start, end = P(-12000, -6000), P(-12000, 10000)
        near = B(-9900, 2000, -4000, 12000)
        self.start({"A": PAD, "B": near})
        self.mode("path")
        self.hover(start)
        self.mouse(*um(start))
        stop = P(-12000, 1100)  # Straight up, at 1.4 µm from the corner of B.
        for way in ([end], [P(-12000, y) for y in range(-3000, 10001, 1000)]):  # At once, or step by step.
            for at in way:
                self.hover(at)
            self.assertFalse(hooks.faults, panel.status.text)
            self.assertIn("最小間隔 M1", panel.status.text)
            self.assertTrue(same(spy.seen[-1], pya.Path([start, stop], 2000).polygon()), panel.status.text)
        self.mouse(*um(end), double=True)
        self.assertEqual(list(self.added().path.each_point()), [start, stop])
        self.legal()
        self.assertEqual(self.owners(start, near.center()), [{"A"}, {"B"}])

    def test_path_first_snap_off(self):
        self.start({"A": PAD, "B": NEAR})
        panel.snap.checked = False
        self.mode("path")
        self.hover(START)
        # The pointer is up to half a pixel off START. Like the native tool,
        # the guide must still sit on the 0.1 µm edit grid.
        self.guide_at(START, 1000)
        self.mouse(*um(START))
        self.hover(END)
        self.assertNotIn("snapped", panel.status.text)
        self.assertTrue(hooks.faults)
        self.assertTrue(same(spy.seen[-1], pya.Path([START, END], 2000).polygon()))
        self.mouse(*um(END), double=True)
        self.rejected()

    def test_path_first_snap_off_after_hover(self):
        self.start({"A": PAD, "B": NEAR})
        self.mode("path")
        self.mouse(*um(START))
        self.hover(END)
        self.assertFalse(hooks.faults, panel.status.text)
        panel.snap.checked = False
        self.press_here(*um(END), double=True)
        self.rejected()

    def test_default_width_and_fine_grid(self):
        # KLayout's default 0.1 µm path width and a 0.001 µm edit grid.
        # The pointer lands within a pixel of the requested coordinates.
        near = B(-1000, 2000, 5000, 12000)
        self.start({"A": PAD, "B": near}, path_width="0.1", grid="0.001")
        rule = self.ed.base.rules["M1"].width
        grid = self.ed.base.grid
        self.mode("path")
        self.hover(START)
        self.assertIn("µm", panel.status.text)
        guide = self.width_guide()
        self.assertEqual((guide.width(), guide.height()), (rule, rule))
        self.assertLessEqual(guide.center().distance(START), grid)
        self.mouse(*um(START))
        self.hover(END)
        self.assertFalse(hooks.faults, panel.status.text)
        wire = hooks.steer.result.path
        first, *_, last = wire.each_point()
        self.assertEqual((wire.width, first), (rule, guide.center()))
        preview = spy.seen[-1]
        self.mouse(*um(END), double=True)
        path = self.added()
        self.assertTrue(same(path.polygon, preview))
        for p in path.polygon.each_point_hull():
            self.assertEqual((p.x % grid, p.y % grid), (0, 0), str(path))
        self.assertEqual(near.left - last.x - rule // 2, self.ed.base.rules["M1"].space)
        self.assertLessEqual(abs(last.y - END.y), grid)
        self.assertEqual(self.view.get_config("edit-path-width"), "1.8")
        self.legal()
        self.assertEqual(self.owners(first, last), [{"A"}, {"A"}])
        self.undo_redo()

    def test_default_width_snap_off(self):
        # No correction of the points. The width never falls below the rule.
        self.start({"A": PAD, "B": FAR}, path_width="0.1", grid="0.001")
        panel.snap.checked = False
        self.mode("path")
        self.hover(START)
        self.assertIn("µm", panel.status.text)
        guide = self.width_guide()
        self.assertEqual((guide.width(), guide.height()), (1800, 1800))
        self.mouse(*um(START))
        self.hover(END)
        self.assertNotIn("snapped", panel.status.text)
        self.assertNotIn("M1.W1", [f.rule for f in hooks.faults], panel.status.text)

    # Guides before the first click.

    def test_native_source_and_tap(self):
        self.start({"A": PAD, "B": FAR})
        self.mode("path")
        self.hover(START)
        event = pya.QKeyEvent(pya.QEvent.ShortcutOverride, int(pya.Qt.Key_T), pya.Qt.NoModifier)
        self.assertFalse(panel.tracking.handle(self.canvas, event))
        self.hover(P(-5000, -7000))
        self.assertIn("Center M1", panel.status.text)
        self.assertTrue(panel.tracking.handle(self.canvas, event))
        self.view.current_layer.current().visible = False
        panel.tracking.check()
        self.assertFalse(hooks.guides)
        self.assertNotIn("Center M1", panel.status.text)
        self.assertIsNone(panel.tracking.selected)

    def test_hide_drawing_layer(self):
        """The layer observer is already active. Do not rebuild a cleared centre from physical metal."""
        self.start({"A": PAD, "B": FAR})
        self.mode("path")
        panel.tick()
        self.hover(P(-5000, -7000))
        self.assertIn("Center M1", panel.status.text)
        for visible in (False, True):
            self.view.current_layer.current().visible = visible
            gui.settle()
            panel.tick()
            hooks.start.follow()
            self.assertEqual(bool(hooks.guides), visible)
            self.assertEqual(bool(hooks.start.marks), visible)
            self.assertEqual("Center M1" in panel.status.text, visible)
            self.assertEqual(self.state(), self.original)

    def restore_drawing_layer(self, redo, held):
        """The guide, T and the first click agree after a history step at a resting pointer."""
        self.start({"A": PAD, "B": FAR})
        self.mode("path")
        panel.tick()
        self.hover(P(-5200, -7200))
        tracking = panel.tracking
        self.assertIn("Center M1", panel.status.text)
        if held:
            self.key(pya.Qt.Key_T)
            self.assertIsNotNone(tracking.reference)

        def command(action, visible):
            window.call_menu(action)
            gui.settle()
            panel.tick()
            hooks._tick()
            self.assertEqual(self.view.current_layer.current().visible, visible)
            self.assertEqual(bool(hooks.start.marks), visible)
            self.assertEqual(bool(hooks.guides), visible)
            self.assertEqual("Center M1" in panel.status.text, visible)
            self.assertEqual(bool(tracking.selected), visible)
            event = pya.QKeyEvent(pya.QEvent.ShortcutOverride, int(pya.Qt.Key_T), pya.Qt.NoModifier)
            self.assertEqual(tracking.handle(self.canvas, event), visible)
            self.assertIsNone(tracking.reference)
            self.assertEqual(self.state(), self.original)

        command("cm_lv_toggle_visibility", False)
        if redo:
            command("cm_lv_toggle_visibility", True)
            command("cm_undo", False)
        during = []

        def nested(*_):
            # A nested event loop may run the queued layer callback before
            # the history guard has checked the result or invalidated its base.
            gui.settle()
            panel.tick()
            tracking.check()
            hooks._tick()  # Include the width timer before Undo has finished.
            during.append((self.view.is_replaying(), bool(hooks.guides), bool(tracking.selected)))

        self.view.on_layer_list_changed += nested
        try:
            command("cm_redo" if redo else "cm_undo", True)
        finally:
            self.view.on_layer_list_changed -= nested
        self.assertIn((True, False, False), during)
        self.assertFalse(any(guides or choice for replay, guides, choice in during if replay))
        self.assertFalse(self.view.is_replaying())
        self.guide_at(P(-5000, -7000), 1000)
        self.mouse(-5.2, -7.2, motion=False)
        self.assertEqual(hooks.area.points[0], P(-5000, -7000))
        self.mouse(-5, 9, double=True)
        self.assertEqual(list(self.added().path.each_point())[0], P(-5000, -7000))
        self.legal()
        self.undo_redo()

    def test_undo_drawing_layer(self):
        self.restore_drawing_layer(redo=False, held=True)

    def test_redo_drawing_layer(self):
        self.restore_drawing_layer(redo=True, held=False)

    def test_path_width_guide_before_first_click(self):
        self.start({"A": PAD, "B": FAR})
        self.mode("path")
        for p in (START, P(-18000, 8000)):
            self.hover(p)
            self.assertIn("µm", panel.status.text)
            self.assertIn("2", panel.status.text)
            self.guide_at(p, 1000)
        self.view.set_config("edit-path-width", "3")
        gui.settle()
        self.hover(START)
        self.guide_at(START, 1500)
        self.mode("select")
        self.hover(P(-18000, 8000))
        self.assertFalse([m for m in hooks.guides if not m._destroyed()])

    def test_path_edge_midpoint_and_ruler_midpoint(self):
        # The start is just outside of A. Inside, the center line comes first (#271).
        self.start({"A": PAD, "B": FAR})
        mid, end = P(-5000, -1000), P(-5000, 6000)
        self.ruler(P(-8000, 6000), P(-2000, 6000))
        self.mode("path")
        # 0.28 µm from A's top edge midpoint, outside of A.
        near = mid + V(200, 200)
        self.hover(near)
        self.assertIn("Midpoint", panel.status.text)
        self.guide_at(mid, 1000)
        self.mouse(*um(near))
        # 0.7 µm from the ruler midpoint is beyond the 10 pixel radius.
        # Go down, since B's top edge at y=7 now attracts a pointer above it.
        self.hover(end - V(0, 700))
        self.assertNotIn("snapped", panel.status.text)
        self.hover(end + V(0, 200))
        self.assertIn("snapped", panel.status.text)
        self.assertFalse(hooks.faults, panel.status.text)
        preview = spy.seen[-1]
        self.assertTrue(same(preview, pya.Path([mid, end], 2000).polygon()))
        self.mouse(*um(end + V(0, 200)), double=True)
        path = self.added()
        self.assertEqual(list(path.path.each_point()), [mid, end])
        self.assertTrue(same(path.polygon, preview))
        self.legal()
        self.undo_redo()

    def test_path_free_edge_projection_on_fine_grid(self):
        # 1 nm edit grid, 50 nm manufacturing grid. Just outside of A, since a
        # click inside means its center line (#271). Far from A's corners and
        # midpoint, the start projects onto A's top edge, then onto 50 nm.
        self.start({"A": PAD, "B": FAR}, grid="0.001")
        grid = self.ed.base.grid
        self.assertEqual(grid, 50)
        near = P(-8000, -800)
        self.mode("path")
        self.hover(near)
        self.assertIn("Edge", panel.status.text)
        guide = self.width_guide()
        at = guide.center()
        self.assertEqual((guide.width(), guide.height()), (2000, 2000))
        self.assertEqual(at.y, PAD.top, f"not on A's top edge · {panel.status.text}")
        self.assertEqual(at.x % grid, 0, panel.status.text)
        self.assertLessEqual(abs(at.x - near.x), grid)
        self.mouse(*um(near))
        end = P(near.x, 6000)
        self.hover(end)
        self.assertFalse(hooks.faults, panel.status.text)
        preview = spy.seen[-1]
        self.mouse(*um(end), double=True)
        path = self.added()
        a, b = path.path.each_point()
        self.assertEqual(a, at, "the committed start differs from the guide")
        self.assertEqual(a.x, b.x)
        self.assertLessEqual(abs(b.y - end.y), grid)
        for p in path.polygon.each_point_hull():
            self.assertEqual((p.x % grid, p.y % grid), (0, 0), str(path))
        self.assertTrue(same(path.polygon, preview))
        self.legal()
        self.assertEqual(self.owners(a, b), [{"A"}, {"A"}])
        self.undo_redo()

    # Box: the first corner and the far corner use landmarks.

    def test_tracked_box_short(self):
        self.start({"A": PAD, "B": FAR})
        self.ruler(P(-4000, 4000), P(-6000, 4000))
        self.mode("box")
        self.mouse(-8, -7)
        self.hover(P(-4000, 4000))
        self.key(pya.Qt.Key_T)
        self.assertTrue(panel.tracking.reference, panel.status.text)
        self.hover(P(11000, 4100))
        self.assertTrue(any(f.rule == "SHORT" for f in hooks.faults), panel.status.text)
        self.mouse(11, 4.1)
        self.rejected()

    def test_box_cycle_and_track(self):
        self.start({"A": PAD, "B": FAR})
        self.ruler(P(0, 4000), P(6000, 4000))
        self.ruler(P(-200, 4000), P(-6000, 4000))
        self.mode("box")
        self.mouse(1.8, -1.2)
        self.hover(P(0, 4100))
        self.key(pya.Qt.Key_N)
        self.assertEqual(spy.seen[-1].bbox().left, -200, panel.status.text)
        self.key(pya.Qt.Key_T)
        self.assertIn("Tracking", panel.status.text)
        self.hover(P(-100, 8000))
        self.assertEqual(spy.seen[-1].bbox().left, -200, panel.status.text)
        self.assertIn(" Y", panel.status.text)
        for event, x in ((pya.QEvent.KeyPress, -100), (pya.QEvent.KeyRelease, -200)):
            gui.ctrl(self.canvas, event == pya.QEvent.KeyPress)
            self.assertEqual(spy.seen[-1].bbox().left, x, panel.status.text)
        self.mouse(-.1, 8)
        self.assertEqual(self.added().bbox(), B(-200, -1000, 2000, 8000))
        self.legal()
        self.undo_redo()

    def test_box_corner_start_and_ruler_end(self):
        self.start({"A": PAD, "B": FAR})
        corner = P(2000, -1000)
        self.ruler(P(0, 4000), P(6000, 4000))
        self.mode("box")
        near = corner + V(-200, -200)
        self.hover(near)
        self.assertIn("Corner", panel.status.text)
        self.mouse(*um(near))
        self.hover(P(200, 4200))
        self.assertIn("snapped", panel.status.text)
        self.assertFalse(hooks.faults, panel.status.text)
        preview = spy.seen[-1]
        # The box shares 2 µm of A's top edge, not only A's corner.
        self.assertTrue(same(preview, B(0, -1000, 2000, 4000)))
        self.mouse(0.2, 4.2)
        box = self.added()
        self.assertEqual(box.bbox(), B(0, -1000, 2000, 4000))
        self.assertTrue(same(box.polygon, preview))
        self.legal()
        self.assertEqual(self.owners(P(1000, 3000)), [{"A"}])
        self.undo_redo()

    def test_box_corner_snap_off(self):
        # Without the corner the box is 1.6 µm wide.
        self.start({"A": PAD, "B": FAR})
        panel.snap.checked = False
        self.mode("box")
        self.mouse(1.8, -1.2)
        self.hover(P(200, 4200))
        self.assertNotIn("snapped", panel.status.text)
        self.assertTrue(hooks.faults)
        self.mouse(0.2, 4.2)
        self.rejected()

    def test_box_corner_without_point_only_contact(self):
        # Snapping to A's corner must not commit a box touching A at one point.
        self.start({"A": PAD, "B": FAR})
        self.mode("box")
        self.mouse(2.2, -0.8)
        self.hover(P(5000, 4000))
        self.assertTrue(hooks.faults, panel.status.text)
        self.mouse(5, 4)
        self.rejected()

    # #157 Ruler intersections. Neither ruler has an end or midpoint there.
    # Each box shares 4 µm of A's top edge, so its net comes from metal.

    def test_box_ruler_intersection(self):
        self.start({"A": PAD, "B": FAR})
        self.ruler(P(2000, 2000), P(8000, 8000))
        self.ruler(P(2000, 6000), P(8000, 0))
        self.mode("box")
        near = P(4150, 4100)
        self.hover(near)
        self.assertIn("Intersection", panel.status.text)
        self.mouse(*um(near))
        self.hover(P(-2000, -1000))
        self.assertFalse(hooks.faults, panel.status.text)
        preview = spy.seen[-1]
        self.assertTrue(same(preview, B(-2000, -1000, 4000, 4000)), panel.status.text)
        self.mouse(-2, -1)
        box = self.added()
        self.assertEqual(box.bbox(), B(-2000, -1000, 4000, 4000))
        self.assertTrue(same(box.polygon, preview))
        self.legal()
        self.assertEqual(self.owners(P(3000, 3000)), [{"A"}])
        self.undo_redo()

    def native_ruler(self, a, b, grid="0.1"):
        """Draw with KLayout's ruler tool, which stores rounded float multiples."""
        for key, value in (("ruler-grid-snap", "true"), ("grid-micron", grid),
                           ("ruler-obj-snap", "false"), ("ruler-snap-mode", "any")):
            self.view.set_config(key, value)
        self.mode("ruler")
        self.mouse(*um(a))
        self.mouse(*um(b))
        gui.settle()

    def test_native_ruler_intersection(self):
        self.start({"A": PAD, "B": FAR})
        self.native_ruler(P(1500, 4100), P(9000, 4100))
        self.native_ruler(P(4000, 3100), P(4000, 6100))
        # The noise that used to hide this crossing must really be there.
        noisy = [p.y for r in self.view.each_annotation() for p in r.points if p.y != round(p.y, 6)]
        self.assertTrue(noisy)
        self.mode("box")
        near = P(4150, 4200)
        self.hover(near)
        self.assertIn("Intersection", panel.status.text)
        self.mouse(*um(near))
        self.hover(P(-2000, -1000))
        self.assertFalse(hooks.faults, panel.status.text)
        self.mouse(-2, -1)
        self.assertEqual(self.added().bbox(), B(-2000, -1000, 4000, 4100))
        self.legal()
        self.undo_redo()
        for suffix in ("gds", "oas"):
            with tempfile.TemporaryDirectory() as folder:
                path = str(Path(folder) / ("snap." + suffix))
                self.top.layout().write(path)
                reopened = pya.Layout()
                reopened.read(path)
                shapes = reopened.top_cell().shapes(reopened.layer(*editor.LAYERS["M1"]))
                self.assertTrue((R(shapes) ^ R(self.shapes)).is_empty())

    def test_native_ruler_each_position(self):
        self.start({"A": PAD, "B": FAR})
        for y in range(2000, 6000, 300):
            self.view.clear_annotations()
            self.native_ruler(P(1500, y), P(9000, y))
            self.native_ruler(P(4000, y - 1000), P(4000, y + 2000))
            hits = [c.point for c in landmarks.candidates(self.ed, "M1", P(4000, y), 100, limit=None)
                    if c.kind == "Intersection"]
            self.assertEqual(hits, [P(4000, y)])

    def test_native_ruler_off_grid(self):
        # The tool's own 10 nm grid crosses off the 50 nm manufacturing grid.
        self.start({"A": PAD, "B": FAR})
        self.view.zoom_box(pya.DBox(0, 2, 6, 6))
        gui.settle()
        self.native_ruler(P(1500, 4110), P(5500, 4110), grid="0.01")
        self.native_ruler(P(4000, 3100), P(4000, 5100), grid="0.01")
        lines = [p for r in self.view.each_annotation() for p in r.points]
        self.assertTrue(any(round(p.y * 1000) % 50 for p in lines), lines)
        hits = landmarks.candidates(self.ed, "M1", P(4000, 4100), 100, limit=None)
        self.assertFalse([c for c in hits if c.kind.startswith("Intersection")])

    def test_native_ruler_illegal_crossing(self):
        # Snapping a corner to a crossing on B's edge is still a short.
        self.start({"A": PAD, "B": FAR})
        self.native_ruler(P(6000, 4100), P(12000, 4100))
        self.native_ruler(P(10000, 2000), P(10000, 5500))
        # The new way stops in front of B (#294). The check behind it has to hold on its own.
        hooks.corner.on = False
        self.addCleanup(setattr, hooks.corner, "on", True)
        self.mode("box")
        self.mouse(-2, -1)
        self.mouse(10.1, 4.2)
        self.rejected()

    def test_box_ruler_intersection_snap_off(self):
        self.start({"A": PAD, "B": FAR})
        self.ruler(P(2000, 2000), P(8000, 8000))
        self.ruler(P(2000, 6000), P(8000, 0))
        panel.snap.checked = False
        self.mode("box")
        self.hover(P(4150, 4100))
        self.assertNotIn("Intersection", panel.status.text)
        self.mouse(4.15, 4.1)
        self.mouse(-2, -1)
        self.assertNotEqual(self.added().bbox(), B(-2000, -1000, 4000, 4000))

    def test_clearance_beats_ruler_intersection(self):
        # The crossing at (8, 6) leaves 1 µm to B. M1.S1 requires 1.4 µm.
        self.start({"A": PAD, "B": FAR})
        self.ruler(P(8000, 2000), P(8000, 9000))
        self.ruler(P(5000, 6000), P(8800, 6000))
        self.mode("box")
        self.mouse(-2, -1)
        self.hover(P(8100, 6100))
        status = panel.status.text
        gui.record(case="clearance_beats_intersection", status=status)
        self.assertFalse(hooks.faults, status)
        self.assertIn("snapped", status)
        # The spacing decides along x. Along y the corner still meets the second ruler.
        preview = spy.seen[-1].bbox()
        self.assertEqual((preview.right, preview.top), (FAR.left - 1400, 6000), status)
        self.mouse(8.1, 6.1)
        self.assertEqual(self.added().bbox(), preview)
        self.legal()
        self.undo_redo()

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CadSnap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Smart snap CAD tests failed")
