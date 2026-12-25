# SPDX-License-Identifier: GPL-3.0-or-later
"""What is computed in the pause after a click makes the first motions cheap and never changes them."""
# penguin: default mode
# penguin: default devices
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_motion_cost as motions
import test_stock_gui as gui
from penguin import ahead, move_guides, move_snap, path_keepout, stock_move, ui

panel, hooks = ui.panel, ui.panel.stock_preview


def counted(owner, name):
    """Patch a method so that it goes on to work, and tell how often it has run."""
    real, calls = getattr(owner, name), []

    def run(self, *args, **kwargs):
        calls.append(name)
        return real(self, *args, **kwargs)
    return patch.object(owner, name, run), calls


class Ahead(motions.MotionCost):
    test_motions = None  # Only the scenes of that test are used here.

    def answers(self, gesture, design, count=None):
        """What each motion of a scene shows."""
        self.open(design)
        found = []
        for at in getattr(self, gesture)()[:count]:
            # A slow check waits for the pointer to rest, and a slow motion counts as rest. Neither may decide here.
            with patch.object(stock_move, "time", SimpleNamespace(thread_time=lambda: 0)), \
                    patch.object(hooks, "_rest", SimpleNamespace(start=lambda ms: None, stop=lambda: None)):
                self.hover(*at)
            result = hooks.steer.result
            found.append(str((panel.status.text, str(result.path) if result else "", sorted((f.rule, f.message, str(f.box)) for f in hooks.faults),
                          str(sorted(hooks.move.kept.items())) if hooks.move else "", sorted(map(str, hooks.flight.lines)))))
        self.doCleanups()
        return found

    def test_same_answers(self):
        for gesture, design, count in (("path_GC", "dffs", None), ("path_crowd", "nand", 15), ("path_45", "nand", 15),
                                       ("move_device", "nand", 15), ("move_wire", "nand", 15), ("move_wire", "dffs", 15)):
            with self.subTest(scene=gesture, design=design):
                ready = self.answers(gesture, design, count)
                with patch.object(ahead.Ahead, "ask", lambda self, steps: None):
                    plain = self.answers(gesture, design, count)
                self.assertEqual(ready, plain)
                self.assertGreater(len(set(ready)), 5)

    def settled(self):
        for _ in range(20):
            if hooks.ahead.steps is None:
                return
            gui.settle()
        self.fail("The preparation does not end")

    def test_first_motion_of_a_device(self):
        self.open("nand")
        points = self.move_device()
        self.settled()
        watch, calls = counted(move_guides.Carried, "__init__")
        with watch:
            for at in points[1:6]:
                self.hover(*at)
        self.assertTrue(hooks.flight.lines)
        self.assertEqual(calls, [])

    def test_first_motion_of_a_wire(self):
        self.open("dffs")
        points = self.move_wire()
        self.settled()
        watch, calls = counted(move_snap.Spacing, "_compute")
        with watch:
            for at in points[1:6]:
                self.hover(*at)
        self.assertIsNotNone(hooks.move.spacing.zone)
        self.assertEqual(calls, [])

    def test_first_motion_of_a_path(self):
        """Also where the wire first touches a gate and so takes its net."""
        self.open("dffs")
        points = self.path_GC()
        self.settled()
        seen = set()
        for at in points:
            watch, calls = counted(path_keepout.Area, "__init__")
            with watch, patch.object(ahead.Ahead, "ask", lambda self, steps: None):
                self.hover(*at)
            self.assertEqual(calls, [], at)
            seen.add(str(hooks.steer.area.net))
            hooks.ahead.ask(hooks.steer.prepare(hooks.steer.sought))
            self.settled()
        self.assertGreater(len(seen), 1)

    def test_gap_of_the_own_net_waits_for_the_pointer(self):
        """A prepared border does not hold the wire before the pointer has been near."""
        self.open("dffs")
        self.path_GC()
        self.settled()
        areas = [a for k, a in hooks.steer.areas.items() if k != "work"]
        self.assertTrue(areas)
        self.assertTrue(all(a._around is None for a in areas))

    def test_dropped(self):
        """Escape and the next motion stop what is still to do."""
        self.open("dffs")
        points = self.move_wire()
        for after in (lambda: self.hover(*points[1]), self.view.cancel):
            hooks.ahead.ask(iter(range(1000000)))
            after()
            self.assertIsNone(hooks.ahead.steps)
        failed = []

        def broken():
            failed.append(1)
            raise ValueError("as a motion would")
            yield
        hooks.ahead.ask(broken())
        gui.settle()
        self.assertEqual((failed, hooks.ahead.steps), ([1], None))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Ahead)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Preparation failed")
