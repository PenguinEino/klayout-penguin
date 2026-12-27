# SPDX-License-Identifier: GPL-3.0-or-later
"""Count where the dock and the official DRC deck disagree on random drawings and edits (#299).

PENGUIN_LIVE=500 PENGUIN_LIVE_SEED=7 repeats it with more work and other numbers.
"""
# penguin: default mode
# penguin: default devices
from collections import Counter
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_official as live
from live_official import B, P, editor, panel, pya, schematic, verify, window
from penguin import twisted

# What may differ, and why. Everything else fails.
MAY = {
    "draw passed, listed": "Another shape completes it. The list names it, and the click that would spoil it for good is refused",
    "edit, open wire shown": "A gate that lost its contact or its wire has a line of the ratsnest instead of a frame",
    "edit marked, old": "A violation that is still there in another shape or place",
    "draw refused, floating gate": "A contact on its poly in one click, on a net that has no discharge path yet. GC.ANT is broken",
    "short, PMOS without well": "The well is still to be drawn. GA.BG says so",
}
# One rule only.
MAY_RULE = {
    ("draw refused, legal", "DEVICE"): "The first change of a device of the schematic asks for a second click",
    ("edit unmarked, listed", "GC.ANT"): "Deleting the port of a gate. The missing port is reported",
    ("not judged", "Warning: missing guardring CO"): "Advice on the number of contacts",
}
SIZE, SEED = int(os.environ.get("PENGUIN_LIVE", 50)), os.environ.get("PENGUIN_LIVE_SEED", "299")


