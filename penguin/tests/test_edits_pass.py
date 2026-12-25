# SPDX-License-Identifier: GPL-3.0-or-later
"""Every edit after placing passes in the default mode, whatever short or violation it makes.

Only new drawing is stopped. The menus, the dock and the cell of a block count as well.
"""
# penguin: default mode
# penguin: default devices
import os
from pathlib import Path
import sys
import tempfile

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
from circuit_drawing import Drawing, app, main, panel, pya, qt, schematic, window
from penguin import explain_layout, open_edits, placement, rebuild


class EditsPass(Drawing):
    example = "inv"

    def setUp(self):
        type(self).folder = Path(tempfile.mkdtemp(prefix="edits-", dir=os.environ.get("PENGUIN_RESULTS")))
        super().setUp()

    def draw(self):
        """The inverter of the guide."""
        self.zoom(-32, -14, 32, 62)
        self.place(M7=(1, 38), M2=(1, 0))
        self.box((.5, 2.5), (1.5, 32), layer="GC")
        self.box((-1, 18.5), (1.5, 21.5), layer="GC")
        self.instance("cont_g", -1, 20)
        self.box((-16, 25), (12, 51), layer="WN")
        self.instance("cont_n", -9, 38)
        self.instance("cont_p", -9, 0)
        self.path((-23, 20), (-1, 20))
        self.path((13, 20), (3, 20))
        self.path((3, 0), (3, 38))
        self.path((-23, 40), (-23, 38), (-1, 38))
        self.path((-23, 0), (-1, 0))
        self.assertFalse(panel.require().issues)

    def rules(self):
        return {v.rule for v in panel.require().issues}

    def back(self, before):
        """One Undo is enough."""
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(self.revision, before, panel.status.text)
        self.assertFalse(panel.passing.frames)

    def command(self, symbol, **values):
        """Run a menu entry. A dialog is filled in and accepted like the user does."""
        timer = pya.QTimer()

        def accept(*_):
            dialog = app.activeModalWidget()
            if dialog is None:
                return
            fields = {w.objectName: w for w in dialog.findChildren()
                      if w.inherits("QLineEdit") or w.inherits("QRadioButton")}
            for name, value in values.items():
                if value is True:
                    fields[name].checked = True
                else:
                    fields[name].text = value
            dialog.accept()

        timer.timeout += accept
        timer.start(50)
        try:
            self.menu(symbol)
        finally:
            timer.stop()

    def edited(self, name, before, rule=None):
        self.assertNotEqual(self.revision, before, f"{name} was refused: {panel.status.text}")
        self.ready()
        if rule:
            self.assertIn(rule, self.rules(), name)
            self.assertTrue(panel.passing.frames, name)

    def take(self, *points):
        self.tool("select")
        self.key(qt.Key_Escape)
        for i, (x, y) in enumerate(points):
            self.hover(x, y)
            mods = qt.ShiftModifier if i else qt.NoModifier
            for kind, held in ((pya.QEvent.MouseButtonPress, qt.LeftButton), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
                self.send(kind, x, y, qt.LeftButton, held, mods)
        self.pause(.3)
        self.assertEqual(self.view.selection_size(), len(points), points)

    def swap(self):
        panel.buttons["Place"].click()
        dialog = panel.placement
        for i in range(2):
            dialog.units.item(i).setSelected(True)
        dialog.swap.click()
        dialog.dialog.hide()

    def show(self, path):
        self.close()
        self.ed = panel.generate(path)
        self.view = self.ed.view
        self.pause()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")

    def edit(self, cell):
        panel.scope.currentText = cell
        panel.buttons["Edit cell"].click()
        self.pause()
        self.ed = panel.require()
        self.assertEqual(self.top.name, cell)

    def test_dock_and_menus(self):
        self.draw()
        failed = []

        def attempt(name, run, rule=None):
            before = self.revision
            try:
                run()
                self.edited(name, before, rule)
                if name == "Swap":
                    self.shot("swapped")
                self.back(before)
            except AssertionError as exc:
                failed.append(f"{name}: {exc}")
                print("REFUSED", name, "|", str(exc).split(" : ")[-1], "|", panel.require().rejected, flush=True)
                self.view.cancel()
                self.ready()
                for _ in range(6):
                    if self.revision == before:
                        break
                    self.menu("cm_undo")
                    self.ready()

        def carry(symbol, *points, to):
            self.take(*points)
            self.menu(symbol)
            self.hover(*to)
            self.click(*to)

        y, a, device = (8, 20), (-15, 20), (1, 40)

        def on(symbol, *points, **values):
            return lambda: (self.take(*points), self.command(symbol, **values))

        def copied(symbol, *points):
            def run():
                self.take(*points)
                self.menu("cm_copy")
                self.menu(symbol)
                if symbol.endswith("interactive"):
                    self.hover(-10, 10)
                    self.click(-10, 10)
                self.zoom(-32, -14, 32, 62)
            return run

        attempt("Swap", self.swap, "SHORT")
        attempt("Move by", on("cm_sel_move", y, disp_x_le="-9"), "SHORT")
        attempt("Move to", on("cm_sel_move_to", y, x_le="-1"), "SHORT")
        attempt("Move device", lambda: carry("cm_sel_move_interactive", device, to=(1, 30)))
        for symbol in ("cm_sel_rot_cw", "cm_sel_rot_ccw", "cm_sel_flip_x", "cm_sel_flip_y"):
            attempt(symbol, on(symbol, device))
        attempt("Rotate by", on("cm_sel_free_rot", y, edit="90"))
        attempt("Scale", on("cm_sel_scale", y, edit="3"))
        attempt("Paste", copied("cm_paste", device))
        attempt("Paste Interactive", copied("cm_paste_interactive", device))
        attempt("Duplicate", lambda: (self.take(device), self.menu("cm_duplicate"), self.zoom(-32, -14, 32, 62)))
        attempt("Duplicate Interactive", lambda: carry("cm_duplicate_interactive", device, to=(-5, 20)))
        attempt("Cut", on("cm_cut", device))
        attempt("Delete", on("cm_delete", y))
        for symbol, points, values in (("sel_align", (a, (3, 10)), {"h_left_rb": True}), ("sel_distribute", (a, y, (3, 10)), {"h_left_rb": True, "h_pitch": "1"}),
                                       ("sel_make_array", (device,), {"columns_le": "3"}), ("sel_size", (y,), {"": "4"}),
                                       ("sel_union", (y, (3, 10)), {}), ("sel_difference", (y, (3, 10)), {}),
                                       ("sel_intersection", (y, (3, 10)), {}),
                                       ("sel_round_corners", (y,), {"router_le": "1"}), ("sel_flatten_insts", (device,), {}),
                                       ("sel_convert_to_cell", (device,), {}), ("sel_make_cell", (device,), {"cell_name_le": "X"})):
            attempt(symbol, on("edt::" + symbol, *points, **values))

        def layer():
            self.take(a)
            tree = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "layer_tree")
            self.assertTrue(tree)
            node = next(n for n in self.view.each_layer() if n.source_layer == 20)
            it = self.view.begin_layers()
            while not it.at_end() and it.current().id() != node.id():
                it.next()
            self.view.current_layer = it
            self.command("edt::sel_change_layer")
        attempt("Change layer", layer)

        def width():
            ed = panel.require()
            self.view.transaction("Apply changes")
            schematic._instances(ed.top, ed.project)[schematic._uid("M2", 0)].change_pcell_parameter("w", 30.0)
            self.view.commit()
        attempt("PCell parameter", width)
        attempt("Partial", lambda: self.partial((3, 10), (-3, 10)), "SHORT")
        # A short is repaired by removing one of its wires. The others stay.
        clean = self.revision
        self.take(y)
        self.command("cm_sel_move", disp_x_le="-9")
        self.ready()
        self.assertIn("SHORT", self.rules())
        wires = self.top.shapes(self.top.layout().layer(13, 0)).size()
        self.take((-3, 20))
        window.menu().action("edit_menu.selection_menu.penguin_delete_route").trigger()
        self.ready()
        self.assertEqual(self.top.shapes(self.top.layout().layer(13, 0)).size(), wires - 1, panel.status.text)
        self.menu("cm_undo")
        self.back(clean)
        self.assertFalse(failed, "\n" + "\n".join(failed))

    def test_rebuild_beside_something_else(self):
        """The result screen puts a deleted device back, even if another one is there now."""
        self.draw()
        self.take((1, 0))
        self.menu("cm_delete")
        self.ready()
        self.move_device("M7", 0, -38)
        before = self.revision
        ed = panel.require()
        fault, = explain_layout.Terminals(ed.top, ed.project).faults
        rebuild.place(ed, fault.key)
        self.edited("Rebuild", before)
        self.assertFalse(explain_layout.Terminals(ed.top, ed.project).faults)
        self.assertTrue(panel.passing.frames)
        self.back(before)

    def test_together(self):
        """Units held as one may land on anything."""
        self.zoom(-60, -60, 60, 62)
        panel.buttons["Place"].click()
        dialog = panel.placement
        dialog.together.checked = True
        self.addCleanup(setattr, dialog.together, "checked", False)
        dialog.pick.click()
        self.pause()
        self.assertTrue(dialog.pickup.active, panel.status.text)
        port = self.at("port.A")
        self.hover(port.x, port.y)
        self.click(port.x, port.y)
        self.pause(.1)
        self.assertFalse(dialog.pickup.active)
        self.ready()
        self.assertFalse(list(placement.staged_units(self.ed.top, self.ed.project)), panel.status.text)

    def test_in_the_cell_of_a_block(self):
        self.show(examples.make(self.folder / "chain")["hierarchy"])
        self.zoom(-80, -70, 190, 130)
        self.place(x1=(42, 0), x2=(112, 0))
        self.edit("INV_X1")
        self.zoom(-34, -20, 34, 62)
        ground, supply = self.at("port.GND"), self.at("port.VDD")
        self.path(ground, (self.at("M2.S").x, ground.y), self.at("M2.S"))
        self.path(supply, (self.at("M7.S").x, supply.y), self.at("M7.S"))
        before = self.revision
        self.swap()
        self.edited("Swap", before, "SHORT")
        self.back(before)
        p, wire = self.body("M7"), self.at("M2.S")
        for symbol in ("cm_sel_rot_cw", "cm_duplicate", "cm_delete"):
            self.take((p.x, p.y))
            self.menu(symbol)
            self.edited(symbol, before)
            self.back(before)
            self.zoom(-34, -20, 34, 62)
        self.move_device("M7", 0, wire.y - p.y)
        self.assertIn("SHORT", self.rules())
        self.back(before)
        # The parent, with the blocks themselves.
        self.edit(self.ed.parent.top.name)
        self.zoom(-50, -35, 150, 85)
        a, b = self.at("x1/port.Y"), self.at("x2/port.A")
        self.path(a, b)
        before = self.revision
        self.swap()
        self.edited("Swap blocks", before)
        self.back(before)
        p = self.body("x2")
        self.move_device("x2", -66, 0)
        self.assertTrue(self.rules() & {"SHORT", "M1.S1"}, self.rules())
        self.back(before)

    def test_update(self):
        """A drawn wire stays where it is when the schematic moves its pin to another net."""
        def sheet(drain):
            result = examples._Sheet({"REF": "iopin", "OUT": "iopin", "GND": "iopin"})
            result.nmos(0, 0, "M1", "REF", "REF", "GND")
            result.nmos(520, 0, "M3", "OUT", "REF", "GND")
            result.nmos(260, 0, "M2", drain, "REF", "GND")
            return result
        path = self.folder / "Rewired.sch"
        self.show(sheet("OUT").write(path))
        self.zoom(-60, -60, 100, 80)
        self.place(M1=(0, 0), M2=(30, 0), M3=(60, 0))
        out, drain = self.at("port.OUT"), self.at("M2.D")
        self.path(out, (out.x, 30), (drain.x, 30), drain)
        before, project = self.revision, self.ed.project
        path.unlink()
        sheet("GND").write(path)
        panel.buttons["Update"].click()
        review = panel.eco
        review.all.click()
        review.button.click()
        self.assertFalse(review.dialog.isVisible(), review.hint.text)
        self.ready()
        self.shot("updated")
        self.assertIn("SHORT", self.rules())
        self.assertTrue(panel.passing.frames)
        self.assertNotEqual(self.ed.project, project)
        self.menu("cm_undo")
        self.ready()
        self.assertEqual((self.revision, self.ed.project), (before, project))


main(EditsPass)
