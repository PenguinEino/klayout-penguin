# SPDX-License-Identifier: GPL-3.0-or-later
"""Save and verify the whole design while one of its child cells is on display."""
import os
from pathlib import Path
import sys
import tempfile
import time

import pya
from penguin import editor, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="child-verify-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
top = dock.generate(examples.make(root)["hierarchy"])
dock.call(channels.place_and_route, dock)
auto = dock.on_save
saved = root / "design.gds"


def show(cell):
    dock.scope.currentText = cell
    dock.buttons["Edit cell"].click()
    dock.call(dock.tick)
    assert dock.ed.top.name == cell, dock.status.text


def save():
    top.view.save_as(top.view.active_cellview().index(), str(saved), pya.SaveLayoutOptions())


def until(done, limit=90):
    end = time.monotonic() + limit
    while not done():
        assert time.monotonic() < end, (dock.progress.text, dock.status.text)
        dock.call(dock.tick)
        time.sleep(.02)


def edit():
    """Metal far from everything, so that only the revision changes."""
    child = dock.ed
    child.view.transaction("edit")
    child.top.shapes(child.top.layout().layer(*editor.LAYERS["M1"])).insert(pya.Box(0, 90000, 4000, 94000))
    child.view.commit()
    dock.call(dock.tick)


NOTE = f"Return to {top.top.name} with Edit cell to see the result"

# A save from the child starts at once, tells how it goes and shows the result in the parent.
show("INV_X1")
save()
until(lambda: auto.runs)
dock.call(dock.tick)
assert dock.ed.parent is top and "Verifying the saved layout" in dock.progress.text, dock.progress.text
headline = dock.results.text
until(lambda: auto.runs[top].report)
dock.call(dock.tick)
assert NOTE in dock.progress.text and dock.results.text == headline and not dock.report
show(top.top.name)
until(lambda: not auto.runs)
dock.call(dock.tick)
assert dock.owner is top and dock.report["drc_count"] == 0 and dock.report["lvs_match"], dock.results.text
assert dock.results.text.startswith("Verified after saving") and not dock.progress.text
print("Save from a child cell PASS", flush=True)

# An edit in the child withdraws the run of the save.
show("INV_X1")
edit()
save()
until(lambda: auto.runs)
win.cm_undo()
until(lambda: not auto.runs)
dock.call(dock.tick)
assert "Edited after saving" in dock.progress.text, dock.progress.text
show(top.top.name)
assert not dock.report
print("Edit after the save PASS", flush=True)

# A requested run waits for the parent as well.
auto.box.checked = False
for changed in (False, True):
    dock.run_verify(root / "requested")
    show("INV_X1")
    assert "DRC" in dock.progress.text, dock.progress.text
    if changed:
        edit()
        until(lambda: not dock.jobs)
        dock.call(dock.tick)
        assert "changed during verification" in dock.progress.text, dock.progress.text
        show(top.top.name)
        assert not dock.report
    else:
        until(lambda: NOTE in dock.progress.text)
        assert not dock.report and top in dock.jobs
        show(top.top.name)
        until(lambda: not dock.jobs)
        assert dock.owner is top and dock.report["lvs_match"] and not dock.progress.text, dock.progress.text
print("Requested run PASS", flush=True)
