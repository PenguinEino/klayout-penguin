# SPDX-License-Identifier: GPL-3.0-or-later
"""Submission check of one cell: the mask layers are generated and checked with the unmodified decks."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import explain, submission, ui, verify, wording

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import examples
from submission_fixture import DECKS, same_as_direct, wait
import result_rows
import shards

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="submission-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
source = examples.make(root)["inv"]
button = dock.buttons["Submission check"]


def start():
    button.click()
    assert dock.job, dock.status.text
    return dock.job


def finish():
    wait(lambda: not dock.job)
    assert dock.report, dock.status.text
    return dock.report


def edit(change):
    protect, ed.protect = ed.protect, False
    ed.view.transaction("edit")
    change()
    ed.view.commit()
    ed.protect = protect
    dock.call(dock.tick)


def codes():
    return [p.key[1] for p in dock.findings.entries if p]


def refused(job, text):
    """No verdict, no record and no process is left behind."""
    assert not dock.job and not dock.report and text in dock.status.text, dock.status.text
    assert job.incomplete.exists() and not (job.directory / "submission.json").exists()
    assert job.result is None and job.process.poll() is not None
    assert "mask" not in dock.results.text


# Three substrate ties, each far enough from the others for the drawn rules.
# The implants generated around them leave a gap that is too small.
TIES = ((10.5, 19.6), (12.7, 10.15), (19.05, 12.75))


def ties():
    for x, y in TIES:
        for layer, inset in (((3, 1), 0), ((13, 0), 0), ((11, 0), .8)):
            box = pya.DBox(x, y, x + 2.6, y + 2.6).enlarged(-inset, -inset).moved(150, 0)
            ed.top.shapes(ed.top.layout().layer(*layer)).insert(box)


def metal():
    ed.top.shapes(ed.top.layout().layer(13, 0)).insert(pya.Box(-90000, -90000, -80000, -80000))


def masks_and_ties():
    # Drawn shapes are clean, but the masks are not. Warnings keep their official number.
    job = start()
    assert button.action.title == "Stop submission check"  # Pressed again it stops.
    assert not dock.buttons["DRC"].enabled and not dock.buttons["LVS"].enabled
    report = finish()
    assert report["drc_count"] == 0 and report["lvs_match"] is True
    masks = same_as_direct(ed, report, root / "direct")
    assert sum(masks.values()) == 8 and {m[0] for m in masks} == {"WAR06: Floating SG Detected"}
    assert dock.results.text == "Cell check · DRC 0 · LVS match · mask layers 8", dock.results.text
    found = dock.findings
    assert found.dialog.isVisible() and codes() == ["WAR06"] * 8
    assert "Cell check" in found.summary.text and "8 warnings" in found.summary.text and "✕" in result_rows.verdict(found)
    assert found.drc.tree.topLevelItem(0).text(0) == "floating gate 8", found.drc.tree.topLevelItem(0).text(0)
    result_rows.select(found, 0)
    cells = result_rows.cells(found.nodes[0])
    assert cells[1:3] == ["WAR06", "Floating SG Detected"] and cells[3].startswith("(SG - ( SG_MP + SG_MN"), cells
    assert "input pin" in found.about.toPlainText()
    assert [r.code for r in found.results] == ["WAR06"] * 8 and all("mask layers" in r.where for r in found.results)
    dock.call(found.show)
    assert dock.focus and dock.report is report, dock.status.text
    with patch.object(explain, "rules", side_effect=RuntimeError("no words")):
        found.open()
    assert found.dialog.isVisible() and "8 warnings" in found.summary.text and len(found.results) == 8
    found.open()
    assert not submission.passed(report)
    record = json.loads((Path(report["directory"]) / "submission.json").read_text())
    assert record == report
    for name in ("run.drc", "run_mdp.drc", "run_IP62.drc", "IP62/06_Check.drc"):
        path = (DECKS / name).resolve()
        assert record["input_sha256"][str(path)] == verify.digest(path), name
    assert [c[3].rpartition("/")[2] for c in record["commands"]] == ["run.drc", "run.lvs", "run_mdp.drc", "run_IP62.drc"]
    print("Floating gates PASS", flush=True)

    edit(ties)
    assert not dock.report and "mask" not in dock.results.text and not found.dialog.isVisible()  # The old result is gone.
    start()
    report = finish()
    assert report["drc_count"] == 0 and report["lvs_match"] is True, dock.results.text
    masks = same_as_direct(ed, report, root / "direct-ties")
    errors = {m[0] for m in masks if m[0].startswith("ERR")}
    assert "ERR01: Space for PM   <  2.6" in errors, errors
    assert f"{sum(n for m, n in masks.items() if m[0].startswith('ERR'))} violations in the mask" in found.summary.text
    problem = next(p for p in found.entries if p and "(PM)" in p.title)
    assert "generated from" in problem.body[0] and problem.key[-1] == 2.6
    assert problem.places[0].box.center().x * ed.dbu > 150
    print("Mask layer violation behind a clean drawing PASS", flush=True)

    # A report, a mask or another top cell that changes later withdraws the result.
    other = ed.top.layout().create_cell("LEFTOVER")
    dock.call(dock.tick)
    assert not dock.report and "match" not in dock.results.text, dock.results.text
    other.delete()


# Stop, timeout, edits and damaged files in the later stages.
def stopped():
    job = start()
    wait(lambda: job.stage_name == "MDP")
    assert "MDP" in job.progress()
    button.click()
    refused(job, "Cancelled")
    assert job.poll() is None

    dock.call(dock.restart_verify)
    job = dock.job
    assert isinstance(job, submission.Job)
    wait(lambda: job.stage_name == "MDP")
    job.deadline = time.monotonic() - 1
    dock.call(dock.check_job)
    refused(job, "timed out")


def damaged_mask():
    job = start()
    wait(lambda: job.stage_name == "IP62")
    job.process.wait(timeout=60)
    job.mask.write_bytes(job.mask.read_bytes() + b"\0")
    dock.call(dock.check_job)
    refused(job, "changed")


def missing_input():
    job = start()
    wait(lambda: job.stage_name == "MDP")
    job.steps[1][2]["input"] = root / "missing.gds"
    wait(lambda: not dock.job)
    refused(job, "Deck failed")


def edited():
    job = start()
    wait(lambda: job.stage_name == "IP62")
    edit(metal)
    wait(lambda: not dock.job)
    refused(job, "changed")


def in_the_background():
    # In the background nothing is installed until the design is shown again.
    view = win.current_view_index
    job = start()
    win.create_layout("TR-1um", 1)
    dock.call(dock.tick)
    wait(lambda: job.result)
    dock.call(dock.check_job)
    assert not dock.report and ed in dock.jobs
    win.current_view_index = view
    dock.call(dock.tick)
    assert dock.report is job.result and dock.owner is ed and not dock.jobs, dock.status.text


def usual_verification():
    edit(ties)
    edit(metal)
    # The usual verification is unchanged and never shows a verdict on the masks.
    dock.run_verify(root / "runs")
    finish()
    assert "submission" not in dock.report and dock.results.text == (
        "DRC 0 · LVS match · 1 unconnected metal shape, not part of the comparison"), dock.results.text


for scene in shards.part((masks_and_ties, stopped, damaged_mask, missing_input, edited, in_the_background,
                          usual_verification)):
    dock.generate(source)
    channels.place_and_route(dock)
    ed = dock.require()
    dock.verify_folders[ed] = root / "runs"
    scene()
    print(scene.__name__, "PASS", flush=True)
dock.shutdown_verification()
print("Submission check PASS", flush=True)
