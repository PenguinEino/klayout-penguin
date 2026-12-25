# SPDX-License-Identifier: GPL-3.0-or-later
"""Select moves what is selected when it is dragged.

Runs with the klayoutrc of the PDK, in the default mode. Each drag is a press,
motions with the button held and a release on the canvas. Offscreen input: it
says nothing about a real mouse or trackpad.
"""
# penguin: default mode
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch

here = Path(__file__).resolve()
sys.path.insert(0, str(here.parent))
import real_keys
from penguin import landmarks
from circuit_drawing import D, Drawing, app, editor, panel, placement, pya, qt, schematic, window

ev, V = pya.QEvent, pya.DVector
SETTING = "sel-drag-move"
REACH = .5  # µm: the grid of 0.1 and a short snap


class Drags(Drawing):
    example = "inv"

    def setUp(self):
        self.folder = self.folder / self._testMethodName
        self.folder.mkdir()
        super().setUp()
        self.assertEqual(panel.mode.currentText, "While drawing")
        self.main = pya.Dispatcher.instance()
        self.assertEqual(self.main.get_config(SETTING), "true")
        self.addCleanup(self.main.set_config, SETTING, "true")
        self.zoom(-45, -20, 65, 65)
        self.place(M2=(20, 0), M7=(20, 34))
        self.box((40, 5), (44, 25))
        self.zoom(-45, -20, 65, 65)
        self.bar = next(b for b in map(pya.DBox.from_s, self.shapes()) if b.contains(D(42, 15)))
        self.tool("select")
        self.key(qt.Key_Escape)

    # What the user sees

    def units(self):
        return {name: inst.dtrans.disp for _, name, inst in placement.entries(self.top, self.ed.project)}

    def shapes(self, layer="M1"):
        ly = self.top.layout()
        return sorted((str(s.dbbox()) for s in self.top.shapes(ly.find_layer(*editor.LAYERS[layer])).each()))

    def port(self, name):
        uid = schematic._uid(next(p["name"] for p in self.ed.project["ports"] if p["net"] == name), "port")
        from penguin import explain_layout
        pads, labels = (explain_layout._bound(self.top, layer)[uid] for layer in (schematic._M1, schematic._PIN))
        return pads[0].dbbox().center(), labels[0].dtext.trans.disp.to_p()

    def drag(self, a, d, *, mods=qt.NoModifier, release=True):
        b = a + d
        self.send(ev.MouseMove, a.x, a.y)
        self.send(ev.MouseButtonPress, a.x, a.y, qt.LeftButton, qt.LeftButton, mods)
        for part in (.3, .7, 1):
            self.send(ev.MouseMove, a.x + d.x * part, a.y + d.y * part, held=qt.LeftButton, mods=mods)
        if release:
            self.pause(.3)
            self.send(ev.MouseButtonRelease, b.x, b.y, qt.LeftButton, mods=mods)
        self.record(drag=[str(a), str(d)], mode=self.view.mode_name())

    def near(self, went, asked, reach=REACH):
        self.assertLess((went - asked).length(), reach, f"asked {asked}, went {went}: {panel.status.text}")

    def once(self, before, name="Move"):
        """The drag was one step of the history."""
        self.committed(before)
        self.assertEqual(self.view.mode_name(), "select")
        after = self.revision
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(self.revision, before)
        self.menu("cm_redo")
        self.ready()
        self.assertEqual(self.revision, after)
        self.menu("cm_undo")
        self.ready()

    # Moving

    def test_device(self):
        at = self.body("M2")
        for d in (V(-7, -4), V(6, 0), V(1.2, 0)):
            with self.subTest(by=str(d)):
                self.assertEqual(self.pick(at.x, at.y), ["cell"])
                old, before = self.units(), self.revision
                self.drag(at, d)
                new = self.units()
                self.near(new["M2"] - old["M2"], d)
                self.assertEqual({k: v for k, v in new.items() if k != "M2"},
                                 {k: v for k, v in old.items() if k != "M2"})
                self.assertEqual(self.view.selection_size(), 1)  # Ready for the next drag
                self.once(before)
                self.key(qt.Key_Escape)

    def test_again_without_a_click(self):
        at, old = self.body("M2"), self.units()["M2"]
        self.pick(at.x, at.y)
        for d in (V(5, 0), V(0, -6)):
            self.drag(at, d)
            self.ready()
            at += d
        self.near(self.units()["M2"] - old, V(5, -6))

    def test_wire(self):
        old = self.bar
        self.assertEqual(self.pick(42, 15), [str(pya.LayerInfo(*editor.LAYERS["M1"]))])
        before = self.revision
        d = V(8, 6)
        self.assertIn(str(old), self.shapes())
        rest = [s for s in self.shapes() if s != str(old)]
        self.drag(D(42, 15), d)
        (new,) = [s for s in self.shapes() if s not in rest]
        new = pya.DBox.from_s(new)
        self.near(new.center() - old.center(), d)
        self.assertAlmostEqual(new.width(), old.width())
        self.assertAlmostEqual(new.height(), old.height())
        self.once(before)

    def test_port(self):
        pad, label = self.port("Y")
        for at in (D(pad.x - 1.3, pad.y - 1.3), D(label.x + .1, label.y + .1)):
            self.pick(at.x, at.y)
            self.assertEqual(self.view.selection_size(), 2)
            before, d = self.revision, V(3, 6)
            self.drag(at, d)
            new = self.port("Y")
            self.near(new[0] - pad, d)
            self.near(new[1] - label, d)
            self.once(before)
            self.key(qt.Key_Escape)

    def test_several(self):
        a, b = self.body("M2"), self.body("M7")
        self.pick(a.x, a.y)
        self.send(ev.MouseMove, b.x, b.y)
        for kind, held in ((ev.MouseButtonPress, qt.LeftButton), (ev.MouseButtonRelease, qt.NoButton)):
            self.send(kind, b.x, b.y, qt.LeftButton, held, qt.ShiftModifier)
        self.assertEqual(self.view.selection_size(), 2)
        old, before, d = self.units(), self.revision, V(-6, 3)
        self.drag(b, d)
        for name in ("M2", "M7"):
            self.near(self.units()[name] - old[name], d)
        self.once(before)

    def test_ruler(self):
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = D(-40, -15), D(-10, 0)
        self.view.insert_annotation(ruler)
        a, before = D(-32.5, -11.25), self.revision
        for start, d in ((a, V(4, 6)), (D(-15, -14), V(2, 3))):  # On the line, and only in its box
            self.key(qt.Key_Escape)
            self.click(a.x, a.y)
            (old,) = (r.p1 for r in self.view.each_annotation_selected())
            self.drag(start, d)
            (new,) = (r.p1 for r in self.view.each_annotation())
            if start == a:
                self.near(new - old, d)
                a += d
            else:
                self.assertEqual(new, old)
        self.assertEqual(self.revision, before)

    # Not moving

    def still(self, before, old):
        self.assertEqual((self.revision, self.units()), (before, old), panel.status.text)
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(self.view.mode_name(), "select")

    def test_box_selection(self):
        before, old = self.revision, self.units()
        a, b = self.body("M2"), self.body("M7")
        # Nothing is selected: also over a device, the drag is a box.
        self.drag(a, V(1, 1))
        self.assertEqual(self.view.selection_size(), 0)
        # Between two selected devices, inside the box around both.
        self.select_box(5, -14, 36, 48)
        count = self.view.selection_size()
        self.assertGreaterEqual(count, 2)
        boxes = [i.dbbox() for _, n, i in placement.entries(self.top, self.ed.project) if n in ("M2", "M7")]
        gap = D((boxes[0].center().x + boxes[1].center().x) / 2, sum(sorted(
            (y for box in boxes for y in (box.bottom, box.top)))[1:3]) / 2)
        self.assertFalse(any(box.enlarged(.5, .5).contains(gap) for box in boxes))
        self.drag(gap, V(2, 1))
        self.assertEqual(self.view.selection_size(), 0)
        # An unselected device next to a selected one
        self.pick(a.x, a.y)
        self.drag(b, V(1, 1))
        self.assertEqual(self.view.selection_size(), 0)
        self.still(before, old)

    def test_box_over_a_well(self):
        """A large shape below the pointer does not take the drag."""
        self.box((37, -10), (60, 32), layer="M2")
        self.tool("select")
        self.key(qt.Key_Escape)
        before, old = self.revision, self.units()
        self.drag(D(38, 2), V(8, 26))
        picked = [o.shape.dbbox() for o in self.view.each_object_selected()]
        self.assertEqual([str(b) for b in picked], [str(self.bar)])
        self.still(before, old)

    def test_jitter(self):
        at = self.body("M2")
        self.pick(at.x, at.y)
        before, old, undo = self.revision, self.units(), self.undo_name()
        pixel = 1 / self.view.viewport_trans().mag * self.view.viewport_width() / self.canvas.width
        self.drag(at, V(3 * pixel, 2 * pixel))
        self.still(before, old)
        self.assertEqual(self.undo_name(), undo)

    def undo_name(self):
        return window.manager().transaction_for_undo()

    def test_escape(self):
        at = self.body("M2")
        self.pick(at.x, at.y)
        before, old, undo = self.revision, self.units(), self.undo_name()
        window.activateWindow()
        self.canvas.setFocus()
        real_keys.settle()
        self.drag(at, V(9, 5), release=False)
        self.shot("dragging")
        # Through the shortcut of the menu, as from a keyboard
        self.assertEqual(real_keys.Fired().during(real_keys.press, qt.Key_Escape), ["Cancel"])
        # The hand goes on for a moment, then lets go.
        self.send(ev.MouseMove, at.x + 11, at.y + 5, held=qt.LeftButton)
        self.send(ev.MouseButtonRelease, at.x + 11, at.y + 5, qt.LeftButton)
        self.still(before, old)
        self.assertEqual(self.undo_name(), undo)
        # The next drag works as always.
        self.pick(at.x, at.y)
        self.drag(at, V(9, 5))
        # The device may keep its spacing from a neighbor up to 10 pixels away.
        self.near(self.units()["M2"] - old["M2"], V(9, 5), 12 * landmarks.pixel_size(self.ed))

    def test_lost_release(self):
        at = self.body("M2")
        self.pick(at.x, at.y)
        before, old = self.revision, self.units()
        self.drag(at, V(9, 5), release=False)
        self.hover(at.x + 12, at.y)
        self.still(before, old)
        self.assertEqual(self.view.selection_size(), 1)

    def test_modifiers(self):
        at = self.body("M2")
        before, old = self.revision, self.units()
        for mods in (qt.ShiftModifier, qt.ControlModifier):
            self.key(qt.Key_Escape)
            self.pick(at.x, at.y)
            self.drag(at, V(6, 6), mods=mods)
            self.still(before, old)

    def test_off_is_standard(self):
        item = window.menu().action("view_menu.drag_selection")
        self.assertTrue(item.is_checked())
        item.trigger()
        self.pause()
        self.assertEqual(self.main.get_config(SETTING), "false")
        at = self.body("M2")
        before, old = self.revision, self.units()
        self.pick(at.x, at.y)
        self.drag(at, V(1, 1))
        self.assertEqual(self.view.selection_size(), 0)  # An empty box
        self.still(before, old)
        self.pick(at.x, at.y)
        self.drag(D(38, 2), V(8, 26))
        self.assertEqual(self.view.selection_size(), 1)
        self.still(before, old)
        item.trigger()
        self.assertEqual(self.main.get_config(SETTING), "true")

    def test_move_button_stays(self):
        at, old, before = self.body("M2"), self.units(), self.revision
        self.tool("move")
        self.click(at.x, at.y)
        self.click(at.x + 6, at.y - 3)
        self.committed(before)
        self.near(self.units()["M2"] - old["M2"], V(6, -3))

    def test_double_click(self):
        """The parameters of a device that is the PCell of the PDK are one double click away."""
        with patch.object(schematic, "uses_plain", return_value=True):
            self.ed = panel.generate(self.sch)
        self.view = self.ed.view
        self.pause()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.view.zoom_box(self.top.dbbox().enlarged(5, 5))
        self.pause()
        uid, old = next((u, i) for u, n, i in placement.entries(self.top, self.ed.project) if n == "M2")
        self.assertTrue(old.is_pcell())
        before, width = self.revision, old.pcell_parameters_by_name()["w"]
        at = old.dbbox().center()
        self.tool("select")
        self.key(qt.Key_Escape)
        for selected in (False, True):
            if selected:
                self.pick(at.x, at.y)
            self.click(at.x, at.y, double=True)
            fields = self.dialog_fields()
            self.assertEqual(fields["w"].text, str(width))
            if not selected:
                self.shot_of(fields, "properties")
                fields["cancel_button"].click()
                self.pause()
                self.key(qt.Key_Escape)
        self.assertEqual(self.revision, before)
        # Changed by hand, the device is marked and passes in this mode.
        fields["w"].text = str(width + 3.4)
        fields["ok_button"].click()
        self.pause()
        self.committed(before)
        new = next(i for u, _, i in placement.entries(self.top, self.ed.project) if u == uid)
        self.assertAlmostEqual(new.pcell_parameters_by_name()["w"], width + 3.4)
        self.history(1)

    def dialog_fields(self):
        dialog, = (w for w in app.topLevelWidgets() if w.isVisible() and w.objectName == "properties_dialog")
        return {w.objectName: w for w in app.allWidgets() if w.isVisible() and w.window() == dialog}

    def shot_of(self, fields, name):
        fields["properties_dialog"].grab().save(str(self.folder / (name + ".png")))

    def test_refused_in_enforce(self):
        """Like in Move: the object stays on the pointer, and the next click places it."""
        panel.mode.currentText = "Enforce"
        self.addCleanup(setattr, panel.mode, "currentText", "While drawing")
        self.pause()
        pad, _ = self.port("Y")
        before, start = self.revision, D(42, 15)
        for end in ("escape", "place"):
            self.pick(start.x, start.y)
            self.drag(start, pad - start)  # Across the port Y and others
            self.assertEqual(self.revision, before, panel.status.text)
            self.shot("refused")
            if end == "escape":
                window.activateWindow()
                self.canvas.setFocus()
                real_keys.settle()
                real_keys.press(qt.Key_Escape)
                self.assertEqual(self.revision, before)
                continue
            self.click(start.x + 5, start.y + 4)
            self.committed(before)
            (new,) = [b for b in map(pya.DBox.from_s, self.shapes()) if b.contains(D(47, 19))]
            self.near(new.center() - self.bar.center(), V(5, 4), 1)  # It aligns with a neighbor.
            self.assertEqual(self.view.mode_name(), "select")


def outer():
    results = os.environ.get("PENGUIN_RESULTS")
    with tempfile.TemporaryDirectory(prefix="penguin-drags-", dir=results) as home:
        env = dict(os.environ, PENGUIN_HOME=home, PENGUIN_DRAGS_CASE="1")
        done = subprocess.run([str(here.parents[1] / "run"), "-z", "-t", "-r", str(here)], env=env, timeout=400,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(done.stdout, flush=True)
    if done.returncode or "DRAGS PASS" not in done.stdout:
        raise RuntimeError("Dragging in Select with the settings of the PDK failed")


if os.environ.get("PENGUIN_DRAGS_CASE"):
    passed = False
    try:
        names = os.environ.get("DRAGS")
        load = unittest.defaultTestLoader
        suite = load.loadTestsFromNames(names.split(), Drags) if names else load.loadTestsFromTestCase(Drags)
        passed = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite).wasSuccessful()
    except Exception:
        traceback.print_exc(file=sys.stdout)
    print("DRAGS PASS" if passed else "DRAGS FAILED", flush=True)
    os._exit(not passed)  # Leave no question about unsaved layouts.
else:
    outer()
