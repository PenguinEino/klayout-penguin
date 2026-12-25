# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""A port label that differs from the schematic only in case. The deck reads one name, and so does Penguin."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
import plain_circuits as plain
import plain_flow
from penguin import editor, explain_layout, schematic, strict_audit, submission, verify


class LabelCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="label-case-", dir=os.environ.get("PENGUIN_RESULTS")))
        cls.sheet = examples.make(cls.root / "sch")["inv"]

    def design(self):
        spec = schematic.read(self.sheet)
        layout = pya.Layout()
        self.addCleanup(layout._destroy)
        layout.technology_name = "TR-1um"
        top = layout.create_cell(spec["cell"])
        plain.place(top, spec)
        plain.finish(top, spec)
        return top, spec

    @staticmethod
    def label(top, name):
        return next(s for s in
                    top.shapes(top.layout().layer(*editor.LABELS["M1"])).each(pya.Shapes.STexts) if s.text_string == name)

    def judge(self, top, spec, name):
        """(official, Penguin), and the official deck started without Penguin has to agree."""
        gds = self.root / f"{name}.gds"
        top.write(str(gds))
        report = verify.run(top, spec, self.root / name)
        stock = plain_flow.check(self.sheet, gds, spec["cell"], self.root / f"{name}-stock")
        self.assertEqual((stock.drc.total(), stock.lvs), (report["drc_count"], report["deck_lvs_match"]))
        return report

    def test_lower_case_passes_everywhere(self):
        top, spec = self.design()
        digest = schematic._binding_digest(top, spec)
        for name in ("Y", "A", "VDD"):
            self.label(top, name).text_string = name.lower()
        self.assertFalse(explain_layout.Terminals(top, spec).faults)
        state = editor.snapshot(top, spec)
        self.assertEqual((state.report(True), state.flightlines()), ([], []))
        self.assertFalse(editor.anchors(top, spec).unknown_labels)
        self.assertEqual(schematic._binding_digest(top, spec), digest)
        report = self.judge(top, spec, "lower")
        self.assertEqual((report["drc_count"], report["deck_lvs_match"], report["lvs_match"], report["port_error"]),
                         (0, True, True, ""))
        strict_audit.inspect(Path(report["directory"]), verify.revision(top), attached=spec)
        job = submission.Job(top, spec, self.root / "submission", None)
        try:
            while not job.poll():
                pass
            self.assertEqual((job.result["lvs_match"], job.result["port_error"]), (True, ""))
        finally:
            job.cancel()
        # Update leaves the text as the user wrote it.
        schematic.apply(top, spec, plain=True)
        self.label(top, "y")

    def test_further_labels_on_the_wire(self):
        """The deck reads Y and y on one wire as a third name, so one wire has one spelling."""
        for i, (own, extra, net, match) in enumerate((
                ("y", "y", "Y", True), ("Y", "y", "Y", False), ("y", "Y", "Y", False), ("y", "y", "A", False))):
            with self.subTest(own=own, extra=extra, net=net):
                top, spec = self.design()
                text = self.label(top, net).text.dup()
                text.string = extra
                text.move(200, 0)
                self.label(top, "Y").text_string = own
                top.shapes(top.layout().layer(*editor.LABELS["M1"])).insert(text)
                self.assertEqual(not editor.snapshot(top, spec).report(True), match)
                self.assertEqual(self.judge(top, spec, f"further-{i}")["lvs_match"], match)

    def test_retyping_the_label_is_accepted(self):
        top, spec = self.design()
        before = editor.snapshot(top, spec)
        self.label(top, "Y").text_string = "y"
        self.assertEqual(editor.snapshot(top, spec).violations_since(before), [])

    def test_other_labels_still_fail(self):
        def swap(top):
            one, other = self.label(top, "A"), self.label(top, "Y")
            one.text_string, other.text_string = "y", "a"

        def drop(top):
            self.label(top, "Y").delete()

        def double(top):
            self.label(top, "A").text_string = "y"

        def other(top):
            self.label(top, "Y").text_string = "out"

        for change in (swap, drop, double, other):
            with self.subTest(change=change.__name__):
                top, spec = self.design()
                change(top)
                self.assertTrue(explain_layout.Terminals(top, spec).faults)
                self.assertFalse(self.judge(top, spec, change.__name__)["lvs_match"])


if not unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(LabelCase)).wasSuccessful():
    raise RuntimeError("Label case checks failed")
