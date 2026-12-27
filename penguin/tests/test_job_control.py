# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen dock control. Only stop subprocesses owned by this test."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from penguin import saved_results, strict_audit, ui, unconnected, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
from verification_steps import launched

dock = ui.panel
win = dock.window


def stoppable():
    """Both buttons of a run of both decks are held down, or none."""
    drc, lvs = (dock.buttons[name] for name in ("DRC", "LVS"))
    assert drc.checked == lvs.checked and (drc.enabled and lvs.enabled or not drc.checked)
    return drc.checked


def pending(job):
    assert job.cancelled and job.result is None and all(p.returncode is not None for p in job.processes)
    assert job.incomplete.is_file() and not (job.directory / "result.json").exists()
    assert job.poll() is None


def advance(job):
    assert job.process.wait(timeout=90) == 0
    dock.check_job()


def open_result(job):
    with patch.object(saved_results, "pya") as api:
        api.FileDialog.get_open_file_name.return_value = str(job.directory / "result.json")
        dock.buttons["Open saved results"].click()
    # The dock timer is stopped for deterministic stage transitions.
    if dock.restore.worker:
        dock.restore.worker.process.wait(timeout=300)
        dock.call(dock.restore.poll)


def controlled(job, stage):
    # Long-lived peer independent of deck speed. It must survive other jobs.
    job.processes.append(subprocess.Popen(["/bin/sleep", "300"], start_new_session=True))


