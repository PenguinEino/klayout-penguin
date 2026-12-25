# SPDX-License-Identifier: GPL-3.0-or-later
"""List the overlapping objects under the pointer and select exactly the chosen one."""
# penguin: timed
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, keys, overlap, ui, verify, wording

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import examples

app, qt, ev = pya.QApplication, pya.Qt, pya.QEvent
window, panel, picker = pya.MainWindow.instance(), ui.panel, overlap.picker
B, P, T = pya.Box, pya.Point, pya.Trans
ACTION = "edit_menu.selection_menu.penguin_overlap"
wording.language = "ja"


def settle(count=4):
    for _ in range(count):
        app.processEvents()


def wait(ms):
    loop, timer = pya.QEventLoop(), pya.QTimer()
    timer.singleShot = True
    timer.timeout += lambda: loop.quit()
    timer.start(ms)
    loop.exec_()


class Overlap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        window.resize(1400, 960)
        window.show()
        # Reach the shapes inside devices as well. Penguin's default takes whole devices.
        pya.Application.instance().set_config("edit-top-level-selection", "false")
        settle()

    def show(self, box):
        self.view.zoom_box(box)
        self.view.switch_mode("select")
        settle()
        panel.tick()
        picker.watch()
        self.canvas = picker.canvas
        self.assertTrue(self.canvas.isVisible())
        self.canvas.setFocus()
        settle()

    def plain(self):
        """An attached layout without a schematic."""
        self.cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view, self.layout = window.current_view(), self.cv.layout()
        self.top = self.layout.create_cell("STACK")
        self.cv.cell = self.top

    def put(self, cell, layer, shape, labels=False):
        table = editor.LABELS if labels else editor.LAYERS
        return cell.shapes(self.layout.layer(*table[layer])).insert(shape)

    def attach(self, box):
        self.ed = panel.add_editor(self.view, self.top)
        self.show(box)

    def inverter(self):
        """A PMOS in its well, with M1 and M2 across it."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ed = panel.generate(Path(examples.make(folder.name)["inv"]))
        self.addCleanup(window.close_current_view)
        self.view, self.top, self.layout = self.ed.view, self.ed.top, self.ed.top.layout()
        self.cv = self.view.active_cellview()
        self.inst = next(i for i in self.top.each_inst() if overlap.schematic.instance_name(i) == "M7")
        at = self.inst.bbox().center()
        self.ed.set_protection(False)
        self.put(self.top, "M1", B(at.x - 900, at.y - 40000, at.x + 900, at.y + 40000))
        # It meets the sources of both devices, which could both be on Y (#420). With GND at its end it is a short.
        self.put(self.top, "M1", B(at.x - 900, at.y - 41000, at.x + 900, at.y - 40000)).set_property(editor.NET, editor.PREFIX + "GND")
        self.put(self.top, "M2", B(at.x - 40000, at.y - 1500, at.x + 40000, at.y + 1500))
        self.put(self.top, "WN", self.inst.bbox().enlarged(3000))
        self.ed.set_protection(True)
        self.at = at.to_dtype(self.layout.dbu)
        self.show(pya.DBox(self.at, self.at).enlarged(30))

    # Input

    def position(self, point):
        pixel = self.view.viewport_trans() * point
        scale = self.view.viewport_width() / self.canvas.width
        return pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))

    def mouse(self, kind, point, button=qt.NoButton, held=qt.NoButton, mods=qt.NoModifier, dx=0):
        at = self.position(point)
        app.sendEvent(self.canvas, pya.QMouseEvent(kind, pya.QPointF(at.x + dx, at.y), button, held, mods))
        settle()

    def click(self, point, button=qt.LeftButton, mods=qt.NoModifier):
        self.mouse(ev.MouseMove, point)
        self.mouse(ev.MouseButtonPress, point, button, button, mods)
        self.mouse(ev.MouseButtonRelease, point, button, qt.NoButton, mods)

    def ask(self, point):
        self.mouse(ev.MouseMove, point)
        window.menu().action(ACTION).trigger()
        settle()

    def is_open(self):
        return picker.menu is not None and picker.menu.isVisible()

    def item(self, index, *, click=False, mods=qt.NoModifier):
        menu = picker.menu
        spot = pya.QPointF(menu.actionGeometry(picker.actions[index]).center())
        events = [(ev.MouseMove, qt.NoButton, qt.NoButton)]
        if click:
            events += [(ev.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                       (ev.MouseButtonRelease, qt.LeftButton, qt.NoButton)]
        for kind, button, held in events:
            app.sendEvent(menu, pya.QMouseEvent(kind, spot, button, held, mods))
            settle()

    def escape(self):
        app.sendEvent(picker.menu, pya.QKeyEvent(ev.KeyPress, int(qt.Key_Escape), qt.NoModifier))
        settle()

    def selected(self):
        return [overlap.describe(p) for p in self.view.object_selection]

    def history(self):
        manager = self.view.manager if hasattr(self.view, "manager") else None
        return verify.revision(self.top), manager and manager.transaction_for_undo()

    def native(self, point):
        """Everything repeated clicks can reach."""
        self.view.clear_selection()
        found = {}
        for _ in range(60):
            self.view.select_from(point, pya.LayoutView.Replace)
            keys = self.selected()
            if not keys or keys[0] in found:
                break
            found[keys[0]] = 1
        self.view.clear_selection()
        return set(found)

    # The list

    def test_each_object_of_a_device_stack(self):
        self.inverter()
        before = self.history()
        self.ask(self.at)
        self.assertTrue(self.is_open(), panel.status.text)
        texts = [a.text for a in picker.actions]
        self.assertEqual(len(texts), 5)
        self.assertIn("M7 の中", texts[-1])
        self.assertIn("GND, VDD", texts[2])
        for start, word in (("素子", "M7"), ("配線   M2", "µm"), ("配線   M1", "µm"), ("図形   WN", "µm")):
            with self.subTest(start):
                if not self.is_open():
                    self.ask(self.at)
                index = next(i for i, t in enumerate(texts) if t.startswith(start) and word in t)
                row = picker.rows[index]
                self.item(index)
                marker, = picker.marks
                self.assertFalse(self.view.has_selection())
                self.item(index, click=True)
                self.assertEqual(self.selected(), [row.key])
                self.assertFalse(picker.marks or self.is_open())
                box = self.view.selection_bbox()
                self.assertEqual(str(box), str(row.outline.bbox()))
                self.view.clear_selection()
        self.assertEqual(self.history(), before)

    def test_outline_and_native_reach_in_transformed_cells(self):
        self.plain()
        child, inner = self.layout.create_cell("CHILD"), self.layout.create_cell("INNER")
        self.put(inner, "M1", B(0, 0, 9000, 2000))
        self.put(inner, "V1", B(400, 300, 1800, 1700))
        self.put(child, "M2", pya.Path([P(0, 0), P(12000, 0), P(12000, 9000)], 3000))
        self.put(child, "WN", pya.Polygon([P(-3000, -3000), P(-3000, 12000), P(16000, 12000), P(16000, -3000)]))
        child.insert(pya.CellInstArray(inner.cell_index(), T(1, True, 1000, -1000),
                                       pya.Vector(3000, 0), pya.Vector(0, 12000), 3, 2))
        places = [T(0, False, 0, 0), T(1, False, 60000, 0), T(2, True, 0, 60000), T(3, True, 60000, 60000)]
        for place in places:
            self.top.insert(pya.CellInstArray(child.cell_index(), place))
        self.top.insert(pya.CellInstArray(child.cell_index(), T(0, False, 0, -40000),
                                          pya.Vector(25000, 0), pya.Vector(), 3, 1))
        self.put(self.top, "M1", B(-5000, -50000, 90000, 90000))
        self.attach(pya.DBox(-10, -50, 95, 90))
        spots = [t * P(1500, 700) for t in places] + [t * P(4500, 1000) for t in places] + [P(26500, -39300)]
        for spot in spots:
            point = spot.to_dtype(self.layout.dbu)
            native, found = self.native(point), overlap.candidates(self.view, point, self.ed)
            keys = {row.key for row in found}
            self.assertEqual(len(keys), len(found))
            self.assertGreater(len(native), 3)
            self.assertLessEqual(native, keys)
            # In addition, the placed cells above the shapes can be chosen.
            self.assertTrue(all(row.path.is_cell_inst() for row in found if row.key not in native))
            self.assertTrue(any(row.path.is_cell_inst() for row in found))
            for row in found:
                self.view.object_selection = [row.path]
                box = self.view.selection_bbox()
                if row.path.is_cell_inst() and row.path.path[-1].inst().is_regular_array():
                    # KLayout reports the first element only.
                    self.assertTrue(box.inside(row.outline.bbox()), row.text)
                    self.assertGreater(row.outline.area(), 2 * box.area())
                else:
                    self.assertEqual(str(box), str(row.outline.bbox()), row.text)
        self.view.clear_selection()

    def test_hidden_and_disabled_objects(self):
        self.plain()
        for layer in ("M1", "M2", "WN"):
            self.put(self.top, layer, B(-5000, -5000, 5000, 5000))
        self.put(self.top, "GC", pya.Path([P(-5000, 0), P(5000, 0)], 2000))
        self.attach(pya.DBox(-10, -10, 10, 10))
        point = pya.DPoint(1, .5)

        def layers():
            return {self.layout.get_info(p.path.layer).layer for p in overlap.candidates(self.view, point, self.ed)}

        everything = {editor.LAYERS[k][0] for k in ("M1", "M2", "WN", "GC")}
        self.assertEqual(layers(), everything)
        node = next(n for n in self.view.each_layer() if n.source_layer == editor.LAYERS["M2"][0]
                    and n.source_datatype == editor.LAYERS["M2"][1])
        node.visible = False
        self.assertEqual(layers(), everything - {editor.LAYERS["M2"][0]})
        node.visible, node.valid = True, False
        self.assertEqual(layers(), everything - {editor.LAYERS["M2"][0]})
        node.valid = True
        action = next(a for a in map(window.menu().action, window.menu().items("edit_menu.select_menu"))
                      if a.title == "Paths")
        action.trigger()
        try:
            self.assertEqual(layers(), everything - {editor.LAYERS["GC"][0]})
            self.assertEqual({k[-3] for k in self.native(point)}, {r.path.layer for r in
                             overlap.candidates(self.view, point, self.ed)})
        finally:
            action.trigger()
        self.assertEqual(layers(), everything)

    def stack(self):
        self.plain()
        for layer in ("M1", "M2", "WN"):
            self.put(self.top, layer, B(-5000, -5000, 5000, 5000))
        self.put(self.top, "M1", B(7000, -2000, 9000, 2000))
        self.attach(pya.DBox(-12, -12, 12, 12))
        self.point = pya.DPoint(1, .5)

    def test_escape_shift_and_single(self):
        self.stack()
        before = self.history()
        alone = pya.DPoint(8, 0)
        self.ask(alone)
        self.assertFalse(self.is_open())
        first, = self.selected()
        self.ask(self.point)
        self.item(1)
        self.assertTrue(picker.marks)
        self.escape()
        self.assertFalse(self.is_open() or picker.marks)
        self.assertEqual(self.selected(), [first])
        self.ask(self.point)
        second = picker.rows[0].key
        self.item(0, click=True, mods=qt.ShiftModifier)
        self.assertEqual(sorted(self.selected()), sorted([first, second]))
        self.ask(self.point)
        self.item(1, click=True)
        self.assertEqual(len(self.selected()), 1)
        kept = self.selected()
        self.ask(pya.DPoint(-9, -9))
        self.assertIn("ありません", panel.status.text)
        self.assertEqual(self.selected(), kept)
        self.assertEqual(self.history(), before)

    def test_changes_while_open(self):
        self.stack()
        self.ed.set_protection(False)
        self.view.transaction("Add")
        extra = self.put(self.top, "GC", B(-6000, -6000, 6000, 6000))
        self.view.commit()
        settle()
        panel.tick()
        self.ask(self.point)
        row = next(r for r in picker.rows if r.path.layer == self.layout.find_layer(*editor.LAYERS["GC"]))
        window.cm_undo()
        settle()
        self.assertFalse(self.is_open())
        # Even an event that was already on its way must not select it.
        picker.view = self.view
        picker.accept(row)
        self.assertFalse(self.view.has_selection())
        self.assertIn("変わりました", panel.status.text)
        panel.tick()
        self.ask(self.point)
        self.assertTrue(self.is_open())
        window.create_layout("TR-1um", 1)
        settle()
        self.assertFalse(self.is_open())
        window.close_current_view()
        settle()
        picker.watch()
        self.assertEqual(window.current_view(), self.view)
        self.show(pya.DBox(-12, -12, 12, 12))
        self.ask(self.point)
        self.assertTrue(self.is_open())
        window.create_layout("TR-1um", 0)
        window.close_current_view()
        settle()
        self.assertFalse(picker.rows and self.is_open())

    def test_close_file_while_open(self):
        self.stack()
        window.create_layout("TR-1um", 1)  # The one that stack() closes at the end.
        window.select_view(window.index_of(self.view))
        settle()
        self.show(pya.DBox(-12, -12, 12, 12))
        self.ask(self.point)
        self.assertTrue(self.is_open())
        window.close_current_view()
        settle()
        self.assertFalse(self.is_open() or picker.rows or picker.marks)
        wait(200)

    def test_speed(self):
        """A dense stack, for reference. The limit leaves room for other load."""
        import time
        self.plain()
        cell = self.layout.create_cell("DENSE")
        for i in range(30):
            for layer in ("M1", "M2", "WN"):
                self.put(cell, layer, B(-5000 - i * 50, -5000, 5000, 5000 + i * 50))
        for i in range(100):
            self.top.insert(pya.CellInstArray(cell.cell_index(), T(20000 * i, 0)))
        self.attach(pya.DBox(-12, -12, 12, 12))
        times = []
        for _ in range(5):
            start = time.perf_counter()
            self.assertEqual(len(overlap.candidates(self.view, pya.DPoint(1, .5), self.ed)), 91)
            times.append(time.perf_counter() - start)
        print(f"91 candidates in {sorted(times)[2] * 1000:.1f} ms", flush=True)
        self.assertLess(sorted(times)[2], .5)

    # The ordinary click

    def boxes(self, *shapes, current="CO"):
        """Shapes on layers, attached, with a current layer that none of them has."""
        self.plain()
        for layer, shape in shapes:
            self.put(self.top, layer, shape)
        self.attach(pya.DBox(-12, -12, 12, 12))
        self.current(current)

    def current(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node

    def layers(self):
        """The layers of the selection, or of the list if there is one."""
        paths = [r.path for r in picker.rows] if self.is_open() else self.view.object_selection
        names = {v: k for k, v in editor.LAYERS.items()}
        infos = [self.layout.get_info(p.layer) for p in paths]
        return self.is_open(), sorted(names[i.layer, i.datatype] for i in infos)

    def test_click_asks_only_when_unclear(self):
        square = B(-5000, -5000, 5000, 5000)
        # 1.4 and 1.6 times the area of the smaller one.
        for width, expected in ((14000, (True, ["AN", "WN"])), (16000, (False, ["AN"]))):
            with self.subTest(width=width):
                self.boxes(("AN", square), ("WN", B(-5000, -5000, -5000 + width, 5000)))
                self.click(pya.DPoint(1, .5))
                self.assertEqual(self.layers(), expected)

    def test_click_prefers_the_current_layer(self):
        square = B(-5000, -5000, 5000, 5000)
        self.boxes(("M1", square), ("M2", square), ("WN", square))
        for layer, expected in (("CO", (True, ["M1", "M2", "WN"])), ("M2", (False, ["M2"])), ("WN", (False, ["WN"]))):
            self.current(layer)
            self.click(pya.DPoint(1, .5))
            self.assertEqual(self.layers(), expected)
            picker.close()

    def test_zoom_in_to_separate(self):
        """1 µm apart: a few pixels from far away, clearly apart from near."""
        self.boxes(("M1", B(-6000, -3000, -500, 3000)), ("M2", B(500, -3000, 6000, 3000)))
        point = pya.DPoint(0, 0)
        self.view.zoom_box(pya.DBox(-80, -80, 80, 80))
        settle()
        self.click(point)
        self.assertEqual(self.layers(), (True, ["M1", "M2"]))
        picker.close()
        self.view.zoom_box(pya.DBox(-3, -3, 3, 3))
        settle()
        self.click(pya.DPoint(-.52, 0))
        self.assertEqual(self.layers(), (False, ["M1"]))

    def test_wire_pieces_and_via(self):
        """One net on one layer is no question. A via wins over the wires below it."""
        self.plain()
        for layer, net, box in (("M1", "A", B(-10000, -1500, 1500, 1500)), ("M1", "A", B(-1500, -1500, 10000, 1500)),
                                ("M2", "A", B(-1500, -1500, 1500, 10000))):
            editor.put(self.top, net, {layer: pya.Region(box)})
        self.put(self.top, "V1", B(-700, -700, 700, 700))
        self.attach(pya.DBox(-12, -12, 12, 12))
        self.current("WN")
        self.click(pya.DPoint(0, 0))
        self.assertEqual(self.layers(), (False, ["V1"]))
        self.click(pya.DPoint(-6, 0))
        self.assertEqual(self.layers(), (False, ["M1"]))

    def test_device_counts_as_one(self):
        """On its gate, a contact or nothing at all: a click takes the whole device."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ed = panel.generate(Path(examples.make(folder.name)["inv"]))
        self.addCleanup(window.close_current_view)
        self.view, self.top, self.layout = self.ed.view, self.ed.top, self.ed.top.layout()
        self.addCleanup(self.view.set_config, "edit-top-level-selection", "false")
        self.view.set_config("edit-top-level-selection", "true")  # The default of Penguin
        inst = next(i for i in self.top.each_inst() if overlap.schematic.instance_name(i) == "M7")
        box = inst.dbbox()
        self.show(box.enlarged(10))
        for x in range(1, 6):
            for y in range(1, 6):
                self.view.clear_selection()
                self.click(pya.DPoint(box.left + box.width() * x / 6, box.bottom + box.height() * y / 6))
                self.assertFalse(self.is_open(), [r.text for r in picker.rows])
                path, = self.view.object_selection
                self.assertTrue(path.is_cell_inst())
                self.assertEqual((path.path_length(), path.path[0].inst()), (1, inst))
        # Who turns that off wants the inside, here a contact.
        self.view.set_config("edit-top-level-selection", "false")
        layer = self.layout.find_layer(*editor.LAYERS["CO"])
        contact = next(pya.Region(self.top.begin_shapes_rec_touching(layer, inst.bbox())).each())
        self.click(contact.bbox().center().to_dtype(self.layout.dbu))
        paths = [r.path for r in picker.rows] if self.is_open() else self.view.object_selection
        self.assertTrue(paths and all(not p.is_cell_inst() or p.path_length() > 1 for p in paths), panel.status.text)

    def test_shift_escape_and_drag(self):
        square = B(-5000, -5000, 5000, 5000)
        self.boxes(("AN", square), ("WN", square), ("M1", B(7000, -2000, 9000, 2000)))
        alone, point = pya.DPoint(8, 0), pya.DPoint(1, .5)
        before = self.history()
        self.click(alone)
        first = self.selected()
        self.assertEqual(len(first), 1)
        self.click(point)
        self.assertTrue(self.is_open())
        self.escape()
        self.assertEqual(self.selected(), first)
        self.click(point, mods=qt.ShiftModifier)
        chosen = picker.rows[0].key
        self.item(0, click=True)
        self.assertEqual(sorted(self.selected()), sorted([*first, chosen]))
        # Shift adds the object that a click would take.
        self.click(point)
        self.item(0, click=True)
        self.click(alone, mods=qt.ShiftModifier)
        self.assertEqual(sorted(self.selected()), sorted([*first, chosen]))
        # Holding the button does nothing by itself, and a drag is a selection box.
        self.view.clear_selection()
        self.mouse(ev.MouseMove, point)
        self.mouse(ev.MouseButtonPress, point, qt.LeftButton, qt.LeftButton)
        wait(600)
        self.assertFalse(self.is_open())
        self.mouse(ev.MouseButtonRelease, point, qt.LeftButton)
        self.assertTrue(self.is_open())
        picker.close()
        self.view.clear_selection()
        start, end = pya.DPoint(-11, -11), pya.DPoint(6, 6)
        self.mouse(ev.MouseMove, start)
        self.mouse(ev.MouseButtonPress, start, qt.LeftButton, qt.LeftButton)
        for at in (point, end):
            self.mouse(ev.MouseMove, at, held=qt.LeftButton)
        self.mouse(ev.MouseButtonRelease, end, qt.LeftButton)
        self.assertFalse(self.is_open())
        self.assertEqual(len(self.selected()), 2)
        # An empty place clears the selection as before.
        self.click(pya.DPoint(-11, 11))
        self.assertEqual(self.selected(), [])
        self.assertEqual(self.history(), before)

    def test_space_steps_from_the_chosen_object(self):
        self.boxes(("AN", B(-2000, -2000, 2000, 2000)), ("WN", B(-9000, -9000, 9000, 9000)))
        self.click(pya.DPoint(1, .5))
        self.assertEqual(self.layers(), (False, ["AN"]))
        window.menu().action("@secrets.select_next_item").trigger()
        settle()
        self.assertEqual(self.layers(), (False, ["WN"]))

    def test_hover_shows_what_a_click_takes(self):
        self.boxes(("WN", B(-9000, -9000, 9000, 9000)), ("AN", B(-2000, -2000, 2000, 2000)))
        for point in (pya.DPoint(1, .5), pya.DPoint(1.9, 0), pya.DPoint(6, 6)):
            self.mouse(ev.MouseMove, point)
            wait(300)
            shown = [overlap.describe(p) for p in self.view.each_object_selected_transient()]
            if picker.hint:
                self.assertEqual(shown, [])
                shown = [r.key for r in overlap.candidates(self.view, point, self.ed)
                         if str(r.outline) == str(picker.hinted.outline)]
            self.click(point)
            self.assertEqual(shown, self.selected(), point)
            self.assertFalse(picker.hint)

    def test_nand(self):
        """100 clicks anywhere on a routed NAND: the list is the exception."""
        import random
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ed = panel.generate(Path(examples.make(folder.name)["nand"]))
        self.addCleanup(window.close_current_view)
        self.view, self.top, self.layout = self.ed.view, self.ed.top, self.ed.top.layout()
        self.addCleanup(self.view.set_config, "edit-top-level-selection", "false")
        self.view.set_config("edit-top-level-selection", "true")
        panel.call(channels.place_and_route, panel)
        box, rnd = self.top.dbbox(), random.Random(7)
        for scale in (1, 3):
            asked = done = 0
            while done < 100:
                point = pya.DPoint(rnd.uniform(box.left, box.right), rnd.uniform(box.bottom, box.top))
                half = box.width() * .55 / scale
                if scale > 1 or not done:
                    self.show(box.enlarged(5) if scale == 1 else pya.DBox(point, point).enlarged(half))
                # The pixel under the pointer, not the exact point.
                at = self.position(point)
                ratio = self.view.viewport_width() / self.canvas.width
                point = self.view.viewport_trans().inverted() * pya.DPoint(
                    at.x * ratio, (self.canvas.height - 1 - at.y) * ratio)
                if not overlap.candidates(self.view, point, self.ed):
                    continue
                done += 1
                self.view.clear_selection()
                self.click(point)
                asked += self.is_open()
                if not self.is_open():
                    path, = self.view.object_selection
                    self.assertEqual(path.path_length(), int(path.is_cell_inst()), overlap.describe(path))
                picker.close()
            print(f"NAND at {scale}x: the list came {asked} times in 100 clicks", flush=True)
            self.assertLessEqual(asked, 10)

    def test_right_button_and_other_tools(self):
        self.stack()
        view = self.view.box()
        for button in (qt.RightButton, qt.MiddleButton):
            self.mouse(ev.MouseButtonPress, self.point, button, button)
            wait(100)
            self.assertFalse(self.is_open())
            self.mouse(ev.MouseMove, self.point, held=button, dx=40)
            self.mouse(ev.MouseButtonRelease, self.point, button, dx=40)
            self.assertNotEqual(self.view.box(), view, button)
            self.view.zoom_box(pya.DBox(-12, -12, 12, 12))
            settle()
        for mode in ("path", "box", "polygon", "move", "partial"):
            self.view.switch_mode(mode)
            settle()
            before = self.history()
            self.mouse(ev.MouseMove, self.point)
            self.mouse(ev.MouseButtonPress, self.point, qt.LeftButton, qt.LeftButton)
            wait(100)
            self.assertFalse(self.is_open(), mode)
            self.mouse(ev.MouseButtonRelease, self.point, qt.LeftButton)
            window.menu().action(ACTION).trigger()
            settle()
            self.assertFalse(self.is_open(), mode)
            self.assertIn("Select", panel.status.text)
            self.view.cancel()
            self.assertEqual(self.history(), before)

    def test_shortcut_is_free(self):
        # With the settings of the PDK, see test_pdk_keys.
        self.assertEqual(keys.shortcuts()["W"], [ACTION])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Overlap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Overlap selection failed")
