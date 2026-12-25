# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen native edits of a definition shared by two schematic instances."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, snap_marks, stock_preview, ui, verify

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import draw
import examples
import test_stock_gui as gui

# These checks read the aids that are off by default.
ui.panel.details.checked = True

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region
panel, hooks = ui.panel, stock_preview.hooks


class StockHierarchy(unittest.TestCase):
    mouse, mode, command, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        if os.environ.get("PENGUIN_RESULTS"):
            root = Path(os.environ["PENGUIN_RESULTS"])
            root.mkdir(parents=True, exist_ok=True)
            gui.results = Path(tempfile.mkdtemp(prefix="stock-hierarchy-", dir=root))
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.project = schematic.read(examples.make(folder.name)["hierarchy"])

    def fixture(self, *, vertex=False, pads=False, obstacle="Y", peer=False, conflict=False, group=False, root_only=False):
        cv = gui.window.create_layout("TR-1um", 1)
        self.addCleanup(gui.window.close_current_view)
        self.view = gui.window.current_view()
        self.addCleanup(self.view.cancel)
        layout = cv.layout()
        self.root = layout.create_cell(self.project["cell"])
        cv.cell = self.root
        schematic.apply(self.root, self.project)
        blocks = schematic._instances(self.root, self.project)
        x1, x2 = (blocks["pg1:" + name + ":block"] for name in ("x1", "x2"))
        x1.trans = T(3, False, -500000, 500000)
        x2.trans = T(1, True, 500000, 500000)
        if obstacle == "sibling":
            # Both moved copies overlap each other only near child x=112.
            x2.trans = T(1, True, -500000, 276000)
        self.one, self.two = x1.trans, x2.trans
        self.cell = x1.cell
        self.assertEqual(x2.cell, self.cell)
        left = B(85000, 98000, 91000, 102000)
        if vertex:
            left = pya.Polygon([P(85000, 98000), P(85000, 102000), P(88000, 105000),
                                P(91000, 102000), P(91000, 98000)])
        editor.put(self.cell, "A", {"M1": R(left)})
        self.hit = B(109000, 98000, 115000, 102000)
        if pads:
            # The two parent pads limit the same local right edge to
            # 107.5 and 107.4 µm, despite opposite placement directions.
            for trans, x in ((self.two, 121500), (self.one, 121400)):
                metal = trans * B(x, 55000, x + 90000, 145000)
                for layer in ("M1", "M2"):
                    editor.put(self.root, "GND", {layer: R(metal)})
                for layer, inset in (("PO", 5000), ("V1", 15000)):
                    self.root.shapes(layout.layer(*editor.LAYERS[layer])).insert(metal.enlarged(-inset))
        elif obstacle and obstacle != "sibling":
            editor.put(self.root, obstacle, {"M1": R(self.two * self.hit)})
        elif obstacle == "":
            self.root.shapes(layout.layer(*editor.LAYERS["M1"])).insert(self.two * self.hit)
        if peer:
            editor.put(self.root, "GND", {"M1": R(self.one * self.hit)})
        if conflict == "tether":
            editor.put(self.root, "A", {"M1": R(self.one * B(80000, 98000, 85000, 102000))})
        elif conflict == "contact":
            editor.put(self.root, "A", {"M1": R(self.one * B(107700, 98000, 115000, 102000))})
        elif conflict:
            editor.put(self.root, "GND", {"M1": R(self.one * B(96000, 98000, 100300, 102000))})
        if group:
            shapes = self.cell.shapes(layout.layer(*editor.LAYERS["M2"]))
            wire = shapes.insert(B(85000, 104000, 91000, 108000))
            wire.set_property(editor.NET, editor.PREFIX + "A")
            wire.set_property(91, "group")
            if not pads:
                editor.put(self.root, "GND", {"M2": R(self.one * B(109500, 104000, 115000, 108000))})
        self.parent = panel.add_editor(self.view, self.root, self.project)
        if root_only:
            self.assertIs(panel.ed, self.parent)
            return
        panel.scope.currentText = self.cell.name
        panel.buttons["Edit cell"].click()
        self.ed = panel.ed
        self.assertIs(self.ed.parent, self.parent)
        self.view.zoom_box(pya.DBox(80, 88, 120, 112))
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = True
        gui.settle()
        panel.tick()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.before = verify.revision(self.root)
        self.original = self.state()
        self.order = [str(s) for s in self.cell.shapes(layout.layer(*editor.LAYERS["M1"])).each()]
        gui.record(case=self._testMethodName, original=self.before, x1=str(self.one), x2=str(self.two))

    def state(self):
        layout = self.root.layout()
        return {cell.name: (cell.prop_id,
                            sorted((inst.cell_index, str(inst.cell_inst), inst.prop_id)
                                   for inst in cell.each_inst()),
                            sorted((layer, str(s), s.prop_id) for layer in layout.layer_indexes()
                                   for s in cell.shapes(layer).each()))
                for cell in layout.each_cell()}

    def start(self, point=(88, 100)):
        if point == (88, 100):
            self.mode("select")
            self.mouse(*point)
            self.assertEqual(self.view.selection_size(), 1)
            self.mode("move")
        else:
            self.mode("partial")
        self.mouse(*point)

    def hover(self, point, rule=""):
        self.mouse(*point, click=False)
        status = panel.status.text
        self.assertIs(hooks.ed, self.ed, status)
        self.assertNotIn("unavailable", status)
        self.assertNotIn("snapped", status)
        self.assertEqual(verify.revision(self.root), self.before)
        gui.record(status=status, markers=len(hooks.markers), revision=self.before)
        if not rule:
            self.assertFalse(hooks.faults, status)
            self.assertFalse(hooks.markers, status)
            return
        self.assertTrue(hooks.faults, status)
        fault = hooks.faults[0]
        self.assertEqual(fault.rule, rule, status)
        if rule != "INVALID":
            self.assertIn(self.root.name + "/x2", status)
            self.assertTrue(self.hit.enlarged(1).touches(fault.box), str(fault.box))
        if rule == "SHORT":
            self.assertEqual(fault.nets, ("MID", "Y"))
        return fault

    def cancel(self):
        self.key(gui.qt.Key_Escape)
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.markers)
        self.assertEqual(verify.revision(self.root), self.before)

    def reject(self, point):
        self.mouse(*point)
        self.assertFalse(self.view.is_transacting())
        self.assertTrue(self.parent.guard.vetoed)
        # Undo may reorder GDS records. Compare every object and property
        # with multiplicity, preserving both occurrence transforms.
        self.assertEqual(self.state(), self.original)
        order = [str(s) for s in self.cell.shapes(self.cell.layout().layer(*editor.LAYERS["M1"])).each()]
        gui.record(vetoed=True, restored=True, serialized=verify.revision(self.root), reordered=order != self.order)
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.markers)
        panel.tick()
        self.key(gui.qt.Key_Escape)

    def accept(self, point):
        self.mouse(*point)
        self.assertFalse(self.parent.guard.vetoed, self.parent.rejected)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        after = verify.revision(self.root)
        self.assertNotEqual(after, self.before)
        gui.record(committed=after)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.root), self.before)
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.root), after)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.root), self.before)
        panel.tick()

    def test_caller_change_during_transaction(self):
        self.fixture(root_only=True)
        other = self.cell.layout().create_cell("ROOT_B")
        point = P(88000, 100000)
        editor.put(other, "Y", {"M2": R(B(point, point).enlarged(4000))})
        project = schematic.child_project(self.project, self.cell.name)
        landing = editor.snapshot(self.cell, project).via(point)
        placement = pya.CellInstArray(self.cell.cell_index(), T())

        def probe():
            return editor.snapshot(other, None).probe("M2", point)

        def history():
            manager = gui.window.manager()
            return manager.has_undo(), manager.has_redo()

        original = self.state(), history()
        self.view.transaction("place and edit child")
        other.insert(placement)
        editor.put(self.cell, "A", landing)
        self.view.commit()
        self.assertEqual(probe(), {"Y"})
        self.assertIn("ROOT_B", self.parent.rejected)
        self.assertEqual((self.state(), history()), original)

        # Sharing the unchanged definition is safe. Removing the outside
        # caller and editing the definition together requires a separate retry.
        self.view.transaction("place unchanged child")
        other.insert(placement)
        self.view.commit()
        shared = self.state(), history()
        self.assertNotEqual(shared[0], original[0])
        self.view.transaction("detach and edit")
        other.clear_insts()
        editor.put(self.cell, "A", landing)
        self.view.commit()
        self.assertEqual((self.state(), history()), shared)
        gui.window.cm_undo()
        self.assertEqual(self.state(), original[0])
        self.view.transaction("retry via")
        editor.put(self.cell, "A", landing)
        self.view.commit()
        accepted = self.state()
        self.assertNotEqual(accepted, original[0])
        gui.window.cm_undo()
        self.assertEqual(self.state(), original[0])
        gui.window.cm_redo()
        self.assertEqual(self.state(), accepted)
        self.assertEqual(probe(), {"Y"})

    def test_newly_reachable_shared_cell(self):
        self.fixture(root_only=True)
        layout = self.root.layout()
        other, unit = (layout.create_cell(name) for name in ("ROOT_B", "UNIT"))
        point = P(88000, 100000)
        pad = R(B(point, point).enlarged(4000))
        editor.put(other, "Y", {"M2": pad})
        editor.put(unit, "A", {"M1": pad})
        placement = pya.CellInstArray(unit.cell_index(), T())
        other.insert(placement)
        landing = editor.snapshot(unit, None).via(point)
        before = self.state()
        self.view.transaction("import and edit shared unit")
        self.root.insert(placement)
        editor.put(unit, "A", landing)
        self.view.commit()
        self.assertIn("ROOT_B", self.parent.rejected)
        self.assertEqual(self.state(), before)
        self.assertEqual(editor.snapshot(other, None).probe("M2", point), {"Y"})

    def test_external_move(self):
        self.fixture()
        layout = self.cell.layout()
        outer, row = (layout.create_cell(name) for name in ("ROOT_B", "ROW"))
        outer.insert(pya.CellInstArray(row.cell_index(), T()))
        row.insert(pya.CellInstArray(self.cell.cell_index(), T(1, True, 0, 0)))
        self.original = self.state()
        for cancel in (True, False):
            self.start()
            self.mouse(88, 107, click=False)
            self.assertEqual(hooks.faults[0].rule, "UNSUPPORTED")
            self.assertIn("ROOT_B", panel.status.text)
            if cancel:
                self.cancel()
            else:
                self.reject((88, 107))
            self.assertEqual(self.state(), self.original)

    def test_move(self):
        self.fixture()
        self.start()
        self.hover((110, 100), "SHORT")
        self.hover((88, 107))
        self.hover((110, 100), "SHORT")
        self.cancel()
        self.start()
        self.hover((110, 100), "SHORT")
        self.reject((110, 100))
        self.start()
        self.hover((88, 107))
        self.accept((88, 107))
        self.start()
        self.hover((110, 100), "SHORT")
        self.cancel()

    def shared(self, point):
        self.mouse(*point, click=False)
        status = panel.status.text
        self.assertIn("Shared Δx", status)
        # The snap avoided the spacing rule of x2, so nothing speaks of a violation.
        self.assertNotIn("M1.S1", status)
        self.assertTrue(hooks.guides)
        self.assertFalse(hooks.faults)
        self.assertEqual(self.state(), self.original)
        gui.record(status=status)

    def test_keep_requested_contact(self):
        self.fixture(conflict="contact")
        self.start()
        # Closer trials still violate x2. Report the first step clearing it.
        self.hover((104.9, 100), "M1.S1")
        self.assertIn(f"At Δ (-0.3, 0) µm · Parent {self.root.name}/x1 · M1 breaks requested contact",
                      panel.status.text)
        self.hover((104.7, 100), "M1.S1")
        status = panel.status.text
        self.assertIn("No shared snap within range · At Δ (-0.1, 0) µm · "
                      f"Parent {self.root.name}/x1 · M1 breaks requested contact with M1", status)
        self.assertIn(f"Parent {self.root.name}/x2 · M1.S1 space 1.3 < 1.4 µm · Δ ≥ 0.1 µm", status)
        self.assertFalse(hooks.guides)
        self.reject((104.7, 100))
        self.start()
        # Explicitly retry at the legal spacing boundary of x1.
        self.hover((103.3, 100))
        self.assertNotIn("No shared snap", panel.status.text)
        self.accept((103.3, 100))

    def test_conflicting_placements(self):
        self.fixture(conflict=True)
        self.start()
        first = None
        for name in ("x1", "x2"):
            context = panel.context
            context.choice.currentIndex = next(i for i, item in enumerate(context.items)
                                               if item.path.endswith("/" + name))
            self.assertEqual(context.current().transform.is_mirror(), name == "x2")
            self.assertTrue(context.markers)
            self.mouse(88, 100, click=False)
            self.hover((104.7, 100), "M1.S1")
            self.assertIn("Δ ≥ 0.1 µm", panel.status.text)
            self.assertIn("No shared snap", panel.status.text)
            self.assertIn(self.root.name + "/x1", panel.status.text)
            self.assertFalse(hooks.guides)
            self.assertEqual(self.state(), self.original)
            if first is None:
                first = panel.status.text
            self.assertEqual(panel.status.text, first)
        self.reject((104.7, 100))

    def group_move(self):
        self.mode("select")
        self.mouse(88, 100)
        one, = self.view.object_selection
        self.mouse(88, 106)
        two, = self.view.object_selection
        self.view.object_selection = [one, two]
        self.mode("move")
        self.mouse(88, 100)

    def test_shared_pad_conflict(self):
        self.fixture(group=True, pads=True, conflict=True)
        self.group_move()
        self.mouse(104.7, 100, click=False)
        self.assertIn("No shared snap", panel.status.text)
        self.assertIn("M1.S1", panel.status.text)
        self.assertTrue(any(f.rule == "M1P.M1" for f in hooks.faults))
        self.assertFalse(hooks.guides)
        self.reject((104.7, 100))

    def test_shared_pad_tether(self):
        self.fixture(pads=True, conflict="tether")
        self.start()
        self.mouse(104.7, 100, click=False)
        self.assertIn("No shared snap", panel.status.text)
        self.assertIn("M1P.M1", panel.status.text)
        self.assertIn(f"Parent {self.root.name}/x1 · M1 breaks existing contact with M1", panel.status.text)
        self.reject((104.7, 100))

    def test_shared_pad_partial(self):
        self.fixture(pads=True)
        self.start((91, 100))
        self.mouse(107.7, 100, click=False)
        self.assertIn("Shared Δx", panel.status.text)
        self.assertFalse(hooks.faults)
        preview, = hooks.move.final[2].values()
        self.assertEqual(preview.bbox(), B(85000, 98000, 107400, 102000))
        self.accept((107.7, 100))

    def test_shared_pad_move(self):
        self.check_group(pads=True)

    def test_shared_move(self):
        self.check_group(pads=False)

    def check_group(self, pads):
        self.fixture(group=True, pads=pads)
        self.group_move()
        self.hover((104, 100))
        self.mouse(104.7, 100, click=False)
        status = panel.status.text
        self.assertIn("Shared Δx", status)
        self.assertIn("snapped", status)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(hooks.faults)
        # The metal that holds the shapes is in the parent. The dimension shows it in the edited cell.
        gap, = [m for m in hooks.guides if isinstance(m, snap_marks.Gap)]
        self.assertEqual((gap.value, gap.a.x), ("14", 107.4) if pads else ("2", 107.5))
        preview = {key[0]: poly.bbox() for key, poly in hooks.move.final[2].items()}
        self.mouse(104.7, 100)
        self.assertFalse(self.parent.guard.vetoed, self.parent.rejected)
        for layer, y in (("M1", 98000), ("M2", 104000)):
            right = 107400 if pads else 107500
            expected = B(right - 6000, y, right, y + 4000)
            self.assertEqual(preview[layer], expected)
            shapes = self.cell.shapes(self.cell.layout().find_layer(*editor.LAYERS[layer]))
            shape, = [s for s in shapes.each() if s.bbox() == expected]
            if layer == "M2":
                self.assertEqual(shape.property(91), "group")
        for ed in (self.ed, self.parent):
            current = editor.snapshot(ed.top, ed.project)
            self.assertTrue(current.same_inputs(ed.base))
            self.assertEqual(set(current.report(True)), set(ed.base.report(True)))
        after = self.state()
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)

    def test_edge_spacing_and_short(self):
        self.fixture()
        self.start((91, 100))
        self.shared((107.7, 100))
        self.hover((107.6, 100))
        self.hover((110, 100), "SHORT")
        self.reject((110, 100))
        self.start((91, 100))
        self.shared((107.7, 100))
        self.accept((107.7, 100))

    def test_vertex(self):
        self.fixture(vertex=True)
        self.start((88, 105))
        self.hover((112, 100), "SHORT")
        self.hover((88, 102))
        self.hover((112, 100), "SHORT")
        self.reject((112, 100))
        self.start((88, 105))
        self.hover((88, 102))
        self.accept((88, 102))

    def test_both_siblings(self):
        self.fixture(peer=True)
        self.start()
        self.mouse(110, 100, click=False)
        self.assertEqual({(f.nets, f.message.split(" · ")[0]) for f in hooks.faults if f.rule == "SHORT"},
                         {(("A", "GND"), "Parent " + self.root.name + "/x1"),
                          (("MID", "Y"), "Parent " + self.root.name + "/x2")}, panel.status.text)
        self.reject((110, 100))

    def test_direct_sibling_contact(self):
        self.fixture(obstacle="sibling")
        self.start()
        self.hover((104, 100))
        self.mouse(110, 100, click=False)
        self.assertTrue(hooks.faults, panel.status.text)
        short = hooks.faults[0]
        self.assertEqual((short.rule, short.nets), ("SHORT", ("A", "MID")))
        self.assertIn(self.root.name + "/x1", short.message)
        self.assertIn(self.root.name + "/x2", short.message)
        self.assertTrue(B(111000, 98000, 113000, 102000).contains(short.box.center()), str(short.box))
        self.reject((110, 100))

    def test_parent_undo_redo(self):
        self.fixture()
        original = self.before
        # A root edit can be undone while the same child stays on screen.
        a, b = self.two * P(109000, 105000), self.two * P(115000, 109000)
        draw.box(self.parent, "Y", "M1", a, b)
        changed = verify.revision(self.root)
        self.assertNotEqual(changed, original)
        self.hit = B(109000, 105000, 115000, 109000)
        for action, fault in (("cm_undo", ""), ("cm_redo", "SHORT")):
            self.command(action)
            panel.tick()
            self.before = changed if fault else original
            self.start()
            self.hover((110, 107), fault)
            self.cancel()

    def test_stale_parent(self):
        self.fixture()
        self.start()
        self.hover((110, 100), "SHORT")
        original = self.parent.project
        self.parent.project = dict(original, pending=["sibling pin change"])
        try:
            fault = self.hover((110.01, 100), "INVALID")
            self.assertIn("まだ反映していない回路図の変更があります", fault.message)
            self.assertIsNone(hooks.move.cache)
        finally:
            self.parent.project = original
        self.hover((110, 100), "SHORT")
        self.cancel()

    def test_post_edit_short(self):
        self.fixture()
        panel.mode.currentText = "Post Edit"
        self.assertEqual(self.parent.mode, "Post Edit")
        self.start((91, 100))
        self.hover((107.7, 100))
        self.hover((110, 100), "SHORT")
        self.reject((110, 100))

    def test_metal_without_a_net(self):
        self.fixture(obstacle="")
        self.start()
        # The parent metal without a net joins the net that reaches it.
        self.hover((110, 100))
        self.accept((110, 100))

    def test_same_net(self):
        self.fixture(obstacle="MID")
        self.start()
        self.hover((110, 100))
        self.accept((110, 100))

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StockHierarchy)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Shared definition move previews failed")
