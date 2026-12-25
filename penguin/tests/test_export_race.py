# SPDX-License-Identifier: GPL-3.0-or-later
"""A schematic saved while Xschem writes its netlist. The result never belongs to another file content."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from penguin import schematic, submission, wording

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import chip_fixture as chip
import examples

wording.language = "en"
root = Path(tempfile.mkdtemp(prefix="race-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
real = subprocess.run


def saving(path, texts):
    """Save the next text just after each export, before Penguin sees the netlist."""
    texts = iter(texts)

    def run(command, *args, **kwargs):
        result = real(command, *args, **kwargs)
        if command[0] == "xschem" and (text := next(texts, None)) is not None:
            path.write_text(text, encoding="utf-8")
        return result
    return patch.object(subprocess, "run", side_effect=run)


def chip_job(name, change=lambda folder: (None, ())):
    folder = root / name
    folder.mkdir()
    sheet = chip.schematic(folder / (chip.NAME + ".sch"), inverter="INV_G")
    path, texts = change(folder)
    with saving(path, texts):
        job = submission.Job(top, None, folder / "runs", sheet)
    job.cancel()
    return job, sheet


layout, top = chip.layout(inverter="INV_G")


def swapped(folder):
    """The user swaps two pads and saves."""
    other = chip.schematic(root / "other.sch", pads=dict(A="P7", Y="P6")).read_text(encoding="utf-8")
    return folder / (chip.NAME + ".sch"), [other]


def wider(folder):
    """The user saves a block of the chip."""
    path = folder / "INV_G.sch"
    text = path.read_text(encoding="utf-8")
    assert "w=10.2u" in text
    return path, [text.replace("w=10.2u", "w=20.4u")]


before = chip_job("still")[0].reference.read_text()
for change in (swapped, wider):
    job, sheet = chip_job(change.__name__, change)
    job._unchanged()  # So the result would be shown as that of the current files.
    used = job.reference.read_text()
    fresh = submission.chip_reference.read(sheet, job.cell, submission.current().submission.models)[0]
    assert used == fresh != before, change.__name__

# A file that changes during every export gives no LVS at all, never a match.
job, _ = chip_job("busy", lambda folder: (folder / "INV_G.sch", (
    (folder / "INV_G.sch").read_text(encoding="utf-8") + "\n" * n for n in range(1, 50))))
assert job.reference is None and "changed during export" in job.lvs_note, job.lvs_note
print("Chip saved during export PASS", flush=True)

# DRC + LVS and Update read the same way: the sheet, a block and a symbol.
for name in ("PAIR.sch", "INV_G.sch", "INV_G.sym"):
    folder = root / name.replace(".", "-")
    folder.mkdir()
    chip.global_inverter(folder)
    sheet = examples._Sheet(dict(VDD="iopin", A="ipin", Y="opin", Z="opin", GND="iopin"))
    sheet.inverter(0, "x1", ("VDD", "A", "Y", "GND"))
    sheet.lines.append("C {INV_G.sym} 300 0 0 0 {name=x2}\n")
    for x, y, net in ((280, 0, "Y"), (400, 0, "Z"), (330, 40, "GND")):
        sheet._terminal(x, y, net)
    source = Path(sheet.write(folder / "PAIR.sch"))
    first = schematic.read(source)["spice"]
    path = folder / name
    old = path.read_text(encoding="utf-8")
    lines = old.splitlines(keepends=True)  # Another pin order.
    new = {"PAIR.sch": old.replace("lab=Z", "lab=Q"), "INV_G.sch": old.replace("w=10.2u", "w=20.4u"),
           "INV_G.sym": "".join(sorted(lines, key=lambda line: "name=A " in line))}[name]
    assert new != old
    with saving(path, [new]):
        try:
            found = schematic.read(source)
        except ValueError as exc:
            assert "changed during export" in str(exc), exc
            print(name, "refused", flush=True)
            continue
    assert not schematic.stale(found)
    assert found == schematic.read(source) and found["spice"] != first, name
    print(name, "current", flush=True)
print("Schematic saved during export PASS", flush=True)
