# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep Findings open while rerunning the real TR-1um decks. Use an isolated Qt session."""
import json
import os
import signal
from pathlib import Path
import sys
import tempfile
import time

import pya
from penguin import ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
from verification_steps import launched

dock = ui.panel
passed = "DRC 0 · LVS match"


def log(event, **details):
    print(json.dumps({"event": event, **details}, ensure_ascii=False), flush=True)


def wait_until(done):
    end = time.monotonic() + 90
    while not done():
        if time.monotonic() >= end:
            raise AssertionError(f"Qt job did not progress: {dock.status.text}")
        pya.QApplication.processEvents()
        time.sleep(.01)


def check(root):
    source = Path(examples.make(root)["inv"])
    ed = dock.generate(source)
    dock.call(channels.place_and_route, dock)
    dock.tick()
    assert not ed.issues, dock.status.text
    revision = verify.revision(ed.top)
    stale = []

    pending = wording.pick("公式の DRC と LVS はまだです", "before the official DRC and LVS")

    def invalid(event, running=False):
        """While a check runs, the open list stays (#536), with what the editor knows by itself."""
        dialog = dock.findings
        visible = dialog.dialog.isVisible()
        cached = bool(dialog.report or dialog.rows or dialog.results or dialog.entries or dialog.summary.text)
        if running:
            assert visible and pending in dialog.summary.text, (event, dialog.summary.text)
            assert not (dialog.lvs.panel.isVisible() or dialog.drc.panel.isVisible() or passed in dialog.summary.text)
            visible, cached = False, bool(dialog.report or dialog.rows or dialog.results or dialog.entries)
        log(event, dock=dock.results.text, visible=visible, summary=dialog.summary.text, cached=cached)
        if visible or cached or dock.report is not None or passed in dock.results.text:
            stale.append(event)

    def success():
        dock.run_verify(root)
        wait_until(lambda: dock.job is None)
        report = dock.report
        assert report and report["lvs_match"] and report["drc_count"] == 0, dock.status.text
        assert dock.results.text == passed and dock.owner is ed
        assert report["layout_sha256"] == revision == verify.revision(ed.top)
        assert report["source_sha256"] == ed.project["revision"]
        assert "strict_stdcel_pins=true" in report["commands"][1]
        assert json.loads((Path(report["directory"]) / "result.json").read_text()) == report
        dock.buttons["Findings"].click()
        assert dock.findings.dialog.isVisible() and passed in dock.findings.summary.text, dock.status.text
        log("pass", cell=ed.top.name, layout=revision, folder=Path(report["directory"]).name)

    def failed(stage, missing=False):
        name = "missing DRC report" if missing else ("DRC timeout", "LVS timeout")[stage]
        dock.run_verify(root)
        job = launched(dock)
        invalid(name + " started", running=True)
        if stage:
            os.killpg(job.processes[1].pid, signal.SIGSTOP)  # LVS outlives DRC.
            wait_until(lambda: dock.job is None or job.stage == stage)
        assert dock.job is job and job.stage == stage and job.process.poll() is None
        if missing:
            # Simulate loss of a finished report before the dock consumes
            # it. Retain the unchanged output in the disposable directory.
            assert job.process.wait(timeout=90) == 0
            job.drc.rename(job.directory / "held.lyrdb")
            message = "Deck failed"
        else:
            # Expire only this running job. Job.poll cancels its own child.
            job.deadline = time.monotonic() - 1
            message = "Deck timed out"
        dock.call(dock.tick)
        assert dock.job is None and job.result is None and all(p.returncode is not None for p in job.processes)
        assert not (job.directory / "result.json").exists()
        assert message in dock.status.text and job.log.name in dock.status.text, dock.status.text
        assert "Outdated or failed" in dock.results.text
        assert not ed.view.is_transacting() and verify.revision(ed.top) == revision
        log("process finished", message=message, stage=job.log.name, returncode=job.process.returncode)
        invalid(name, running=True)
        dock.call(dock.show_findings)
        # Without a result Findings lists what the editor knows, and nothing looks verified.
        found = dock.findings
        assert found.dialog.isVisible() and not found.report and not found.entries
        assert pending in found.summary.text, found.summary.text
        assert dock.bottom.verdict.text == "DRC — · LVS —", dock.bottom.verdict.text
        success()

    success()
    failed(0)
    failed(1)
    failed(0, missing=True)

    report = Path(dock.report["drc_report"])
    held = report.with_suffix(".held")
    report.rename(held)
    try:
        dock.tick()
        invalid("report disappeared")
    finally:
        held.rename(report)
    success()

    data = source.read_bytes()
    source.write_bytes(data + b"\n")
    try:
        dock.tick()
        invalid("schematic changed")
    finally:
        source.write_bytes(data)
    success()

    dock.window.cm_undo()
    dock.tick()
    assert verify.revision(ed.top) != revision
    invalid("undo")
    dock.window.cm_redo()
    dock.tick()
    assert verify.revision(ed.top) == revision
    invalid("redo")
    success()

    dock.window.create_layout("TR-1um", 1)
    dock.tick()
    invalid("tab switch")
    dock.window.close_current_view()
    dock.tick()
    assert dock.require() is ed and verify.revision(ed.top) == revision
    success()
    if stale:
        raise AssertionError(f"Stale verification display/cache: {stale}")
    print("Official job timeout, failure, stale Findings and strict retry PASS", flush=True)


if __name__ == "__main__":
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        raise RuntimeError("Use QT_QPA_PLATFORM=offscreen")
    dock.window.show()
    verify.side_by_side = lambda: True  # Also on a machine with few cores.
    try:
        directory = Path(tempfile.mkdtemp(prefix="job-timeout-", dir=os.environ.get("PENGUIN_RESULTS")))
        check(directory)
    finally:
        if dock.job is not None:
            dock.job.cancel()
