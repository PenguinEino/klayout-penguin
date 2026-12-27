# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the last publication checks without a timer tick hiding stale results."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from penguin import ui, verify
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import shards
from verification_steps import launched
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples


dock = ui.panel
win = dock.window
dock.timer.stop()
root = Path(tempfile.mkdtemp(prefix="publication-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
dock.demo()
channels.place_and_route(dock)
peer = win.current_view_index
layout = root / "control.gds"
dock.save(layout)
win.show()  # The result is docked below the canvas.
win.load_layout(str(layout), 1)
dock.attach()
ed = dock.require()
active = win.current_view_index


def completed_job():
    dock.run_verify(root)
    job = launched(dock)
    assert job.process.wait(timeout=90) == 0
    dock.check_job()
    assert job.stage == 1 and job.process.wait(timeout=90) == 0
    return job


def completed_restore(job):
    dock.restore.start(job.directory / "result.json")
    worker = dock.restore.worker
    assert worker.process.wait(timeout=300) == 0
    return worker


def cleared():
    assert dock.report is None and dock.owner is None and not dock.report_files
    assert "LVS match" not in dock.results.text, dock.results.text
    assert "Restored after strict audit" not in dock.status.text and not dock.report_status
    assert not dock.restore.worker and not dock.buttons["Open saved results"].checked


def switch():
    win.current_view_index = peer
    assert win.current_view_index == peer


def return_to_control():
    win.current_view_index = active
    dock.tick()
    assert dock.require() is ed


def change_gds(job):
    with job.gds.open("ab") as stream:
        stream.write(b"changed")
    assert verify.digest(job.gds) != job.layout_hash


def publication(saved):
    job = completed_job()
    dock.check_job()
    assert dock.report is job.result and dock.report["lvs_match"]
    if saved:
        completed_restore(job)
        dock.restore.poll()
        assert dock.results.text.startswith("Restored")
    assert dock.owner is ed and dock.report["lvs_match"]
    status = dock.status.text
    dock.buttons["Findings"].click()
    assert dock.findings.dialog.isVisible()
    switch()
    cleared()
    assert status not in (dock.status.text, dock.status.toolTip)
    assert not dock.findings.report and not dock.findings.dialog.isVisible()
    return_to_control()

    # Switch from inside file capture, after the original owner check.
    if saved:
        completed_restore(job)
    else:
        job = completed_job()
    versions = dock.file_versions

    def switch_after_stat(report):
        stamp = versions(report)
        switch()
        return stamp

    with patch.object(dock, "file_versions", switch_after_stat):
        dock.call(dock.restore.poll if saved else dock.check_job)
    assert win.current_view_index == peer
    cleared()
    return_to_control()

    if saved:
        worker = completed_restore(job)
        shutdown = dock.restore.shutdown

        def change_after_cleanup():
            shutdown()
            assert not worker.work.exists()
            change_gds(job)

        with patch.object(dock.restore, "shutdown", change_after_cleanup):
            dock.call(dock.restore.poll)
    else:
        job = completed_job()

        def change_after_stat(report):
            stamp = versions(report)
            change_gds(job)
            return stamp

        with patch.object(dock, "file_versions", change_after_stat):
            dock.call(dock.check_job)
    cleared()
    assert "files changed" in dock.status.text, dock.status.text
    print("saved" if saved else "live", "tab switch, switch during publication and changed GDS rejected PASS",
          flush=True)


def restored_status():
    job = completed_job()
    dock.check_job()
    completed_restore(job)
    dock.restore.poll()
    assert dock.results.text.startswith("Restored") and dock.report_status
    change_gds(job)
    dock.tick()
    cleared()
    assert "Files changed" in dock.results.text and not dock.status.toolTip
    print("Restored status and tooltip withdrawn on invalidation PASS", flush=True)


def changed_after_parse():
    # Replace drc.lyrdb immediately after the job parsed it. The count came from
    # verified bytes, so the job must not record or publish the changed report.
    job = completed_job()
    parse = verify.ElementTree.fromstring


    def tamper_after_parse(raw):
        root = parse(raw)
        job.drc.write_bytes(raw + b"<!-- changed after count -->\n")
        return root


    with patch.object(verify.ElementTree, "fromstring", tamper_after_parse):
        dock.call(dock.check_job)
    cleared()
    assert not dock.job and job.result is None
    assert not (job.directory / "result.json").exists() and job.incomplete.exists()
    assert "files changed" in dock.status.text, dock.status.text
    print("live DRC report changed after parse rejected without result.json PASS", flush=True)


def changed_schematic():
    global ed
    control = ed
    # Change the attached .sch while revision() serializes the layout, after the
    # caller's freshness check. Neither live nor restored results may publish.
    # The demo schematic is read-only, so attach a writable copy of INV_X1.
    writable = root / "writable"
    writable.mkdir()
    dock.generate(examples.make(writable)["inv"])
    channels.place_and_route(dock)
    layout = writable / "inv.gds"
    dock.save(layout)
    win.load_layout(str(layout), 1)
    dock.attach()
    ed = dock.require()
    source = Path(ed.project["source"])
    assert source.is_relative_to(writable), source
    original_source = source.read_bytes()
    revision = verify.revision


    def change_schematic_on(call):
        calls = []

        def serialize(top):
            calls.append(top)
            value = revision(top)
            if len(calls) == call:
                source.write_bytes(original_source + b"* edited during serialization\n")
            return value
        return serialize, calls


    job = completed_job()
    dock.check_job()
    assert dock.report is job.result
    for saved in (False, True):
        if saved:
            completed_restore(job)
            # The publication check makes the only revision() call after the worker.
            serialize, calls = change_schematic_on(1)
            poll = dock.restore.poll
        else:
            job = completed_job()
            # The second call is the final validate() before check_publication.
            serialize, calls = change_schematic_on(2)
            poll = dock.check_job
        try:
            with patch.object(verify, "revision", serialize):
                dock.call(poll)
            assert len(calls) == (1 if saved else 2), len(calls)
            cleared()
            assert "Restored" not in dock.results.text and "DRC 0" not in dock.results.text, dock.results.text
            assert "Schematic changed before publication" in dock.status.text, dock.status.text
        finally:
            source.write_bytes(original_source)
        dock.tick()
        print("saved" if saved else "live", "schematic changed during final serialization rejected PASS", flush=True)

    completed_restore(job)
    dock.restore.poll()
    assert dock.results.text.startswith("Restored"), dock.results.text
    print("restored after schematic content was put back PASS", flush=True)
    ed = control
    return_to_control()


def live():
    publication(False)


def saved():
    publication(True)


for scene in shards.part((live, saved, restored_status, changed_after_parse, changed_schematic)):
    scene()
    print(scene.__name__, "PASS", flush=True)
