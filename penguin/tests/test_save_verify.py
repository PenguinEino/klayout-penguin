# SPDX-License-Identifier: GPL-3.0-or-later
"""Saving starts the official decks in the background and changes only the headline."""
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import pya
from penguin import save_verify, schematic, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="on-save-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
dock.generate(examples.make(root)["inv"])
channels.place_and_route(dock)
ed = dock.require()
auto = dock.on_save
assert auto.enabled
longest = 0


def tick():
    global longest
    start = time.perf_counter()
    dock.call(dock.tick)
    longest = max(longest, time.perf_counter() - start)


def save(path=root / "design.gds"):
    """What File > Save does. Penguin gets no call for it."""
    ed.view.save_as(ed.view.active_cellview().index(), str(path), pya.SaveLayoutOptions())


def finish(limit=90):
    end = time.monotonic() + limit
    while auto.runs or auto.waiting:
        assert time.monotonic() < end, dock.results.text
        tick()
        time.sleep(.02)


def quiet():
    return not (hasattr(dock, "findings") and dock.findings.dialog.isVisible())


def wire():
    return ed.top.shapes(ed.top.layout().layer(*ui.editor.LAYERS["M1"]))


def edit(change):
    protect, ed.protect = ed.protect, False
    ed.view.transaction("edit")
    change()
    ed.view.commit()
    ed.protect = protect
    tick()


tick()
assert not auto.runs and not dock.report  # Opening a design is not a save.
status = dock.status.text

# Reading the schematic starts Xschem. That must not happen in the editor.
with patch.object(schematic, "read", side_effect=AssertionError("blocks the editor")):
    save()
    tick()
    run = auto.runs[ed]
    dock.update_progress()
    assert "Verifying" in dock.progress.text and "match" not in dock.results.text, dock.results.text
    assert not dock.job and dock.buttons["DRC"].enabled and dock.buttons["LVS"].enabled
    finish()
assert "Verified after saving · DRC 0 · LVS match" in dock.results.text, dock.results.text
assert dock.report is run.report and dock.owner is ed and quiet() and dock.status.text == status
print(f"Clean save PASS, longest tick {longest * 1000:.0f} ms", flush=True)

# The same decks, options and comparison as a run that the user starts.
dock.run_verify(root / "manual")
job = dock.job
while dock.job:
    dock.check_job()
    time.sleep(.05)


def options(report):
    return [[a.replace(report["directory"], "") for a in cmd] for cmd in report["commands"]]


assert options(job.result) == options(run.report)
for key in ("tool", "cell", "drc_count", "deck_lvs_match", "lvs_match", "omitted_ports", "layout_sha256", "source_sha256"):
    assert job.result[key] == run.report[key], key
save()
tick()
assert not auto.runs and dock.report is job.result  # This layout has a result already.
print("Same verification as the button PASS", flush=True)

# An edit withdraws the run, and nothing keeps running.
edit(lambda: wire().insert(pya.Box(-90000, -90000, -80000, -80000)))
save()
tick()
run = auto.runs[ed]
edit(lambda: wire().insert(pya.Box(-70000, -90000, -60000, -80000)))
tick()
assert not auto.runs and not dock.report and "match" not in dock.results.text, dock.results.text
assert "Save again" in dock.progress.text, dock.progress.text
assert run.process.wait(timeout=60) == 0 and "Stopped" in (run.folder / "response.json").read_text()
tick()
assert not run.folder.exists()
print("Edit during the run PASS", flush=True)

# A mistake changes the headline only. The explanation waits for the user.
edit(lambda: next(i for i in ed.top.each_inst() if schematic.instance_name(i) == "M7").delete())
save()
tick()
assert auto.runs
tick()
assert "Verifying the saved layout" in dock.progress.text, dock.progress.text
finish()
tick()
assert not dock.progress.text
assert "LVS mismatch" in dock.results.text and "Findings" in dock.results.text and quiet(), dock.results.text
# LVS does not compare the boxes drawn above, so the headline names them.
assert "2 unconnected metal shapes" in dock.results.text, dock.results.text
dock.buttons["Findings"].click()
assert dock.findings.dialog.isVisible() and "M7" in dock.findings.entries[0].title, dock.status.text
edit(lambda: wire().insert(pya.Box(-50000, -90000, -40000, -80000)))
assert not dock.report and "Verified" not in dock.results.text and quiet(), dock.results.text
print("Mismatch PASS", flush=True)

# A requested run replaces a background run.
save()
tick()
run = auto.runs[ed]
dock.run_verify(root / "manual")
tick()
assert not auto.runs and dock.job, dock.results.text
dock.stop_verify()
assert run.process.wait(timeout=60) == 0

# A slow design is left alone, and the dock says so.
edit(lambda: wire().insert(pya.Box(-30000, -90000, -20000, -80000)))
with patch.object(save_verify, "LIMIT", 0):
    save()
    for _ in range(3):
        tick()
assert not auto.runs and "Press DRC and LVS" in dock.progress.text, dock.progress.text
edit(lambda: wire().insert(pya.Box(-10000, -90000, 0, -80000)))
save()
tick()
tick()
assert not auto.runs and "Press DRC and LVS" in dock.progress.text and not dock.report
# One check alone tells nothing about both. Pressed one after the other they count together.
for kind, left in ((verify.DrcJob, True), (verify.LvsJob, False)):
    dock.run_verify(root / "manual", kind)
    while dock.job:
        dock.check_job()
        time.sleep(.05)
    assert dock.report and (ed in auto.slow) == left, (kind, auto.slow, dock.status.text)
print("Slow design PASS", flush=True)

ed.protect = False
for _ in range(20):
    if any(schematic.instance_name(i) == "M7" for i in ed.top.each_inst()):
        break
    win.cm_undo()
    tick()
ed.protect = True

# Off means off, also for Export, and the choice is kept.
auto.box.checked = False
assert pya.Application.instance().get_config(save_verify.CONFIG) == "false"
save(root / "other.gds")
tick()
dock.save(root / "export.gds")
tick()
assert not auto.runs and not auto.waiting
auto.box.checked = True
dock.save(root / "export.gds")
tick()
run = auto.runs[ed]
dock.forget_verification(ed)
assert run.process.wait(timeout=60) == 0 and not auto.runs
print("Save verification PASS", flush=True)
