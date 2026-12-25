# SPDX-License-Identifier: GPL-3.0-or-later
"""The submission check of a chip in an official frame, for the suites on its LVS."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import tempfile

from penguin import ui, verify, wording

import chip_fixture as chip
from submission_fixture import wait

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="chip-lvs-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
MATCH, MISMATCH = "INFO : Congratulations! Netlists match.", "ERROR : Netlists don't match"


def by_hand(folder, sheet):
    """Xschem's own netlist and the deck, as in the shuttle's flow. No Penguin code."""
    out = folder / "hand"
    out.mkdir()
    subprocess.run(["xschem", "-x", "-q", "-n", "-s", "-o", out, "--tcl", "set lvs_netlist 1", sheet],
                   check=True, cwd=folder, capture_output=True)
    text = subprocess.run(
        ["klayout", "-b", "-r", chip.PDK / "klayout/tech/lvs/run.lvs", "-rd", f"input={folder / (chip.NAME + '.gds')}",
         "-rd", f"top_cell={chip.NAME}", "-rd", f"circuit={out / (chip.NAME + '.spice')}",
         "-rd", f"extracted={out / 'extracted'}", "-rd", f"report={out / 'lvs.lvsdb'}", "-rd", "spice_format=lvs"],
        check=True, cwd=out, env=verify.verifier_env(), capture_output=True, text=True).stdout.splitlines()
    assert (MATCH in text) != (MISMATCH in text)
    return MATCH in text


def check(name, layout, sheet=None, hand=True):
    folder = root / name
    folder.mkdir()
    layout[0].write(str(folder / (chip.NAME + ".gds")))
    path = folder / (chip.NAME + ".sch")
    if sheet is not None:
        chip.schematic(path, **sheet)
    win.load_layout(str(folder / (chip.NAME + ".gds")), 1)
    dock.attach()
    ed = dock.require()
    dock.verify_folders[ed] = folder / "runs"
    dock.buttons["Submission check"].click()
    assert dock.job, dock.status.text
    job = dock.job
    with ThreadPoolExecutor(1) as pool:  # Both only read the saved layout and sheet.
        verdict = pool.submit(by_hand, folder, path) if hand else None
        wait(lambda: not dock.job)
        assert dock.report, dock.status.text
        if hand:
            assert dock.report["lvs_match"] is verdict.result(), name
    return ed, dock.report, job, path