class LiveOfficial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="live-", dir=os.environ["PENGUIN_RESULTS"]))
        print("Evidence", cls.folder, flush=True)

    def tearDown(self):
        while window.current_view():
            window.current_view().cancel()
            window.close_current_view()

    def start(self, case):
        ed = live.build(case, tempfile.mkdtemp(prefix=case + "-", dir=self.folder))
        self.assertTrue(ed.free and ed.stops_drawing)
        return ed

    def test_random(self):
        batch, trials = live.Batch(), []
        for case in ("inv", "nand", "hierarchy"):
            ed = self.start(case)
            work = live.Live(ed, case, batch, random.Random(SEED + case))
            clean = verify.revision(ed.top)
            for _ in range(SIZE):
                work.draw()
                work.undo(clean)
            for _ in range(SIZE // 3):
                work.place()
                work.undo(clean)
            for _ in range(SIZE // 6):
                # What an edit left does not stop the next drawing.
                before = work.edit().copy
                dirty = verify.revision(ed.top)
                for act in (work.draw, work.draw, work.place):
                    act(before)
                    work.undo(dirty)
                work.undo(clean)
            for _ in range(SIZE // 2):
                work.edit()
                work.undo(clean)
            for _ in range(SIZE // 6):
                before = None
                for _ in range(3):
                    before = work.edit(before).copy
                work.undo(clean)
            trials += work.trials
        official = batch.official(self.folder)
        found = live.judge(trials, official)
        kinds = Counter((t.kind, "refused" if t.stage else "passed") for t in trials)
        print(len(trials), "results:", ", ".join(f"{n} {' '.join(k)}" for k, n in sorted(kinds.items())))
        broken = Counter(r for t in trials for r in {r for r, _ in official[t.copy]})
        print("official violations by rule:", dict(sorted(broken.items())))
        table = Counter(f[:2] for f in found)
        for (kind, rule), n in sorted(table.items()):
            print(f"{kind:28} {rule:12} {n}")
        (self.folder / "differences.json").write_text(json.dumps(
            [dict(kind=k, rule=r, case=t.case, what=t.what, how=t.how, stage=t.stage, copy=t.copy, before=t.before, detail=d)
             for k, r, t, d in found], indent=1))
        # The work has to reach the usual rules, or its silence means nothing.
        self.assertGreater(kinds["draw", "passed"], len(trials) // 10)
        self.assertGreater(kinds["draw", "refused"], len(trials) // 10)
        self.assertFalse({"M1.S1", "M1.W1", "V1.GA", "V1.CO", "CO.GG", "CO.S1", "GC.S1", "AP.AN", "WN.AN", "GA.BG", "AP.WN",
                          "ERR02"} - broken.keys())
        wrong = [f"{k} {r}: {t.case}, {t.what} {t.how} {t.stage} {d}" for k, r, t, d in found
                 if k not in MAY and (k, r) not in MAY_RULE]
        self.assertFalse(wrong, "\n".join(wrong[:20]))

    def draw_path(self, work, layer, width, *points):
        return work.perform("path", layer, pya.Path([P(*p) for p in points], width, width // 2, width // 2))

    def judged(self, batch, trials, name):
        folder = self.folder / name
        folder.mkdir()
        official = batch.official(folder)
        return [{r for r, _ in official[t.copy]} for t in trials]

    def test_path_over_itself(self):
        """The deck calls it twisted although the metal is fine. It becomes one clean outline."""
        ed, batch = self.start("inv"), live.Batch()
        work, clean, trials = live.Live(ed, "inv", batch, random.Random(0)), verify.revision(ed.top), []
        away = 40000
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        for smart in (True, False):
            panel.snap.checked = smart
            for points in (((0, 0), (0, 10000), (0, 2000)),
                           ((0, 0), (20000, 0), (20000, 20000), (0, 20000), (0, 0)),
                           ((0, 0), (20000, 0), (20000, 10000), (10000, 10000), (10000, -10000))):
                with self.subTest(points=points, smart=smart):
                    raw = pya.Path([P(x + away, y) for x, y in points], 3000, 1500, 1500)
                    self.assertTrue(twisted.faults("M2", pya.Region(raw)))
                    trial = self.draw_path(work, "M2", 3000, *((x + away, y) for x, y in points))
                    self.assertFalse(trial.stage, trial.refusal)
                    index = ed.top.layout().find_layer(*editor.LAYERS["M2"])
                    drawn, = ed.top.shapes(index).each()
                    self.assertTrue((pya.Region(drawn.polygon) ^ pya.Region(raw).merged()).is_empty())
                    trials.append(trial)
                    work.undo(clean)
        # A native client may still submit the raw Path. Its independent
        # check must refuse it, and an edit that makes one gets a frame.
        with patch.object(work.hooks, "path_polygon", return_value=pya.Polygon()):
            trial = self.draw_path(work, "M2", 3000, (away, 0), (away, 10000), (away, 2000))
        self.assertEqual(trial.refusal.rule, "ERR02")
        self.assertEqual(self.judged(batch, [*trials, trial], "twisted"), [set()] * 6 + [{"ERR02"}])
        ed.view.transaction("Move")
        ed.top.shapes(ed.top.layout().layer(*editor.LAYERS["M2"])).insert(
            pya.Path([P(away, 0), P(away, 10000), P(away, 2000)], 3000, 1500, 1500))
        ed.view.commit()
        live.settle()
        self.assertEqual([f.rule for _, faults in panel.passing.marked for f in faults], ["ERR02"])

    def test_diagonal_with_short_end(self):
        """The check of the click leaves the cap out. A short last segment has a grid outline only with it."""
        ed, batch = self.start("inv"), live.Batch()
        work = live.Live(ed, "inv", batch, random.Random(0))
        trial = self.draw_path(work, "M2", 3400, (43600, -20300), (46100, -22800), (57700, -22800), (57700, -23850))
        self.assertFalse(trial.stage, trial.refusal)
        self.assertEqual(self.judged(batch, [trial], "diagonal"), [set()])

    def place(self, ed, name, x, y):
        library, top = schematic._library(), ed.top
        ed.view.transaction("Create instance")
        cell = top.layout().add_pcell_variant(library, library.layout().pcell_id(name), {})
        top.insert(pya.CellInstArray(cell, pya.Trans(P(x, y) - P())))
        ed.view.commit()
        live.settle()
        return not ed.guard.vetoed

    def test_devices_before_their_surroundings(self):
        """A bare MOS or a tap may come before the well, the gate contact and the wires."""
        ed = self.start("inv")
        for name, y in (("fet_n", 0), ("fet_p", 28000), ("cont_n", 60000), ("cont_p", -30000)):
            with self.subTest(name=name):
                self.assertTrue(self.place(ed, name, 60000, y), ed.rejected)
                self.assertFalse(panel.passing.marked)  # Not finished is not broken.
        # Too close to the device that is there. It still stops.
        self.assertFalse(self.place(ed, "fet_n", 7000, 0))

    def test_frames_of_a_lost_well(self):
        """An edit that takes away what a device needs broke it, although another shape could repair it."""
        for name, change in (("delete", lambda s: s.delete()), ("move", lambda s: s.transform(pya.Trans(0, 40000)))):
            with self.subTest(name=name):
                ed = self.start("inv")
                well, = ed.top.shapes(ed.top.layout().find_layer(*editor.LAYERS["WN"])).each()
                ed.view.transaction(name.capitalize())
                change(well)
                ed.view.commit()
                live.settle()
                self.assertIn("GA.BG", {f.rule for _, faults in panel.passing.marked for f in faults})
                self.assertIn("GA.BG", {v.rule for v in ed.issues})
        # Moving it on leaves the same violation. It is not new.
        ed.view.transaction("Move")
        well, = ed.top.shapes(ed.top.layout().find_layer(*editor.LAYERS["WN"])).each()
        well.transform(pya.Trans(0, 1000))
        ed.view.commit()
        live.settle()
        self.assertNotIn("GA.BG", {f.rule for _, faults in panel.passing.marked for f in faults})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LiveOfficial)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("The dock and the official deck disagree")
