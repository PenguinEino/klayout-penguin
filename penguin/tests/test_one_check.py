# SPDX-License-Identifier: GPL-3.0-or-later
"""DRC alone and LVS alone from the toolbar: the official decks as they are, and never a pass for what did not run."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
from penguin import dimension, editor, streams, strict_audit, ui, verify, wording
import channels
import examples
import result_rows
from verification_steps import launched

wording.language = "en"
dock, win = ui.panel, ui.panel.window
dock.timer.stop()
dock.on_save.box.checked = False
win.show()
root = Path(tempfile.mkdtemp(prefix="one-check-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
PDK = Path(os.environ["PDK_ROOT"]) / editor.PROCESS.name
DECK = {"DRC": PDK / editor.PROCESS.drc_deck, "LVS": PDK / editor.PROCESS.lvs_deck}


def tick():
    dock.call(dock.tick)


def settle():
    for _ in range(5):
        pya.QApplication.processEvents()


def finish(limit=90):
    end = time.monotonic() + limit
    while dock.job:
        assert time.monotonic() < end
        tick()
        time.sleep(.02)
    return dock.report


def verdict():
    return dock.bottom.verdict.text


class OneCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path(examples.make(root / "circuits")["inv"])
        dock.generate(cls.source)
        channels.place_and_route(dock)
        cls.gds = root / "inv.gds"
        dock.save(cls.gds)
        win.close_current_view()

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(dir=root))
        self.addCleanup(dock.shutdown_verification)
        self.open(self.gds)

    def open(self, path):
        win.load_layout(str(path), 1)
        self.addCleanup(self.close, win.current_view())
        dock.attach()
        tick()
        self.ed = dock.require()
        dock.verify_folders[self.ed] = self.folder

    def close(self, view):
        if not view._destroyed():
            win.current_view_index = next(i for i in range(win.views()) if win.view(i) == view)
            win.close_current_view()
            tick()

    def press(self, name):
        dock.buttons[name].click()
        self.assertTrue(dock.job, dock.status.text)
        return dock.job

    def edit(self, *box, layer="M1"):
        self.ed.view.transaction("edit")
        self.ed.top.shapes(self.ed.top.layout().layer(*editor.LAYERS[layer])).insert(pya.Box(*box))
        self.ed.view.commit()
        tick()

    def damage(self):
        """Too narrow metal, and a label that no longer names its net."""
        self.ed.protect = False
        self.edit(200000, 200000, 200500, 210000)
        label = next(s for _, shapes in editor.layers(self.ed.top, editor.LABELS) for s in shapes.each()
                     if s.is_text() and s.property(122))
        self.ed.view.transaction("label")
        label.text_string = "WRONG"
        self.ed.view.commit()
        tick()

    def alone(self, name, other):
        """One deck, unmodified, and nothing said about the other."""
        job = self.press(name)
        self.assertIs(launched(dock), job)
        self.assertEqual((job.checks, len(job.processes)), ((name,), 1))
        self.assertRegex(verdict(), rf"^{name} \d+:\d\d$")
        self.assertTrue(dock.buttons[name].checked and dock.buttons[name].enabled)
        for greyed in (other, "Submission check", "Open saved results"):
            self.assertFalse(dock.buttons[greyed].enabled or dock.buttons[greyed].checked, greyed)
        self.assertIn("Press the same button again", dock.bottom.verdict.toolTip)
        report = finish()
        self.assertTrue(report, dock.status.text)
        command, = report["commands"]
        self.assertIn(str(DECK[name]), command)
        self.assertEqual(report["input_sha256"][str(DECK[name].resolve())], verify.digest(DECK[name]))
        self.assertNotIn(str(DECK[other].resolve()), report["input_sha256"])
        folder = Path(report["directory"])
        record = folder / f"{name.lower()}.json"
        self.assertEqual(json.loads(record.read_text()), report)
        self.assertFalse((folder / "result.json").exists() or (folder / ".incomplete").exists())
        self.assertFalse(dock.buttons[name].checked)
        for each in ("DRC", "LVS", "Submission check"):
            self.assertTrue(dock.buttons[each].enabled, each)
        return report

    def not_a_full_result(self, report, name):
        """Neither the strict audit nor Open saved results takes it for one."""
        folder = Path(report["directory"])
        with self.assertRaises((ValueError, OSError)):
            strict_audit.inspect(folder, verify.revision(self.ed.top), attached=self.ed.project)
        with self.assertRaisesRegex(ValueError, "result.json"):
            dock.restore.start(folder / name)
        self.assertFalse(dock.report or dock.restore.worker)

    def test_drc_alone(self):
        report = self.alone("DRC", "LVS")
        self.assertEqual((report["drc_count"], report["lvs_match"], report["deck_lvs_match"]), (0, None, None))
        self.assertEqual((verdict(), dock.results.text), ("DRC 0 · LVS —", "DRC 0 · LVS not run"))
        dock.buttons["Findings"].click()
        found = dock.findings
        self.assertTrue(found.dialog.isVisible())
        self.assertRegex(result_rows.verdict(found), "△ LVS not run.*✓ DRC")
        self.assertIn("not compared with the schematic", found.summary.text)
        self.assertFalse(found.results or found.entries)
        self.assertNotIn("matches", found.summary.text)
        self.not_a_full_result(report, "drc.json")
        self.press("DRC")
        finish()
        found.open()
        # An edit ends it.
        self.edit(300000, 300000, 310000, 310000)
        self.assertEqual((dock.report, verdict()), (None, "DRC — · LVS —"))
        self.assertTrue(found.dialog.isHidden())

    def test_lvs_alone(self):
        report = self.alone("LVS", "DRC")
        self.assertEqual((report["drc_count"], report["lvs_match"]), (None, True))
        self.assertEqual((verdict(), dock.results.text), ("DRC — · LVS match", "DRC not run · LVS match"))
        dock.buttons["Findings"].click()
        found = dock.findings
        self.assertRegex(result_rows.verdict(found), "✓ LVS.*△ DRC not run")
        self.assertIn("design rules were not checked", found.summary.text)
        self.assertNotIn("no design rule violations", found.summary.text)
        self.not_a_full_result(report, "lvs.json")

    def test_same_counts_as_both(self):
        """A faulty layout: each deck alone finds what it finds in the run of both."""
        self.damage()
        dock.run_verify(self.folder)
        both = finish()
        self.assertTrue(both["drc_count"] and both["lvs_match"] is False, dock.results.text)
        dock.show_findings()
        want = [(f.code, f.where, f.detail, str(f.box)) for f in dock.findings.results]
        got = []
        for name, key in (("DRC", "drc_count"), ("LVS", "lvs_match")):
            self.press(name)
            report = finish()
            self.assertEqual(report[key], both[key])
            self.assertTrue(dock.findings.dialog.isVisible() and dock.findings.report is report)  # Opens by itself.
            self.assertEqual(dock.other_half, None)
        got = [(f.code, f.where, f.detail, str(f.box)) for f in dock.findings.results]
        self.assertEqual(got, want)  # The second press completes the first.
        self.assertEqual(verdict(), f"DRC {both['drc_count']} · LVS mismatch")

    def test_one_completes_the_other(self):
        for first, second, half in (("DRC", "LVS", "DRC 0 · LVS —"), ("LVS", "DRC", "DRC — · LVS match")):
            dock.invalidate_report("again")
            self.press(first)
            before = finish()
            self.assertEqual(verdict(), half)
            self.press(second)
            self.assertEqual(verdict()[:4], second + " ")  # No verdict while the other one runs.
            self.assertIs(dock.report, before)
            report = finish()
            self.assertEqual(verdict(), "DRC 0 · LVS match")
            self.assertTrue(report["drc_count"] == 0 and report["lvs_match"] is True)
            self.assertEqual(report["drc_report"] if first == "DRC" else report["lvs_report"],
                             before["drc_report"] if first == "DRC" else before["lvs_report"])
            self.assertLessEqual(set(before["report_sha256"]), set(report["report_sha256"]))
            tick()
            self.assertIs(dock.report, report)
        # A changed file of either run withdraws both.
        path = Path(report["drc_report"])
        kept = path.read_bytes()
        path.write_bytes(kept + b"\n")
        tick()
        self.assertEqual((dock.report, verdict()), (None, "DRC — · LVS —"))

    def faulty(self):
        """Both decks have something to say, and the list with the DRC result is open."""
        self.damage()
        win.resize(1300, 900)
        self.press("DRC")
        report = finish()
        self.assertTrue(report["drc_count"], dock.results.text)
        self.found = dock.findings
        self.assertTrue(self.found.dialog.isVisible())
        # Not the height that an earlier test left. Below about 200 px the list of the editor makes it taller.
        win.resizeDocks([self.found.dialog], [self.found.dialog.sizeHint().height], pya.Qt.Vertical)
        settle()
        self.size = self.canvas()
        return report

    @staticmethod
    def canvas():
        canvas = dimension.canvas(win.current_view())
        return canvas.width, canvas.height

    def watched(self, while_running=lambda: None):
        """Until the run ends the list stays open and the canvas keeps its size."""
        end = time.monotonic() + 90
        while True:
            settle()
            self.assertEqual((self.found.dialog.isVisible(), self.canvas()), (True, self.size))
            if not dock.job:
                return dock.report
            while_running()
            self.assertLess(time.monotonic(), end)
            tick()
            time.sleep(.02)

    def rows(self, name):
        return [result_rows.cells(i) for i in result_rows.items(getattr(self.found, name.lower()))]

    def test_the_list_stays_open_while_the_other_runs(self):
        before = self.faulty()
        found, drc = self.found, self.rows("DRC")
        self.assertTrue(drc and not self.rows("LVS"))
        result_rows.select(found, 0)
        problem, marks, box = found.entries[found.chosen], dock.focus[:], str(self.ed.view.box())
        self.assertTrue(marks)

        def same():
            self.assertEqual((self.rows("DRC"), dock.focus, str(self.ed.view.box())), (drc, marks, box))
            self.assertEqual(found.drc.tree.currentItem.text(0), drc[0][0])

        def running():
            same()
            self.assertEqual((self.rows("LVS"), found.report), ([], before))
            self.assertRegex(result_rows.verdict(found), "LVS running.*✕ DRC")
            self.assertRegex(verdict(), r"^LVS \d+:\d\d$")

        self.press("LVS")
        report = self.watched(running)
        self.assertTrue(report["drc_count"] == before["drc_count"] and report["lvs_match"] is False)
        self.assertIs(found.report, report)
        same()  # Only the LVS rows are new.
        self.assertTrue(self.rows("LVS") and "✕ LVS" in result_rows.verdict(found))
        now = found.entries[found.chosen]
        self.assertEqual((now.title, str(now.box), now.places[0].code), (problem.title, str(problem.box), problem.places[0].code))
        self.assertIs(found.nodes[found.chosen], found.drc.tree.currentItem)
        found.show()  # The kept row still leads to its place.
        self.assertTrue(dock.focus)

        # LVS once more: what it said before leaves at once, and DRC stays even when LVS is stopped.
        def again():
            self.assertEqual((self.rows("LVS"), self.rows("DRC")), ([], drc))
            self.assertIsNone(dock.report["lvs_match"])
        self.press("LVS")
        again()
        self.press_to_stop("LVS")
        self.watched()
        again()
        self.assertEqual(verdict(), f"DRC {before['drc_count']} · LVS —")
        # Also when it fails.
        self.press("LVS")
        launched(dock).deadline = 0
        self.watched()
        again()
        self.assertIn("timed out", dock.status.text)
        self.press("LVS")
        self.watched(again)
        self.assertTrue(self.rows("LVS") and self.rows("DRC") == drc)

    def test_head_while_it_runs(self):
        """The running side says only that it runs, in the plain color. Stopped or failed, it says again what it said."""
        self.addCleanup(setattr, wording, "language", wording.language)
        self.damage()
        win.resize(1300, 900)
        shown = pya.QTextDocument()

        def head(name):
            """Its text, its color, and whether it has the room it needs."""
            label = getattr(self.found, name.lower()).head
            shown.setHtml(label.text)
            settle()
            self.assertGreaterEqual(label.width, label.sizeHint().width)
            return shown.toPlainText().strip(), re.findall(r"color:(#\w+)", label.text)

        for first, second in (("DRC", "LVS"), ("LVS", "DRC")):
            for language, runs, idle in (("en", "running", "not run"), ("ja", "検証中", "未実行")):
                with self.subTest(second, language=language):
                    wording.language = language
                    dock.invalidate_report("again")
                    self.press(first)
                    finish()
                    self.found = dock.findings
                    kept, before = head(first), head(second)
                    self.assertTrue(kept[0].startswith(f"✕ {first} "), kept)
                    self.assertEqual(before, (f"△ {second} {idle}", ["#d98a00"]))
                    running = f"{second} {runs}", []
                    self.press(second)
                    self.assertEqual((head(second), head(first)), (running, kept))
                    self.press_to_stop(second)
                    self.assertEqual((head(second), head(first)), (before, kept))
                    self.press(second)
                    launched(dock).deadline = 0
                    self.assertEqual(head(second), running)
                    tick()
                    self.assertFalse(dock.job)
                    self.assertEqual((head(second), head(first)), (before, kept))
                    self.press(second)
                    finish()
                    ended = head(second)
                    self.assertTrue(ended[0].startswith(f"✕ {second} ") and ended[1] == ["#e5484d"], ended)
                    # Once more: the old verdict does not stand there while a new one is made.
                    self.press(second)
                    self.assertEqual((head(second), head(first)), (running, kept))
                    self.press_to_stop(second)
                    self.assertEqual(head(second), before)

    def test_both_again_keep_the_list_open(self):
        """Nothing official is left to show, so it is the list of the editor until the end."""
        self.faulty()
        self.press("LVS")
        self.watched()
        self.found.again.click()
        self.assertEqual(dock.job.checks, ("DRC", "LVS"))

        def running():
            self.assertFalse(dock.report or self.found.report or self.found.entries)
            self.assertTrue(dock.issues.isVisible() and not self.found.split.isVisible())
            self.assertIn("before the official", self.found.summary.text)
        self.watched(running)
        self.assertTrue(self.rows("LVS") and self.rows("DRC") and self.found.split.isVisible())

    def test_an_edit_ends_what_the_list_says(self):
        """The DRC result is about the layout before the edit. It neither stays nor joins the LVS of now."""
        self.faulty()
        self.press("LVS")
        self.edit(300000, 300000, 310000, 310000)
        self.assertEqual((dock.report, self.found.report, self.found.entries), (None, None, []))
        self.assertTrue(self.found.dialog.isHidden())
        finish()
        self.assertEqual((dock.report, verdict()), (None, "DRC — · LVS —"))
        self.press("LVS")
        report = finish()
        self.assertIsNone(report["drc_count"])
        self.assertFalse(self.rows("DRC"))

    def test_an_edit_that_no_tick_has_seen(self):
        self.faulty()
        self.ed.top.shapes(self.ed.top.layout().layer(*editor.LAYERS["M1"])).insert(pya.Box(300000, 300000, 310000, 310000))
        self.press("LVS")
        self.assertFalse(dock.report or self.found.report or self.found.entries)
        finish()
        self.assertFalse(dock.report and dock.report["drc_count"] is not None)

    def test_rebuild_while_the_other_runs(self):
        """The list is open now while LVS runs. A repair from it ends both halves, so both run again."""
        self.faulty()
        lvs = self.press("LVS")
        with patch.object(self.found, "_problem", return_value=SimpleNamespace(fix="M7")), \
                patch("penguin.reports.rebuild.place", side_effect=lambda ed, fix: self.edit(300000, 300000, 310000, 310000)):
            self.found.rebuild()
        self.assertTrue(lvs.cancelled)
        self.assertEqual(dock.job.checks, ("DRC", "LVS"))
        self.assertIsNone(dock.report)

    def test_never_joined(self):
        """Another layout, tool or deck. The result of the last run then stands alone."""
        self.press("DRC")
        drc = finish()
        self.edit(300000, 300000, 310000, 310000)
        self.assertIsNone(dock.report)
        self.press("LVS")
        lvs = finish()
        self.assertEqual(verdict(), "DRC — · LVS match")
        with self.assertRaises(ValueError):
            verify.join(drc, lvs)
        same = dict(drc, layout_sha256=lvs["layout_sha256"])
        verify.join(same, lvs)
        shared = next(iter(set(drc["input_sha256"]) & set(lvs["input_sha256"])), None)
        for change in ({"tool": {}}, {"cell": "OTHER"},
                       *([{"input_sha256": dict(drc["input_sha256"], **{shared: "0"})}] if shared else [])):
            with self.assertRaises(ValueError):
                verify.join(dict(same, **change), lvs)

    def test_press_again_to_stop(self):
        for name in ("DRC", "LVS", "Submission check"):
            job = self.press(name)
            if name != "Submission check":
                self.assertIs(launched(dock), job)
            processes = job.processes[:]
            self.press_to_stop(name)
            self.assertTrue(all(p.poll() is not None for p in processes) and (processes or name == "Submission check"))
            self.assertTrue(job.cancelled and job.result is None and job.incomplete.is_file(), name)
            self.assertEqual((dock.job, dock.report, verdict()), (None, None, "DRC — · LVS —"))
            self.assertIn("Cancelled", dock.status.text)
            for each in ("DRC", "LVS", "Submission check"):
                self.assertTrue(dock.buttons[each].enabled and not dock.buttons[each].checked, each)

    def press_to_stop(self, name):
        self.assertTrue(dock.buttons[name].enabled)
        dock.buttons[name].click()

    def test_edit_while_it_runs(self):
        for name in ("DRC", "LVS"):
            job = self.press(name)
            self.edit(300000, 300000, 310000, 310000 + len(name) * 1000 * (1 + (name == "LVS")))
            finish()
            self.assertIsNone(dock.report)
            self.assertIn("changed during verification", dock.status.text)
            self.assertEqual((job.result, verdict()), (None, "DRC — · LVS —"))
            self.assertFalse((job.directory / f"{name.lower()}.json").exists())

    def test_folder_is_asked_once(self):
        del dock.verify_folders[self.ed]
        with patch.object(ui, "pya") as api:
            api.FileDialog.get_existing_dir.return_value = ""
            dock.buttons["DRC"].click()
            self.assertFalse(dock.job or dock.verify_folders)  # The user has closed the dialog.
            api.FileDialog.get_existing_dir.return_value = str(self.folder)
            dock.buttons["DRC"].click()
            self.assertTrue(dock.job, dock.status.text)
            self.assertEqual(dock.job.directory.parent, self.folder)
            finish()
            api.FileDialog.get_existing_dir.side_effect = AssertionError("Asked again")
            self.press("LVS")
            finish()
        self.assertEqual(verdict(), "DRC 0 · LVS match")

    def test_verify_again(self):
        """Findings repeats what was run last: one deck, or both after both."""
        self.press("DRC")
        finish()
        dock.buttons["Findings"].click()
        dock.findings.again.click()
        self.assertEqual(dock.job.checks, ("DRC",))
        finish()
        self.press("LVS")
        finish()
        dock.buttons["Findings"].click()
        dock.findings.again.click()
        self.assertEqual(dock.job.checks, ("DRC", "LVS"))
        report = finish()
        strict_audit.inspect(Path(report["directory"]), verify.revision(self.ed.top), attached=self.ed.project)

    def test_without_a_schematic(self):
        path = self.folder / "plain.gds"
        path.write_bytes(Path(self.gds).read_bytes())
        self.assertFalse(streams.sidecar(path).exists())
        self.open(path)
        self.assertIsNone(self.ed.project)
        for name in ("LVS", "Place", "Update", "Xschem"):
            self.assertFalse(dock.buttons[name].enabled, name)
            self.assertIn("no schematic", dock.buttons[name].action.tool_tip, name)
        self.press("DRC")
        report = finish()
        self.assertEqual((report["drc_count"], report["lvs_match"], verdict()), (0, None, "DRC 0 · LVS —"))
        tick()
        self.assertIs(dock.report, report)
        dock.buttons["Findings"].click()
        self.assertRegex(result_rows.verdict(dock.findings), "△ LVS not run.*✓ DRC")
        self.assertTrue(dock.buttons["Submission check"].enabled)

    def test_changed_schematic(self):
        """DRC reads only the layout. LVS and what it says end with the schematic of the layout."""
        kept = self.source.read_bytes()
        self.addCleanup(self.source.write_bytes, kept)
        self.press("DRC")
        finish()
        self.press("LVS")
        finish()
        self.assertEqual(verdict(), "DRC 0 · LVS match")
        self.source.write_bytes(kept.replace(b"w=3.4u", b"w=6.8u", 1))
        self.assertNotEqual(self.source.read_bytes(), kept)
        tick()
        self.assertEqual(verdict(), "DRC — · LVS —")
        dock.buttons["LVS"].click()
        self.assertFalse(dock.job)
        self.assertIn("schematic changed", dock.status.text)
        self.press("DRC")
        report = finish()
        self.assertTrue(report, dock.status.text)
        tick()
        self.assertEqual((dock.report, verdict()), (report, "DRC 0 · LVS —"))
        dock.show_findings()
        self.assertTrue(dock.findings.dialog.isVisible())

    def test_other_tab(self):
        """A run keeps going behind another tab, and its result waits for the return."""
        first, tab = self.ed, win.current_view_index
        job = self.press("DRC")
        self.assertIs(launched(dock), job)
        self.open(self.gds)
        self.assertEqual((dock.report, dock.job, verdict()), (None, None, "DRC — · LVS —"))
        self.assertTrue(dock.buttons["DRC"].enabled and not dock.buttons["DRC"].checked)
        self.assertEqual(job.process.wait(timeout=60), 0)
        tick()
        self.assertIsNone(dock.report)
        win.current_view_index = tab
        tick()
        finish()
        self.assertTrue(dock.owner is first and dock.report is job.result)
        self.assertEqual(verdict(), "DRC 0 · LVS —")

    def test_submission_check_can_be_opened_again(self):
        """Its first two decks leave the record that Open saved results reads."""
        self.press("Submission check")
        report = finish()
        self.assertIn("submission", report)
        self.assertTrue(re.match(r"(Name \d+ · )?DRC 0 · LVS match · Mask \d+$", verdict()), verdict())
        dock.invalidate_report("again")
        dock.restore.start(Path(report["directory"]) / "result.json")
        self.assertRegex(verdict(), r"^Checking \d+:\d\d$")
        self.assertFalse(dock.buttons["DRC"].enabled or dock.buttons["LVS"].enabled)
        self.assertTrue(dock.buttons["Open saved results"].checked)
        self.assertEqual(dock.restore.worker.process.wait(timeout=300), 0)
        dock.call(dock.restore.poll)
        self.assertTrue(dock.report and dock.results.text.startswith("Restored"), dock.status.text)
        self.assertEqual(verdict(), "DRC 0 · LVS match")
        # A new run stands alone. With the restored LVS it would look like two decks that ran just now.
        self.press("DRC")
        finish()
        self.assertEqual(verdict(), "DRC 0 · LVS —")
        self.press("LVS")
        finish()
        self.assertEqual(verdict(), "DRC 0 · LVS match")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(OneCheck)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Single checks failed")
