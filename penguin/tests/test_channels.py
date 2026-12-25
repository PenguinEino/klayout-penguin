# SPDX-License-Identifier: GPL-3.0-or-later
"""The seven circuits, wired by a helper of the tests, pass the official checks after a restart.

penguin/audit.py requires all 14 results.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, verify

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import examples
import together


def reopen(root):
    """Run in a fresh KLayout. Only the files on disk survive the boundary."""
    manifest = []
    checks = together.Verifications()
    for path in sorted(root.glob("*/project.json")):
        case = path.parent.name
        for ext in ("gds", "oas"):
            layout = pya.Layout()
            layout.read(str(path.with_suffix("." + ext)))
            top = layout.top_cell()
            spec = schematic.load(path, top)
            snapshot = editor.snapshot(top, spec)
            issues = snapshot.report(True)
            if issues or snapshot.flightlines():
                raise AssertionError(f"{case}.{ext}: {issues}")

            def judge(signoff, path=path, case=case, ext=ext, anchors=len(snapshot.anchors)):
                result = dict(case=case, format=ext, anchors=anchors,
                              drc=signoff["drc_count"], lvs=signoff["lvs_match"])
                print(json.dumps(result, sort_keys=True), flush=True)
                hashes = {Path(k).name: v for group in ("input_sha256", "report_sha256")
                          for k, v in signoff[group].items()}
                hashes["schematic"] = signoff["source_sha256"]
                hashes["project." + ext] = verify.digest(path.with_suffix("." + ext))
                manifest.append(dict(result, sha256=hashes))
                (path.parent / (ext + ".json")).write_text(json.dumps(result))
            checks.run(top, spec, path.parent / ext, judge)
    checks.finish()
    (root / "channel-results.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


class ChannelTest(unittest.TestCase):
    def setUp(self):
        folder = os.environ.get("PENGUIN_RESULTS")
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            self.root = Path(tempfile.mkdtemp(prefix="channels-", dir=folder))
            print(f"Evidence in {self.root}", flush=True)
        else:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self.root = Path(tmp.name)
        self.paths = examples.make(self.root)

    def test_signoff_after_restart(self):
        counts = {}
        for case, path in self.paths.items():
            spec = schematic.read(path)
            layout = pya.Layout()
            top = layout.create_cell(spec["cell"])
            schematic.apply(top, spec)
            channels.prepare(top, spec)
            initial = editor.snapshot(top, spec)
            self.assertTrue(initial.flightlines())
            steps = channels.plan(initial)
            self.assertTrue(steps)
            self.assertEqual(initial.anchors, editor.snapshot(top, spec).anchors)
            channels.apply(top, spec, steps)
            final = editor.snapshot(top, spec)
            self.assertEqual(final.report(True), [])
            self.assertEqual(final.flightlines(), [])
            counts[case] = len(final.anchors)
            work = self.root / case
            work.mkdir()
            schematic.save(work / "project.json", spec, top)
            for ext in ("gds", "oas"):
                top.write(str(work / ("project." + ext)))
            with self.assertRaisesRegex(ValueError, "fresh placement"):
                channels.prepare(top, spec)
            self.assertEqual(final.anchors, editor.snapshot(top, spec).anchors)

        subprocess.run(["klayout", "-e", "-z", "-nc", "-r", str(Path(__file__).resolve())],
                       env=dict(os.environ, PENGUIN_REOPEN=str(self.root)), check=True, timeout=600)
        for case, count in counts.items():
            for ext in ("gds", "oas"):
                with self.subTest(case=case, format=ext):
                    record = json.loads((self.root / case / (ext + ".json")).read_text())
                    self.assertEqual(record, dict(case=case, format=ext, anchors=count, drc=0, lvs=True))


if __name__ == "__main__":
    if "PENGUIN_REOPEN" in os.environ:
        reopen(Path(os.environ["PENGUIN_REOPEN"]))
    else:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(ChannelTest)
        if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
            raise RuntimeError("Channel tests failed")
