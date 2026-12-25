# SPDX-License-Identifier: GPL-3.0-or-later
"""Several KLayouts for one suite: everything runs once, and nothing that is missing passes.

penguin/suites.py and penguin/tests/shards.py with a small suite, in processes of plain Python.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
import suites as runner

SUITE = '''
import os, sys, time, unittest
import shards
import tempfile
from pathlib import Path

class Small(unittest.TestCase):
    def test_a(self): time.sleep(.05)
    def test_b(self): self.assertTrue(True)
    def test_c(self): pass
    @shards.split
    def test_scenes(self):
        for scene in shards.part("vwxyz"):
            time.sleep(.02)
            with self.subTest(scene=scene):
                pass  # HERE

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Small)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Small failed")
'''
START = "import runpy, sys; [runpy.run_path(p, run_name='__main__') for p in sys.argv[1:]]"
ALL = 8


class Shards(unittest.TestCase):
    def run_parts(self, count, text=SUITE, shuffle=""):
        """The verdict, the log and the names of what there was to do."""
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            suite, claims = folder / "small.py", folder / "small.claims"
            suite.write_text(text)
            claims.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("PENGUIN_") and k != "PYTHONHOME"}
            env["PENGUIN_SHUFFLE"] = shuffle
            if count > 1:
                env["PENGUIN_CLAIMS"] = str(claims)
            parts = []
            for i in range(1, count + 1):
                with open(folder / f"small.{i}.log", "w") as log:
                    parts.append(subprocess.Popen(["python3", "-c", START, str(here / "shards.py"), str(suite)],
                                                  env=dict(env, PENGUIN_UNITS=str(folder / f"small.{i}.jsonl")),
                                                  stdout=log, stderr=subprocess.STDOUT))
            for i, part in enumerate(parts, 1):
                (folder / f"small.{i}.code").write_text(str(part.wait(timeout=60)))
            stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
            try:
                failed = runner.judge(folder, "small", count, folder / "small.log")
            finally:
                sys.stderr.close()
                sys.stderr = stderr
            units = folder / "small.units"
            return failed, (folder / "small.log").read_text(), units.read_text() if units.exists() else ""

    def test_same_as_one(self):
        """One, or several in any order: the same tests and scenes, each once."""
        failed, log, whole = self.run_parts(1)
        self.assertFalse(failed, log)
        self.assertEqual(len(whole.splitlines()), ALL)
        for count, shuffle in ((2, ""), (3, "seed"), (12, "")):  # More than there is to do is no fault.
            with self.subTest(count=count):
                failed, log, units = self.run_parts(count, shuffle=shuffle)
                self.assertFalse(failed, log)
                self.assertEqual(units, whole)
                self.assertEqual(len(re.findall(r"SCENE ", log)), 5)
                self.assertIn(f"{ALL} tests and scenes in {count} KLayouts", log)

    def test_faults(self):
        """A scene that fails, a process that dies or leaves its loop, a list that differs, and nothing to do."""
        here = "pass  # HERE"
        for name, text, words in (
                ("fails", SUITE.replace(here, "self.assertNotEqual(scene, 'x')"), ("scene='x'", "ended with 1")),
                ("dies", SUITE.replace(here, "if scene == 'x': os._exit(0)"), ("Ran 0 times instead of 1", ": 'x'")),
                ("leaves", SUITE.replace(here, "pass\n            if scene == 'x': break"), ("Ran 0 times instead of 1", ": 'x'")),
                ("differs", SUITE.replace('part("vwxyz")', 'part(["v", os.getpid()])'), ("did not find the same",)),
                ("test dies", SUITE.replace("time.sleep(.05)", "os._exit(0)"), ("Ran 0 times", "test_a")),
                ("empty", SUITE.replace("(Small)", "(unittest.TestCase)"), ("No test ran",)),
                ("not marked", SUITE.replace("    @shards.split\n", ""), ("needs @shards.split",)),
                ("no scenes", SUITE.replace("shards.part(", "list("), ("has @shards.split and no scenes",))):
            with self.subTest(name):
                self.assertNotEqual(text, SUITE)
                failed, log, _ = self.run_parts(3, text)
                self.assertTrue(failed)
                for word in words:
                    self.assertIn(word, log)

    def test_records(self):
        """What two processes both did, or none."""
        plan = dict(tests=["a", "b"], split=[])
        a, b = (dict(test=n, seconds=1) for n in "ab")
        end = dict(end=1)
        self.assertEqual(runner.compare([[plan, a, end], [plan, b, end]])[0], [])
        for records, word in (([[plan, a, b, end], [plan, b, end]], "Ran 2 times instead of 1: b"),
                              ([[plan, a, end], [plan, end]], "Ran 0 times instead of 1: b"),
                              ([[plan, a, end], [plan, b]], "Part 2 did not end"),
                              ([[plan, a, b, end], []], "did not find the same")):
            self.assertIn(word, " ".join(runner.compare(records)[0]))

    def test_time_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for i, code in ((1, "0"), (2, "124")):
                (folder / f"s.{i}.code").write_text(code)
                (folder / f"s.{i}.log").write_text("")
            stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
            try:
                self.assertTrue(runner.judge(folder, "s", 2, folder / "s.log"))
            finally:
                sys.stderr.close()
                sys.stderr = stderr
            self.assertIn("its time ran out", (folder / "s.log").read_text())

    def test_scene_names(self):
        """A set has another order in every process, and each has its own temporary folder."""
        text = SUITE.replace('part("vwxyz")', 'part([(c, {"a", "b", "c", "d", "e"}, object(),\n'
                             '                                     Path(tempfile.mkdtemp()) / c) for c in "vwxyz"])')
        failed, log, units = self.run_parts(4, text)
        self.assertFalse(failed, log)
        self.assertIn("'v', {'a', 'b', 'c', 'd', 'e'}, <object object>", units)

    def test_number(self):
        """The seconds of the last run say how many KLayouts a suite is worth."""
        def parts(name, fixed, *seconds):
            return runner.parts(name, {name: dict(fixed=fixed, units={str(i): s for i, s in enumerate(seconds)})})[0]
        self.assertEqual(parts("test_shards", 5, *[10] * 20), 5)
        self.assertEqual(parts("test_shards", 5, 1, 2), 1)
        self.assertEqual(parts("test_shards", 5, 90, 10, 10), 2)
        self.assertEqual(parts("test_shards", 5, *[30] * 100), runner.MOST)
        self.assertEqual(parts("test_shards", 200), 1)
        self.assertEqual(parts("test_device_rate", 5, *[10] * 20), 1)  # It judges a speed.
        for name in ("test_shards", "test_device_rate"):
            self.assertEqual(runner.parts(name, {})[0], 4 if name == "test_shards" else 1)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Shards)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Shards failed")
