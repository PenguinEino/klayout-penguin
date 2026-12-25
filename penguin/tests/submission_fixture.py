# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the PDK decks directly, without any Penguin code, and compare what they mark."""
from collections import Counter
import os
from pathlib import Path
import subprocess
import time

import pya
from penguin import ui, verify

DECKS = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/klayout/tech/drc"


def marks(path):
    db = pya.ReportDatabase("")
    db.load(str(path))
    return Counter((db.category_by_id(i.category_id()).name(), *(str(v) for v in i.each_value())) for i in db.each_item())


def direct(gds, cell, folder):
    """The three commands of the shuttle's flow on a saved GDS file."""
    folder.mkdir()
    def deck(name, **params):
        args = [a for k, v in params.items() for a in ("-rd", f"{k}={v}")]
        subprocess.run(["klayout", "-b", *args, "-r", str(DECKS / name)], env=verify.verifier_env(), check=True,
                       cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    deck("run.drc", input=gds, top_cell=cell, report=folder / "drc.lyrdb")
    deck("run_mdp.drc", input=gds, cellname=cell, output=folder / "mask.gds")
    deck("run_IP62.drc", input=folder / "mask.gds", top_cell=cell, report=folder / "mask.lyrdb")
    return marks(folder / "drc.lyrdb"), marks(folder / "mask.lyrdb")


def same_as_direct(ed, report, folder):
    gds = folder.with_suffix(".gds")
    ed.top.write(str(gds))
    drawn, masks = direct(gds, ed.top.name, folder)
    assert marks(report["drc_report"]) == drawn and sum(drawn.values()) == report["drc_count"]
    found = marks(report["submission"]["mask_report"])
    assert found == masks, (found - masks, masks - found)
    assert sum(masks.values()) == report["submission"]["mask_count"]
    return masks


def wait(until, limit=120):
    end = time.monotonic() + limit
    while not until():
        assert time.monotonic() < end, ui.panel.progress.text
        ui.panel.call(ui.panel.check_job)
        time.sleep(.02)
