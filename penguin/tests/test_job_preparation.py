# SPDX-License-Identifier: GPL-3.0-or-later
"""Verification may yield to Qt during export, but LVS needs that export and every input unchanged."""
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import programs, schematic, strict_audit, ui, verify

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import channels
import examples
from verification_steps import launched

dock = ui.panel
dock.timer.stop()
dock.on_save.box.checked = False
root = Path(tempfile.mkdtemp(prefix="preparation-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
files = examples.make(root / "sheets")
source = Path(files["hierarchy"])
child = source.with_name("Shared.sch")
child.write_bytes(Path(files["inv"]).read_bytes())
library = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
child.with_suffix(".sym").write_bytes((library / "INV_X1.sym").read_bytes())
source.write_text(source.read_text().replace("{INV_X1.sym}", "{./Shared.sym}"))
ed = dock.generate(source)
channels.place_and_route(dock)
revision = verify.revision(ed.top)


def start(kind=verify.Job):
    dock.run_verify(root, kind)
    job = dock.job
    assert job.waiting and job.incomplete.exists() and job.layout_hash == revision
    assert not job.result and not dock.report
    return job


def stopped(job):
    assert job.cancelled and job.incomplete.exists() and not job.result
    assert not (job.directory / job.record).exists() and not dock.report and not dock.job
    assert all(p.returncode is not None for p in [job.waiting, *job.processes])
    assert job.poll() is None


def rejected(job):
    while dock.job:
        assert job.waiting  # No deck consuming the unconfirmed reference.
        job.waiting.wait(timeout=60)
        dock.call(dock.check_job)
    stopped(job)
    assert len(job.processes) <= 1 and not job.lvs.exists() and not (job.directory / "lvs.log").exists()


def during_export():
    # The editor can still run a Qt callback, stop this run or time it out,
    # even while Xschem itself makes no progress.
    with patch.object(programs, "xschem", return_value=["/bin/sleep", "90"]):
        for timeout in (False, True):
            job = start()
            assert len(job.processes) == 1 and job.commands[0][3] == str(job.decks[0])
            waiting = job.waiting
            timer, events = pya.QTimer(), []
            timer.timeout += lambda: events.append(True)
            timer.start(1)
            end = time.monotonic() + 5
            while not events and time.monotonic() < end:
                pya.QApplication.processEvents()
                time.sleep(.001)
            timer.stop()
            dock.check_job()
            assert events and dock.job is job and waiting.poll() is None and not job.lvs.exists()
            if timeout:
                job.until = time.monotonic() - 1
                dock.call(dock.tick)
                assert "timed out" in dock.status.text, dock.status.text
            else:
                dock.buttons["LVS"].click()
            stopped(job)
            assert waiting.returncode == -signal.SIGKILL

        job = start()
        programs.stop_child(job.process)
        assert job.process.wait(timeout=60) != 0 and job.ready()
        dock.call(dock.check_job)
        stopped(job)
        assert job.waiting.returncode == -signal.SIGKILL and "Deck failed" in dock.status.text


def early_report():
    job = start()
    assert job.process.wait(timeout=60) == job.waiting.wait(timeout=60) == 0
    dock.check_job()
    assert job.drc_hash == verify.digest(job.drc) and job.waiting and len(job.processes) == 1
    job.drc.write_bytes(job.drc.read_bytes() + b"\n")
    rejected(job)
    assert "DRC report changed" in dock.status.text, dock.status.text


def redirected_include():
    """Even a byte-identical replacement is a different dependency for the audit."""
    copy = root / "pdk"
    deck = Path(verify.current().name) / verify.current().drc_deck
    original = Path(os.environ["PDK_ROOT"]) / deck
    for path in verify.deck_sources([original]):
        target = copy / deck.parent / path.relative_to(original.parent.resolve())
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    dep = next(f for f in verify.deck_sources([copy / deck]) if f != (copy / deck).resolve())
    assert copy in dep.parents
    first, second = dep.with_suffix(".first"), dep.with_suffix(".second")
    dep.rename(first)
    second.write_bytes(first.read_bytes())
    dep.symlink_to(first)
    # Never execute even a copy. After signing, only the version probe is allowed.
    with patch.dict(os.environ, PDK_ROOT=str(copy)), patch.object(verify, "_version", None), \
            patch.object(verify.DrcJob, "_start", side_effect=AssertionError("Deck started")) as launch:
        job = start(verify.DrcJob)
        assert job.waiting.wait(timeout=60) == 0 and str(first) in job.inputs
        dep.unlink()
        dep.symlink_to(second)
        dock.call(dock.check_job)
        stopped(job)
        assert not launch.called and "inputs changed" in dock.status.text, dock.status.text


def changed_input():
    for field in ("spice", "manifest", "gds"):
        job = start()
        path = getattr(job, field)
        path.write_bytes(path.read_bytes() + b"\n")
        rejected(job)
        assert "inputs changed" in dock.status.text, dock.status.text
    assert Path(schematic.children(ed.project)[0]["source"]).resolve() == child
    for path in (child, child.with_suffix(".sym")):
        before = path.read_bytes()
        try:
            job = start()
            job.waiting.wait(timeout=60)
            path.write_bytes(before + b"\n")
            rejected(job)
        finally:
            path.write_bytes(before)


def success(parallel):
    with patch.object(verify, "side_by_side", return_value=parallel):
        job = start()
        assert len(job.processes) == int(parallel)
        # The root sheet must finish before the export of its child can start.
        first = job.waiting
        assert first.wait(timeout=60) == 0
        dock.check_job()
        assert job.waiting and job.waiting is not first and len(job.processes) == int(parallel)
        assert launched(dock) is job and len(job.processes) == 1 + parallel
        for stage in (0, 1):
            assert job.stage == stage and job.process.wait(timeout=90) == 0
            dock.check_job()
        assert job.result and job.result["drc_count"] == 0 and job.result["lvs_match"]
        assert dock.report is job.result and len(job.processes) == len(job.commands) == 2
        assert job.spice.read_text() == ed.project["spice"]
        strict_audit.inspect(job.directory, revision, attached=ed.project)
        return job


try:
    with patch.object(verify, "_version", None):
        cold = start(verify.DrcJob)
        assert cold.waiting.args[-1] == "-v" and not cold.processes
        dock.stop_verify()
        stopped(cold)
    verify.verifier_identity()
    redirected_include()
    with patch.object(verify, "side_by_side", return_value=True):
        during_export()
        early_report()
        changed_input()
        with patch.object(programs, "xschem", return_value=["/bin/sh", "-c", "exit 1"]):
            rejected(start(verify.LvsJob))
            assert "Xschem failed" in dock.status.text, dock.status.text
    runs = [success(parallel) for parallel in (False, True)]
    assert runs[0].directory != runs[1].directory
    print("Fresh hierarchy, both launch orders, changed inputs, failed/cancelled/timed-out preparation PASS")
finally:
    dock.shutdown_verification()
