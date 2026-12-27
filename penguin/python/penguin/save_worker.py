# SPDX-License-Identifier: GPL-3.0-or-later
"""Batch KLayout entry point: run the official decks on one saved snapshot.

Only the editor supplies the request. The same decks as DRC and LVS run
here, so that reading the schematic never makes the editor wait.
"""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from penguin import system, verify
from penguin.tech import pya


def run(request):
    layout = pya.Layout()
    layout.read(request["layout"])
    job = verify.Job(layout.cell(request["project"]["cell"]), request["project"], request["folder"], defer=True)
    try:
        if job.layout_hash != request["revision"]:
            raise ValueError("Snapshot changed when it was read back")
        while (report := job.poll()) is None:
            # The decks have process groups of their own. Never leave them behind.
            if Path("stop").exists() or system.orphaned(request["editor"]):
                raise ValueError("Stopped")
            if not job.ready():
                time.sleep(.01)
        return dict(report=report)
    finally:
        job.cancel()


try:
    output = run(json.loads(Path("request.json").read_text(encoding="utf-8")))
except Exception as exc:
    output = dict(error=str(exc) or type(exc).__name__)
Path("response.tmp").write_text(json.dumps(output, allow_nan=False), encoding="utf-8")
system.replace(Path("response.tmp"), "response.json")