def exercise(root, unrelated):
    paths = examples.make(root)
    dock.generate(paths["mirror"])
    channels.place_and_route(dock)
    mirror = root / "mirror.gds"
    dock.save(mirror)
    win.load_layout(str(mirror), 1)
    dock.attach()
    peer = dock.require()
    dock.mode.currentText = "Notify"
    dock.protected.checked = False
    other = win.current_view_index
    with patch.object(verify.Job, "_start", controlled):
        dock.run_verify(root / "peer")
        held = launched(dock)
    held.started -= 65
    dock.check_job()
    assert "CurrentMirror · DRC + LVS · 01:" in dock.progress.text, dock.progress.text

    dock.generate(paths["inv"])
    channels.place_and_route(dock)
    path = root / "attached.gds"
    dock.save(str(path))
    win.load_layout(str(path), 1)
    dock.attach()
    ed = dock.require()
    active = win.current_view_index
    assert not dock.job and not stoppable() and not dock.can_restart
    dock.run_verify(root)
    first = launched(dock)
    assert len(first.processes) == 2 and first.process.poll() is None and "INV_X1 · DRC" in dock.progress.text
    dock.buttons["DRC"].click()
    pending(first)
    assert not dock.job and not dock.report and not stoppable() and dock.can_restart
    assert held.process.poll() is None and unrelated.poll() is None
    print("DRC stopped, peer and unrelated process alive PASS", flush=True)

    dock.call(dock.restart_verify)
    second = launched(dock)
    os.killpg(second.processes[1].pid, signal.SIGSTOP)  # LVS outlives DRC.
    advance(second)
    assert "INV_X1 · LVS" in dock.progress.text and second.process.poll() is None
    dock.call(dock.restart_verify)
    pending(second)
    late = launched(dock)
    assert late.directory != second.directory and late.directory.parent == root
    advance(late)
    assert late.process.wait(timeout=90) == 0
    # All deck outputs exist, but the owner cancelled before consumption.
    dock.buttons["LVS"].click()
    pending(late)
    assert late.lvs.is_file()
    print("LVS restart and late successful exit suppressed PASS", flush=True)

    dock.call(dock.restart_verify)
    stale = launched(dock)
    dock.poll_verification(ed, late)
    assert dock.job is stale and not dock.report
    advance(stale)
    assert stale.process.wait(timeout=90) == 0
    # Change the submitted geometry after LVS exits, before publication.
    layer = ed.top.layout().layer(999, 0)
    shape = ed.top.shapes(layer).insert(ui.pya.Box(0, 0, 10, 10))
    try:
        dock.call(dock.check_job)
        pending(stale)
        assert "changed during verification" in dock.status.text and not dock.report, dock.status.text
    finally:
        shape.delete()
        dock.tick()
    print("Changed layout cannot publish PASS", flush=True)

    # A non-electrical property is still part of the submitted layout.
    metal = ed.top.layout().find_layer(*ui.editor.LAYERS["M1"])
    next(iter(ed.top.shapes(metal).each())).set_property(81, "retry")
    dock.tick()
    dock.call(dock.restart_verify)
    good = launched(dock)
    assert good.layout_hash == verify.revision(ed.top) != stale.layout_hash
    advance(good)
    advance(good)
    assert dock.report is good.result and dock.owner is ed and not good.incomplete.exists()
    assert not dock.job and not stoppable() and not dock.progress.text
    strict_audit.inspect(good.directory, verify.revision(ed.top), attached=ed.project)
    # Simulate a result copied in after cancellation with matching paths.
    path = late.directory / "result.json"
    path.write_text((good.directory / "result.json").read_text().replace(str(good.directory), str(late.directory)))
    open_result(late)
    assert "incomplete or cancelled" in dock.status.text and not dock.report, dock.status.text
    # The restored headline also names the metal that LVS did not compare.
    with patch.object(unconnected, "summary", return_value=" · 1 unconnected") as note:
        open_result(good)
    note.assert_called_once_with(ed, dock.report)
    assert dock.results.text.startswith("Restored · DRC 0 · LVS match"), dock.status.text
    assert dock.results.text.endswith(" · 1 unconnected"), dock.results.text
    assert held.process.poll() is None and unrelated.poll() is None
    print("Strict retry and saved-result exclusion PASS", good.directory.name, flush=True)

    win.current_view_index = other
    assert dock.job is held and dock.ed is peer and not dock.report
    assert not dock.protected.checked and dock.mode.currentText == "Notify"
    assert "Restored" not in dock.status.text and "match" not in dock.results.text
    held.deadline = time.monotonic() - 1
    peer.view.transaction("uncommitted control")
    try:
        dock.call(dock.tick)
        assert peer.view.is_transacting()
    finally:
        peer.view.commit()
    pending(held)
    assert "timed out" in dock.status.text and unrelated.poll() is None
    dock.call(dock.restart_verify)
    background = launched(dock)
    win.current_view_index = active
    dock.tick()
    assert dock.ed is ed and not dock.job and not stoppable()
    advance(background)
    advance(background)
    assert not dock.report and not dock.jobs and unrelated.poll() is None
    strict_audit.inspect(background.directory, verify.revision(peer.top), attached=peer.project)
    win.current_view_index = other
    assert "Finished in background" in dock.progress.text and not dock.report
    open_result(background)
    assert dock.report and dock.owner is peer and dock.report["cell"] == peer.top.name
    assert not dock.protected.checked and dock.mode.currentText == "Notify"
    dock.call(setattr, win, "current_view_index", active)
    assert dock.require() is ed and not dock.report and not dock.owner
    assert dock.protected.checked and dock.mode.currentText == "Enforce"
    assert "Restored" not in dock.status.text and "match" not in dock.results.text
    win.current_view_index = other
    assert dock.require() is peer and not dock.report and not dock.protected.checked
    print("INV_X1 and CurrentMirror reports retired on immediate switches, settings isolated PASS", flush=True)
    print("Timeout, peer restart, background isolation PASS", flush=True)

    with patch.object(verify.Job, "_start", controlled):
        dock.run_verify(root / "peer")
        held = launched(dock)
    win.current_view_index = active
    dock.tick()
    dock.restore.start(good.directory / "result.json")
    worker = dock.restore.worker
    assert not stoppable() and not dock.can_restart and dock.buttons["Open saved results"].checked
    dock.buttons["Open saved results"].click()
    assert worker.process.returncode is not None and not dock.report
    assert held.process.poll() is None and dock.can_restart
    dock.restore.start(good.directory / "result.json")
    worker = dock.restore.worker
    dock.forget_verification(peer)
    pending(held)
    assert worker.process.poll() is None and dock.restore.worker is worker
    worker.process.wait(timeout=300)
    dock.restore.poll()
    assert dock.report and dock.owner is ed and not dock.jobs and unrelated.poll() is None
    print("Stop restore leaves peer running, retiring peer leaves restore valid PASS", flush=True)


if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
    raise RuntimeError("Offscreen test only")
dock.timer.stop()
sibling = subprocess.Popen(["/bin/sleep", "300"])
verify.side_by_side = lambda: True  # Also on a machine with few cores.
try:
    exercise(Path(tempfile.mkdtemp(prefix="control-", dir=os.environ["PENGUIN_RESULTS"])).resolve(), sibling)
finally:
    for job in list(dock.jobs.values()):
        job.cancel()
    sibling.terminate()
    sibling.wait()
