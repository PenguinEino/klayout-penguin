# SPDX-License-Identifier: GPL-3.0-or-later
"""Submission check of a framed chip, and the conditions on names and sizes."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import explain_submission, submission, ui, wording

sys.path.insert(0, str(Path(__file__).parent))
from submission_fixture import same_as_direct, wait
import result_rows
import shards

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="chip-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
here = Path(__file__).resolve().parents[1]
frames, inverter = pya.Layout(), pya.Layout()
frames.read(str(Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/klayout/libraries/TR-1um_frame_25x25.gds"))
inverter.read(str(here / "tests/inverter.gds"))


kept = []  # A cell does not keep its layout alive.


def chip(name="tr_1um_inverter", frame="OSS_FRAME", shift=0, tied=True):
    layout = pya.Layout()
    kept.append(layout)
    layout.dbu = .001
    top = layout.create_cell(name)
    for source, cell, where in ((frames, frame, pya.Trans(shift, 0)), (inverter, "INV_X1", pya.Trans(-50000, -30000))):
        if cell:
            copy = layout.create_cell(cell)
            copy.copy_tree(source.cell(cell))
            top.insert(pya.CellInstArray(copy.cell_index(), where))
    if tied:  # The input meets the output, so no gate floats.
        top.shapes(layout.layer(13, 0)).insert(pya.Box(0, -900, 6400, 900).moved(-50000, -30000))
    return layout, top


def failing(top, project=None):
    extra = submission.basics(top, project)
    names = [c["name"] for c in extra["checks"] if not c["ok"]]
    for language in ("ja", "en"):  # Each condition has a text that names the found value.
        wording.language = language
        assert len(list(explain_submission.basics(extra))) == len(names)
    return names


def names_and_sizes():
    # Legal: every official frame, and a small cell that is not a chip.
    for frame in ("OSS_FRAME", "OSS_FRAME_GIO", "OSS_FRAME_TEG"):
        layout, top = chip(frame=frame)
        assert not failing(top) and submission.basics(top, None)["chip"], frame
    cell = inverter.top_cell()
    assert not failing(cell) and not submission.basics(cell, None)["chip"]
    assert not failing(cell, dict(cell="INV_X1")) and failing(cell, dict(cell="INV_X2")) == ["cell_name"]

    # Illegal: one condition at a time.
    layout, top = chip()
    layout.create_cell("LEFTOVER")
    assert failing(top) == ["top_cells"]
    assert failing(chip(name="inverter")[1]) == ["cell_name"]
    layout, top = chip()
    layout.dbu = .005
    assert failing(top) == ["dbu", "size"]
    assert failing(chip(shift=50)[1]) == ["size"]
    layout, top = chip(frame=None)
    top.shapes(layout.layer(13, 0)).insert(pya.DBox(-1250, -1250, 1250, 1250))
    assert failing(top) == ["frame"]
    layout, top = chip()
    top.insert(pya.CellInstArray(layout.create_cell("FILL1").cell_index(), pya.Trans()))
    assert failing(top) == ["forbidden"]
    for name, refused in (("tr1um_os_sc_11t__FILL1", True), ("my__FILL1", True), ("FILL10", False), ("my_FILL1", False)):
        layout, top = chip()
        top.insert(pya.CellInstArray(layout.create_cell(name).cell_index(), pya.Trans()))
        assert failing(top) == ["forbidden"] * refused, name
    for name in ("tr_1um_a-b", "tr_1um_チップ", "tr_1um_a b", "tr_1um_a$1"):
        assert failing(chip(name=name)[1]) == ["cell_name"], name
    wording.language = "en"
    print("Names and sizes PASS", flush=True)


def check(name, layout):
    path = root / (name + ".gds")
    layout.write(str(path))
    win.load_layout(str(path), 1)
    dock.attach()
    ed = dock.require()
    dock.verify_folders[ed] = root / name
    dock.buttons["Submission check"].click()
    assert dock.job, dock.status.text
    wait(lambda: not dock.job)
    assert dock.report, dock.status.text
    return ed, dock.report


def clean():
    # A clean chip. Without a schematic it is still not called a pass.
    ed, report = check("clean", chip()[0])
    assert report["drc_count"] == report["submission"]["mask_count"] == 0 and report["lvs_match"] is None
    assert not same_as_direct(ed, report, root / "clean-direct")
    assert dock.results.text == "Submission check · DRC 0 · LVS not run · mask layers 0", dock.results.text
    found = dock.findings
    assert "LVS did not run" in found.summary.text and "△" in result_rows.verdict(found) and "passed" not in found.summary.text
    assert not submission.passed(report) and submission.passed(dict(report, lvs_match=True))
    dock.call(dock.tick)
    dock.call(found._check)
    assert dock.report is report, dock.status.text
    ed.view.transaction("edit")
    ed.top.shapes(ed.top.layout().layer(13, 0)).insert(pya.Box(0, 0, 5000, 5000))
    ed.view.commit()
    dock.call(dock.tick)
    assert not dock.report and "Submission" not in dock.results.text and not found.dialog.isVisible()
    print("Clean chip PASS", flush=True)


def floating():
    # The same chip with a floating input and a wrong name. All three stages report.
    ed, report = check("floating", chip(name="inverter", tied=False)[0])
    masks = same_as_direct(ed, report, root / "floating-direct")
    assert report["drc_count"] and {m[0] for m in masks} == {"WAR06: Floating SG Detected"}
    found = dock.findings
    titles = [p.title for p in found.entries if p]
    assert titles[0] == "The cell has the wrong name" and "A gate is not connected to any device" in titles, titles
    assert "1 names or sizes" in found.summary.text and "✕" in result_rows.verdict(found)


for scene in shards.part((clean, floating, names_and_sizes)):
    wording.language = "en"
    scene()
print("Submission check of a chip PASS", flush=True)
