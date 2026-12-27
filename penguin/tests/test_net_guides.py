# SPDX-License-Identifier: GPL-3.0-or-later
"""The guides of a native Path: open and connected metal of its net.

Synthetic Qt gestures, offscreen, on layouts without and with a schematic.
"""
import os
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, ratsnest, stock_via, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_keep_drawing import KeepDrawing, MoveVeto, gui, hooks, panel, qt, window

# These checks read the aids that are off by default.
ui.panel.details.checked = True

B, P, R = pya.Box, pya.Point, pya.Region
guides = hooks.guides_net


class NetGuides(KeepDrawing):
    """Net A has pads around (-12, 0) and (-12, 8), net B around (12, 0). See MoveVeto."""

    def setUp(self):
        super().setUp()
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        self.start_mode()

    def start_mode(self):
        for item, name, value in ((panel.mode, "currentText", "Enforce"), (panel.snap, "checked", False),
                                  (panel.lines_on, "checked", True)):
            self.addCleanup(setattr, item, name, getattr(item, name))
            setattr(item, name, value)
        self.mode("path")

    def put(self, net, layer, *box):
        if net:
            editor.put(self.top, net, {layer: R(B(*box))})
        else:
            self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).insert(B(*box))
        gui.settle()
        panel.tick()

    def look(self):
        """Colors, line styles and boxes of the outlines."""
        return sorted((m.color & 0xffffff, m.line_style) for m in guides.marks)

    def screenshot(self, name):
        self.canvas.grab().save(os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), name + ".png"))

    def test_open_and_connected(self):
        self.mouse(-12, 0)
        self.assertFalse(guides.name and guides.name != "A")
        self.mouse(-6, 3, click=False)
        self.assertEqual(self.look(), sorted([(ui.BLUE, 0), (ui.TEAL, 2)]))
        # Thin and hollow: the pattern of the layer stays readable.
        self.assertEqual({(m.line_width, m.dither_pattern) for m in guides.marks}, {(1, 1)})
        self.assertEqual([t.box for t in guides.connected], [B(-15000, -2000, -9000, 2000)])
        self.assertEqual([t.box for t in guides.open], [B(-15000, 6000, -9000, 10000)])
        line, = guides.line
        self.assertEqual(line.level, ratsnest.GUIDE)
        # It ends inside the pad, not on its edge. The distance below is to the edge.
        self.assertEqual(line.shape.p2, pya.DPoint(-9.9, 6.9))
        self.assertEqual(panel.active, {"A"})
        self.assertIn("A · 1 open · nearest M1 4.243 µm", panel.status.text)
        self.screenshot("net-guides")
        # The guide disappears as soon as the wire touches the other pad.
        self.mouse(-12, 7, click=False)
        self.assertEqual(self.look(), [(ui.BLUE, 0)] * 2)
        self.assertFalse(guides.line)
        self.assertIn("A · nothing open", panel.status.text)
        # And returns with it.
        self.mouse(-6, 3, click=False)
        self.assertEqual(len(guides.open), 1)

    def test_finished(self):
        """A committed connection counts for the next wire. Undo opens it again."""
        self.mouse(-12, 0)
        self.mouse(-12, 8, double=True)
        self.assertFalse(guides.marks or guides.line or guides.text)
        panel.tick()
        self.mouse(-12, 0)
        self.mouse(-6, 0, click=False)
        self.assertIn("nothing open", panel.status.text)
        self.view.cancel()
        self.undo()
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-6, 0, click=False)
        self.assertIn("1 open", panel.status.text)

    def test_unassigned(self):
        """No target for metal without a net or on empty ground."""
        self.put(None, "M1", -3000, 3000, 3000, 7000)
        for start in ((0, 5), (0, -6)):
            self.mode("path")
            self.mouse(*start)
            self.mouse(start[0] - 3, start[1], click=False)
            self.assertIsNotNone(hooks.ed)
            self.assertEqual((guides.name, guides.marks, guides.line, guides.text), (None, [], [], ""))
            self.view.cancel()

    def test_across_unassigned(self):
        """The wire claims unconnected metal on its way and still reaches the pad behind it."""
        self.put(None, "M1", -13000, 3500, -11000, 4500)
        self.mouse(-12, 0)
        self.mouse(-12, 4, click=False)
        self.assertIn("A · 1 open", panel.status.text)
        self.mouse(-12, 7, click=False)
        self.assertIn("A · nothing open", panel.status.text)

    def test_foreign_is_no_target(self):
        """The other net and unassigned metal are never marked."""
        self.put(None, "M1", -3000, 3000, 3000, 7000)
        self.mouse(-12, 0)
        self.mouse(-3, 0, click=False)
        self.assertEqual({t.box.right for t in guides.connected + guides.open}, {-9000})

    def test_layers(self):
        """Through a via. The target on the other layer is named and then reached."""
        self.put("A", "M2", 2000, 5000, 6000, 9000)
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        self.assertIn("2 open · nearest M2", panel.status.text)
        window.menu().action("@secrets.via_up").trigger()
        gui.settle()
        self.mouse(0, 0)
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        self.mouse(1, 2, click=False)
        self.assertEqual(guides.name, "A")
        # The pad, the wire and both landings are one connected part.
        self.assertTrue(any(t.box.contains(P(-12000, 0)) and t.layer == "M1" for t in guides.connected))
        self.assertIn("2 open · nearest M2", panel.status.text)
        self.screenshot("net-guides-via")
        self.mouse(0, 7, click=False)
        self.mouse(3, 7, click=False)
        self.assertIn("1 open · nearest M1", panel.status.text)

    def test_schematic(self):
        """A placed schematic without wires. Every other terminal of the net is open."""
        for name in ("ed", "view", "top", "canvas"):
            self.addCleanup(setattr, self, name, getattr(self, name))
        self.ed = panel.generate(self.sources["inv"])
        self.view, self.top = self.ed.view, self.ed.top
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        gui.settle()
        panel.tick()
        state = self.ed.base
        name, start, count = next((n, a, len(groups)) for n, groups in state._groups.items() if len(groups) > 1
                                  for group in groups.values() for a in group if a.layer == "M1")
        self.view.zoom_box(self.top.dbbox().enlarged(5))
        self.view.set_config("edit-grid", "0")
        self.layer_m1()
        self.mode("path")
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        at = start.point.to_dtype(self.ed.dbu)
        self.mouse(at.x, at.y)
        self.mouse(at.x + .4, at.y, click=False)
        self.assertEqual(guides.name, name, panel.status.text)
        # The first wire at a MOS can still become either of its nets (#420).
        self.assertTrue(start.other, start)
        names = " / ".join(sorted((name, start.other)))
        # Terminals of one component appear once.
        missing = sum(a.net == name for a in state._missing)
        self.assertIn(f"{names} · {count - 1 + missing} open", panel.status.text)
        self.screenshot("net-guides-schematic")

    def layer_m1(self):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
            node.next()
        self.view.current_layer = node
        gui.settle()

    def test_missing_metal(self):
        """A terminal without metal is open, too."""
        self.top.shapes(self.top.layout().layer(*self.ed.base.tech.labels["M1"])).insert(pya.Text("A", 0, 5000))
        gui.settle()
        panel.tick()
        self.assertTrue([a for a in self.ed.base._missing if a.net == "A"], panel.status.text)
        self.mouse(-12, 0)
        self.mouse(-1, 4, click=False)
        self.assertIn("A · 2 open · nearest M1 1.414 µm", panel.status.text)
        self.assertEqual(len(guides.marks), 3)

    def test_cancel(self):
        self.mouse(-12, 0)
        self.mouse(-6, 3, click=False)
        self.assertTrue(guides.marks)
        before = self.content()
        self.key(qt.Key_Escape)
        gui.settle()
        self.assertFalse(guides.marks or guides.line or guides.text)
        self.assertEqual(self.content(), before)

    def test_other_tools(self):
        """Only the Path starts from a net."""
        self.mode("box")
        self.mouse(-12, 0)
        self.mouse(-6, 3, click=False)
        self.assertFalse(guides.marks or guides.line)

    def test_line_switch(self):
        panel.lines_on.checked = False
        self.mouse(-12, 0)
        self.mouse(-6, 3, click=False)
        self.assertTrue(guides.marks)
        self.assertFalse(guides.line)
        marks = self.look()
        panel.buttons["Flight lines"].click()
        gui.settle()
        line, = guides.line
        self.assertEqual(line.shape.p2, pya.DPoint(-9.9, 6.9))
        self.assertEqual(self.look(), marks)
        panel.buttons["Flight lines"].click()
        gui.settle()
        self.assertTrue(line._destroyed())
        self.assertFalse(guides.line or panel.flights)
        self.assertEqual(self.look(), marks)

    def test_modes(self):
        for mode in ("Notify", "Post Edit"):
            panel.mode.currentText = mode
            self.mode("path")
            self.mouse(-12, 0)
            self.mouse(-6, 3, click=False)
            self.assertIn("1 open", panel.status.text)
            self.view.cancel()


if __name__ == "__main__":
    suite = unittest.TestSuite(NetGuides(name) for name in vars(NetGuides) if name.startswith("test_")
                               and (not os.environ.get("ONLY") or name in os.environ["ONLY"].split()))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("The net guides are wrong")
