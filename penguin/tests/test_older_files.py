# SPDX-License-Identifier: GPL-3.0-or-later
"""Open files that still carry the marks of features removed in #193.

Pours (121), symmetry links (116), unfinished ends (118), taps (117) and marked
labels (119) were shape and instance properties. The values here are written the
way the old versions wrote them.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, manual, schematic, streams, taps, ui, verify

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import draw
import examples

P = pya.Point
dock = ui.panel


class OlderFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("PENGUIN_RESULTS"))
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, extension):
        folder = self.folder / ("source-" + extension)
        folder.mkdir()
        ed = dock.generate(Path(examples.make(folder)["mirror"]))
        channels.place_and_route(dock)
        ed.refresh()
        self.assertEqual(ed.issues, [])
        a, b = schematic._instances(ed.top, ed.project).items()
        for (_, inst), (partner, _) in ((a, b), (b, a)):
            inst.set_property(116, f"pg:pair:1:X:120000:{partner}")
        port = next(a.point for a in ed.base.anchors if a.label == "port.GND")
        outline = pya.Box(port.x - 2000, port.y - 12000, port.x + 2000, port.y)
        draw.box(ed, "GND", "M1", outline.p1, outline.p2)
        metal = ed.top.shapes(ed.top.layout().layer(*editor.LAYERS["M1"]))
        pour = next(s for s in metal.each() if s.bbox() == outline)
        corners = [[p.x, p.y] for p in pya.Polygon(outline).each_point_hull()]
        pour.set_property(121, editor.PREFIX + json.dumps([1, "GND", "M1", True, corners]))
        wire = next(s for s in metal.each() if s.property(editor.NET) and s.property(121) is None)
        wire.set_property(118, 'penguin:end1:[0,0,1,0,"0123456789abcdef"]')
        self.tap = P(port.x, port.y - 40000)
        draw.tap(ed, "cont_p", "GND", self.tap)
        draw.wire(ed, "GND", "M1", [self.tap, P(port.x, port.y - 6000)], 1800)
        draw.bind(ed, "M1", P(port.x, port.y - 30000), "GND")
        path = self.folder / ("older." + extension)
        dock.save(path)
        dock.window.close_current_view()
        self.outline = outline
        return path

    def test_open_edit_verify(self):
        for extension in ("gds", "oas"):
            with self.subTest(extension=extension):
                path = self.write(extension)
                cv = dock.window.load_layout(str(path), 1)
                self.addCleanup(dock.window.close_current_view)
                dock.buttons["Attach"].click()
                ed = dock.require()
                self.assertEqual(ed.top, cv.cell, dock.status.text)
                self.assertTrue(ed.project)
                self.assertEqual(ed.issues, [])
                metal = ed.top.shapes(ed.top.layout().layer(*editor.LAYERS["M1"]))
                kept = {key for s in metal.each() for key in (118, 121) if s.property(key) is not None}
                self.assertEqual(kept, {118, 121})
                self.assertEqual({taps.identity(i) for i in ed.top.each_inst()} - {None}, {("cont_p", "GND")})
                labels = ed.top.shapes(ed.top.layout().layer(*editor.LABELS["M1"]))
                self.assertEqual([s.text_string for s in labels.each() if manual.is_manual(s)], ["GND"])
                result = verify.run(ed.top, ed.project, self.folder / extension)
                self.assertEqual((result["drc_count"], result["lvs_match"]), (0, True))

                # The pour is an ordinary shape. It stays where it is when something changes around it.
                ed.mode = editor.WHILE_DRAWING
                before = verify.revision(ed.top)
                pour = next(s for s in metal.each() if s.property(121) is not None)
                self.assertEqual(pour.bbox(), self.outline)
                ed.view.transaction("Delete the old pour")
                pour.delete()
                ed.view.commit()
                dock.tick()
                # The tap still ties the rest through the substrate, so nothing opens.
                gap = P(self.outline.center().x, self.outline.top - 4000)
                self.assertEqual((ed.base.probe("M1", gap), ed.issues), (set(), []))
                dock.window.cm_undo()
                dock.tick()
                self.assertEqual((verify.revision(ed.top), ed.issues), (before, []))
                # A device of an old symmetric pair moves alone.
                a, b = schematic._instances(ed.top, ed.project).values()
                place = str(b.trans)
                ed.view.transaction("Move one device")
                a.transform(pya.Trans(0, 200000))
                ed.view.commit()
                dock.tick()
                self.assertFalse(ed.guard.vetoed, ed.rejected)
                self.assertEqual(str(b.trans), place)
                self.assertTrue(ed.issues)
                streams.export(ed, self.folder / ("again." + extension))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(OlderFiles)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Older files failed")
