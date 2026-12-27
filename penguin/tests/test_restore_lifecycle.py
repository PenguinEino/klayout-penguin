# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic Qt controls, real KLayout child and process group. Run via penguin/run."""
import os
from pathlib import Path
import select
import signal
import subprocess
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import system, ui, verify
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels

panel = ui.panel
window = panel.window
restore = panel.restore


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pya.QApplication.processEvents()
        time.sleep(.01)


def delayed():
    restore.start(path)
    worker = restore.worker
    os.killpg(worker.process.pid, signal.SIGSTOP)
    assert panel.buttons["Open saved results"].checked and not panel.report
    return worker


def stopped(worker):
    assert not restore.worker and not panel.report and not panel.buttons["Open saved results"].checked
    assert worker.process.returncode is not None and not worker.work.exists()
    # Darwin can briefly report EPERM for a just-reaped group.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.killpg(worker.process.pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        time.sleep(.02)
    raise AssertionError("Saved result process group survived")


with tempfile.TemporaryDirectory(dir=os.environ.get("PENGUIN_RESULTS")) as tmp:
    root = Path(tmp)
    panel.demo()
    channels.place_and_route(panel)
    layout = root / "control.gds"
    panel.save(layout)
    window.load_layout(str(layout), 1)
    panel.buttons["Attach"].click()
    panel.tick()
    ed = panel.require()
    report = verify.run(ed.top, ed.project, root)
    assert report["lvs_match"] and report["drc_count"] == 0
    path = Path(report["directory"]) / "result.json"

    # A crash leaves a running deck in the worker's group. Poll must not
    # release the leader's PID before close can safely stop that group.
    start = system.start

    def crash(command, **options):
        options["stdout"] = subprocess.PIPE
        return start(["/bin/sh", "-c", "sleep 20 & exit 9"], **options)

    with patch.object(system, "start", crash):
        restore.start(path)
    worker = restore.worker
    end = time.monotonic() + 5
    while restore.worker and time.monotonic() < end:
        panel.call(restore.poll)
        time.sleep(.01)
    assert "worker failed (9)" in panel.status.text, panel.status.text
    assert not restore.worker and not panel.report and worker.process.returncode == 9 and not worker.work.exists()
    # The deck inherits stdout. EOF proves it exited even where init has
    # not reaped its zombie yet and killpg(..., 0) still finds the group.
    with worker.process.stdout as pipe:
        assert select.select([pipe], [], [], 2)[0] and pipe.read() == b"", "Orphaned deck"
    print("Failed restore left no deck PASS", flush=True)

    ticks = []
    timer = pya.QTimer(panel.widget)
    timer.timeout += lambda: ticks.append(time.monotonic())
    timer.start(40)
    worker = delayed()
    pump(.65)
    timer.stop()
    assert len(ticks) >= 5 and restore.worker is worker and not panel.report
    print("Slow worker · timer callbacks", len(ticks), panel.results.text, flush=True)
    panel.call(panel.run_verify, root)
    assert not panel.job and restore.worker is worker
    panel.buttons["Open saved results"].click()
    stopped(worker)

    worker = delayed()
    worker.started -= 301
    panel.call(panel.tick)
    stopped(worker)
    assert "timed out" in panel.status.text

    worker = delayed()
    window.load_layout(str(layout), 1)
    pump(.25)
    stopped(worker)
    window.close_current_view()
    panel.tick()
    assert panel.require() is ed

    def edit():
        ed.view.transaction("Edit before publication")
        ed.top.shapes(ed.top.layout().layer(200, 0)).insert(pya.Box(0, 0, 100, 100))
        ed.view.commit()

    worker = delayed()
    edit()
    panel.call(restore.poll)
    stopped(worker)
    window.cm_undo()
    pump(.4)

    # Inject a direct edit after a genuine successful worker has exited,
    # after its first generation check and before the next dock tick.
    restore.start(path)
    worker = restore.worker
    worker.process.wait(timeout=300)
    assert worker.process.returncode == 0 and (worker.work / "response.json").exists()
    assert '"report"' in (worker.work / "response.json").read_text()
    versions = panel.file_versions

    def inject(report):
        stamp = versions(report)
        edit()
        assert verify.revision(ed.top) != report["layout_sha256"]
        return stamp

    panel.file_versions = inject
    try:
        panel.call(restore.poll)
    finally:
        del panel.file_versions
    stopped(worker)
    assert "match" not in panel.results.text and "changed during audit" in panel.status.text, panel.status.text
    print("Before next tick", panel.results.text, panel.status.text, flush=True)
    window.cm_undo()
    pump(.4)
    assert not panel.report

    worker = delayed()
    window.close_current_view()
    pump(.25)
    stopped(worker)
    window.load_layout(str(layout), 1)
    panel.buttons["Attach"].click()
    panel.tick()
    worker = delayed()
    restore.quit()
    assert not restore.worker and worker.process.returncode is not None and not worker.work.exists()
    print("Restore · cancel, timeout, tab, edit before publication, close and shutdown PASS", flush=True)
