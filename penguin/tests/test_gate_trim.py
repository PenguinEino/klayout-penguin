# SPDX-License-Identifier: GPL-3.0-or-later
"""Edge-touching gate changes can activate ESD rules away from a routing cursor."""
from collections import Counter
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
import shards

B, P = pya.Box, pya.Point
window = pya.MainWindow.instance()


def fixture(top, active="AN", esd=True):
    def insert(layer, geom):
        top.shapes(top.layout().layer(*editor.LAYERS[layer])).insert(geom)

    if active == "AP":
        insert("WN", B(-7000, -7000, 11000, 12000))
    insert(active, B(0, 0, 4000, 5000))
    if esd:
        insert("ESD", B(-1000, -1000, 5000, 6000))
    # A labelled GC lead with two legal contacts at the opposite end.
    for layer in ("M1", "GC"):
        insert(layer, B(7700, 1200, 12300, 3800))
    for x in (9000, 11000):
        insert("CO", B(x - 500, 2000, x + 500, 3000))
    top.shapes(top.layout().layer(*editor.LABELS["M1"])).insert(pya.Text("A", 10000, 2500))


def lead(gap):
    return [P(4000 + gap, 1200), P(10000, 3800)]


def official(top, folder):
    tech = editor.PROCESS
    deck = Path(os.environ["PDK_ROOT"]) / tech.name / tech.drc_deck
    gds = folder / "input.gds"
    verify.write_snapshot(top, gds)
    report = folder / "drc.lyrdb"
    env = os.environ.copy()
    env.pop("DYLD_LIBRARY_PATH", None)
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("KLAYOUT_PYTHONPATH", None)
    with (folder / "drc.log").open("wb") as out:
        subprocess.run(["klayout", "-b", "-r", str(deck), "-rd", f"input={gds}",
                        "-rd", f"top_cell={top.name}", "-rd", f"report={report}"],
                       cwd=folder, env=env, stdout=out, stderr=subprocess.STDOUT, timeout=90, check=True)
    db = pya.ReportDatabase("gate")
    db.load(str(report))
    return Counter(db.category_by_id(i.category_id()).name().partition(":")[0] for i in db.each_item())


class GateTrim(unittest.TestCase):
    def layout(self, active="AN", esd=True):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        top = cv.layout().create_cell("GATE")
        cv.cell = top
        fixture(top, active, esd)
        ed = editor.Editor(window.current_view(), top)
        self.addCleanup(ed.close)
        self.assertFalse(ed.issues, ed.issues)
        return ed

    @shards.split
    def test_official_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(os.environ.get("PENGUIN_RESULTS", tmp))
            for active, gap in shards.part([(k, gap) for k in ("AN", "AP") for gap in (0, 350, 400, 450)]):
                esd = active == "AN"
                ed = self.layout(active, esd)
                with self.subTest(active=active, gap=gap):
                    trial = editor._trial_layout(ed.top)
                    top = trial.cell(ed.top.cell_index())
                    editor.put(top, "A", {"GC": pya.Region(B(*lead(gap)))})
                    directory = Path(tempfile.mkdtemp(dir=root, prefix=f"{active}-{gap}-"))
                    codes = official(top, directory)
                    print("TR-1um", active, "GC gap (DBU)", gap, "all official markers", dict(codes))
                    expected = {"GA." + active: 1} if gap < 400 else {}
                    if esd and gap == 0:
                        # The deck reports the four offending edges. The
                        # local marker encloses the rectangle once.
                        expected["ANE.XY"] = 4
                    self.assertEqual(codes, expected)

    def test_incremental_and_full(self):
        for active, code in (("AN", "ANE.XY"), ("AP", "APE.XY")):
            for esd in (True, False):
                ed = self.layout(active, esd)
                for gap in (0, 350, 400, 450):
                    with self.subTest(layer=active, esd=esd, gap=gap):
                        additions = {"GC": pya.Region(B(*lead(gap)))}
                        preview = ed.base.check("A", additions)
                        trial = editor._trial_layout(ed.top)
                        top = trial.cell(ed.top.cell_index())
                        editor.put(top, "A", additions)
                        full = editor.snapshot(top, None).report(True)
                        expected = [code] if esd and not gap else []
                        if gap < 400:
                            expected.append("GA." + active)
                        self.assertEqual([v.rule for v in full], expected)
                        self.assertEqual(preview, full)

    def test_modes_and_commit_recheck(self):
        ed = self.layout()
        pts = lead(0)
        saved = verify.revision(ed.top)
        for mode in editor.MODES:
            ed.mode = mode
            if mode == "Enforce":
                with self.assertRaisesRegex(ValueError, "Trim"):
                    draw.box(ed, "A", "GC", *pts)
                self.assertEqual(verify.revision(ed.top), saved)
            else:
                draw.box(ed, "A", "GC", *pts)
                self.assertEqual([v.rule for v in ed.issues], ["ANE.XY", "GA.AN"])
                window.cm_undo()
                self.assertEqual(verify.revision(ed.top), saved)
        ed.mode = "Enforce"
        # The commit must stay safe even if local preview returns no issue.
        with patch.object(draw, "check", return_value=[]):
            with self.assertRaisesRegex(ValueError, "Trim"):
                draw.box(ed, "A", "GC", *pts)
        self.assertEqual(verify.revision(ed.top), saved)
        self.assertEqual(ed.last_fault.rule, "ANE.XY")
        self.assertFalse(ed.view.is_transacting())
        pts = lead(400)
        draw.box(ed, "A", "GC", *pts)
        self.assertFalse(ed.issues)
        after = verify.revision(ed.top)
        window.cm_undo()
        self.assertEqual(verify.revision(ed.top), saved)
        window.cm_redo()
        self.assertEqual(verify.revision(ed.top), after)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GateTrim)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Gate trim regression")
