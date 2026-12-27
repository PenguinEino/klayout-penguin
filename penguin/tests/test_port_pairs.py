# SPDX-License-Identifier: GPL-3.0-or-later
"""One click takes a whole port: its pad and its label.

Runs with the klayoutrc of the PDK, in the default mode. Every selection is a
click. A box around the port always took both halves and hid issue #273.
"""
# penguin: default mode
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import unittest

here = Path(__file__).resolve()
sys.path.insert(0, str(here.parent))
from circuit_drawing import D, Drawing, editor, panel, pya, qt, schematic, window
from penguin import explain_layout
from real_keys import press


class Ports(Drawing):
    example = "inv"

    def setUp(self):
        self.folder = self.folder / self._testMethodName
        self.folder.mkdir()
        super().setUp()
        self.assertEqual(panel.mode.currentText, "While drawing")
        self.zoom(-45, -20, 65, 65)

    def port(self, name):
        """Centers of the pads and positions of the labels of this port."""
        ed = panel.require()
        uid = schematic._uid(next(p["name"] for p in ed.project["ports"] if p["net"] == name), "port")
        pads, labels = (explain_layout._bound(ed.top, layer)[uid] for layer in (schematic._M1, schematic._PIN))
        return [s.dbbox().center() for s in pads], [s.dtext.trans.disp.to_p() for s in labels]

    def spots(self, name):
        """The pad away from its label, and the label itself."""
        (pad,), (label,) = self.port(name)
        return {"pad": D(pad.x - 1.3, pad.y - 1.3), "label": D(label.x + .1, label.y + .1)}

    def carry(self, at, dx, dy):
        self.tool("select")
        self.key(qt.Key_Escape)
        self.tool("move")
        before = self.revision
        self.click(at.x, at.y)
        self.hover(at.x + dx, at.y + dy)
        self.pause(.4)  # At rest the position gets its complete check.
        self.assertNotRegex(panel.status.text, "unavailable|together|端子")
        self.click(at.x + dx, at.y + dy)
        self.committed(before)

    def moved(self, name, old, dx, dy, near=.2):
        pads, labels = self.port(name)
        self.assertEqual((len(pads), len(labels)), (1, 1))
        for new, was in zip((*pads, *labels), (*old[0], *old[1])):
            self.assertLess(((new - was) - pya.DVector(dx, dy)).length(), near, name)
        self.assertAlmostEqual((pads[0] - old[0][0]).x, (labels[0] - old[1][0]).x, places=3)
        self.assertAlmostEqual((pads[0] - old[0][0]).y, (labels[0] - old[1][0]).y, places=3)

    def again(self, at):
        self.click(at.x, at.y)
        return self.view.selection_size()

    def rules(self):
        return {v.rule for v in panel.require().issues}

    def test_move(self):
        for half in ("pad", "label"):
            for name in ("Y", "A"):
                for dx, dy in ((0, 6), (25, -9)):
                    with self.subTest(half=half, name=name, by=(dx, dy)):
                        old = self.port(name)
                        self.carry(self.spots(name)[half], dx, dy)
                        self.moved(name, old, dx, dy)
                        self.assertNotIn("INVALID", self.rules(), panel.status.text)
                        self.history(1)
                        self.moved(name, old, dx, dy)
                        self.menu("cm_undo")
                        self.ready()
                        self.assertEqual(self.port(name), old)
        self.shot("moved")

    def test_select_shows_both(self):
        for at in self.spots("Y").values():
            self.assertEqual(len(self.pick(at.x, at.y)), 2)
        # An empty place selects nothing, a device only itself.
        self.assertEqual(self.pick(60, 60), [])
        p = self.body("M2")
        self.assertEqual(self.pick(p.x, p.y), ["cell"])

    def test_hidden_half(self):
        """#572 A visible half still carries its partner. Two hidden halves leave no selection."""
        focus, old, spots = panel.net_focus, self.port("Y"), self.spots("Y")
        self.addCleanup(focus.clear)
        self.tool("select")

        def layer(spec):
            it = self.view.begin_layers()
            while not it.at_end() and (it.current().source_layer, it.current().source_datatype) != spec:
                it.next()
            self.assertFalse(it.at_end())
            self.view.current_layer = it
            self.pause()

        def pair():
            self.assertEqual(self.view.selection_size(), 2)
            self.assertEqual({p.layer for p in self.view.each_object_selected()},
                             {self.top.layout().find_layer(*s) for s in (schematic._M1, schematic._PIN)})

        layer(schematic._M1)
        self.click(spots["pad"].x, spots["pad"].y)
        pair()
        press("H")
        press("H")
        pair()  # The native selection change occurs inside the H handler.
        for half, visible, hidden in (("pad", schematic._M1, schematic._PIN), ("label", schematic._PIN, schematic._M1)):
            with self.subTest(visible=half):
                layer(visible)
                self.assertEqual(self.view.layer_focus(), 100)
                shown = {(n.source_layer, n.source_datatype) for n in self.view.each_layer() if self.view.is_layer_visible(n)}
                self.assertIn(visible, shown)
                self.assertNotIn(hidden, shown)
                at, before = spots[half], self.revision
                self.click(60, 60)
                self.click(at.x, at.y)
                pair()
                self.click(60, 60)
                self.hover(at.x, at.y)
                press("W")
                pair()  # The only visible candidate still takes its partner.
                layer(editor.LAYERS["AN"])
                self.assertFalse(self.view.has_selection())
                press("W")
                self.assertFalse(self.view.has_selection())
                layer(visible)
                press("W")
                pair()
                self.tool("move")
                self.click(at.x, at.y)
                self.click(at.x, at.y + 6)
                self.committed(before)
                self.moved("Y", old, 0, 6)
                self.menu("cm_undo")
                self.ready()
                self.assertEqual(self.port("Y"), old)
                self.assertEqual(len(self.pick(at.x, at.y)), 2)
                press(qt.Key_Backspace)
                self.committed(before)
                self.assertEqual(self.port("Y"), ([], []))
                self.menu("cm_undo")
                self.ready()
                self.assertEqual(self.port("Y"), old)
                self.assertEqual(len(self.pick(at.x, at.y)), 2)
                layer(editor.LAYERS["AN"])
                self.assertFalse(self.view.has_selection())
                self.click(at.x, at.y)
                press(qt.Key_Backspace)
                self.assertFalse(self.view.has_selection())
                self.assertEqual(self.revision, before)

    def test_hidden_panel(self):
        """H and the layer panel agree about when a port disappears."""
        old, before = self.port("Y"), self.revision
        for kept, first, second in (("pad", schematic._PIN, schematic._M1), ("label", schematic._M1, schematic._PIN)):
            at = self.spots("Y")[kept]
            self.assertEqual(len(self.pick(at.x, at.y)), 2)
            for hide, size in ((first, 2), (second, 0)):
                it = self.view.begin_layers()
                while not it.at_end() and (it.current().source_layer, it.current().source_datatype) != hide:
                    it.next()
                self.assertFalse(it.at_end())
                self.view.selected_layers = [it]
                self.view.current_layer = it
                self.pause()
                window.call_menu("cm_lv_toggle_visibility")
                self.assertFalse(it.current().visible)
                self.assertEqual(self.view.selection_size(), size)
            press(qt.Key_Backspace)
            self.assertEqual(self.port("Y"), old)
            self.assertEqual(self.revision, before)
            self.menu("cm_undo")
            self.menu("cm_undo")
            self.ready()
            self.assertEqual(self.port("Y"), old)

    def test_delete_and_rotate(self):
        for at in self.spots("Y").values():
            self.pick(at.x, at.y)
            before = self.revision
            self.menu("cm_delete")
            self.committed(before)
            self.assertEqual(self.port("Y"), ([], []))
            self.menu("cm_undo")
            self.ready()
            self.assertEqual(self.revision, before)
            self.pick(at.x, at.y)
            self.menu("cm_sel_rot_cw")
            self.committed(before)
            self.assertNotIn("INVALID", self.rules(), panel.status.text)
            self.history(1)
            self.menu("cm_undo")
            self.ready()
            self.assertEqual(self.revision, before)

    def test_partial(self):
        old = self.port("Y")
        (pad,), _ = old
        # The left edge beyond the label, and beyond the place where the pad has its minimum width.
        # The label stays on the pad.
        self.tool("partial")
        before = self.revision
        self.click(pad.x - 1.5, pad.y - .8)
        self.click(pad.x + 1, pad.y - .8)
        self.committed(before)
        self.assertNotIn("端子", panel.status.text)
        (pad,), (label,) = self.port("Y")
        self.assertGreater(label.x, old[1][0].x)
        self.history(1)
        self.menu("cm_undo")
        self.ready()
        # The label far away takes the pad along.
        self.tool("partial")
        (at,) = self.port("Y")[1]
        at = D(at.x + .4, at.y + .3)
        self.click(at.x, at.y)
        self.click(at.x + 12, at.y + 5)
        self.committed(before)
        self.moved("Y", old, 12, 5, near=.6)  # The native tool grips the origin of the text.
        self.history(1)

    def test_draw(self):
        """Ports moved with single clicks and one copied port, up to the official DRC and LVS."""
        self.place(M2=(20, 0), M7=(20, 34))
        self.zoom(-40, -15, 55, 60)
        (y,), _ = self.port("Y")
        self.carry(self.spots("Y")["pad"], 35 - y.x, 17 - y.y)
        (a,), _ = self.port("A")
        self.pick(*(lambda p: (p.x, p.y))(self.spots("Y")["label"]))
        before = self.revision
        self.menu("cm_copy")
        self.menu("cm_paste")
        self.committed(before)
        self.assertEqual([len(row) for row in self.port("Y")], [1, 1])
        self.assertNotIn("INVALID", self.rules(), panel.status.text)
        self.zoom(-40, -15, 55, 60)
        # The copy lies on the original. It is plain metal of the same net now.
        at = self.at
        self.path(at("M2.G"), at("M7.G"))
        self.path(at("port.A"), (at("M2.G").x, at("port.A").y))
        n = at("M2.D")
        self.path(n, at("M7.D"))
        self.path(at("port.Y"), (n.x, at("port.Y").y))
        self.path(at("port.GND"), at("M2.S"))
        self.path(at("port.VDD"), (at("port.VDD").x, at("M7.S").y), at("M7.S"))
        # A connected port leaves its wire. Its marks go away with Undo.
        old, before = self.port("A"), self.revision
        # The wire covers part of the pad. Its corner still belongs to the port.
        # Up to the height of the gate contact beside it: a port pulls to that line like any other wire.
        up = at("M7.G").y - old[0][0].y
        self.carry(self.spots("A")["pad"], -4, up)
        self.moved("A", old, -4, up)
        self.assertEqual(self.rules() - {"OPEN"}, set(), panel.status.text)
        self.history(1)
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(self.revision, before)
        # Another click takes the port again. Space reaches the wire below it.
        at = self.spots("A")["label"]
        self.key(qt.Key_Escape)
        self.assertEqual([len(self.pick(at.x, at.y)), self.again(at)], [2, 2])
        seen = [2]
        for _ in range(3):
            window.menu().action("@secrets.select_next_item").trigger()
            self.pause()
            seen.append(self.view.selection_size())
        print("CLICKS", seen, flush=True)
        self.assertTrue({1, 2} <= set(seen), seen)
        self.finish()


def outer():
    results = os.environ.get("PENGUIN_RESULTS")
    with tempfile.TemporaryDirectory(prefix="penguin-ports-", dir=results) as home:
        env = dict(os.environ, PENGUIN_HOME=home, PENGUIN_PORTS_CASE="1")
        done = subprocess.run([str(here.parents[1] / "run"), "-z", "-t", "-r", str(here)], env=env, timeout=300,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(done.stdout, flush=True)
    if done.returncode or "PORTS PASS" not in done.stdout:
        raise RuntimeError("Ports with the settings of the PDK failed")


if os.environ.get("PENGUIN_PORTS_CASE"):
    passed = False
    try:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Ports)
        passed = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite).wasSuccessful()
    except Exception:
        traceback.print_exc(file=sys.stdout)
    print("PORTS PASS" if passed else "PORTS FAILED", flush=True)
    os._exit(not passed)  # Leave no question about unsaved layouts.
else:
    outer()
