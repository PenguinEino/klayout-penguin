# SPDX-License-Identifier: GPL-3.0-or-later
"""Chips whose LVS cannot run, or whose schematic changes meanwhile. None of them is a pass."""
from pathlib import Path
import sys

from penguin import chip_reference, submission

sys.path.insert(0, str(Path(__file__).parent))
import chip_fixture as chip
from chip_check import check, dock, root, wait, win
import result_rows
import shards

MODELS = submission.current().submission.models

# Not run, with the reason and never a pass: no schematic, an unknown part, a missing symbol.
PART = "C {devices/res.sym} 800 0 0 0 {name=R1 value=1k}\nC {devices/lab_pin.sym} 800 -30 0 0 {name=q1 lab=A}\n" \
       "C {devices/lab_pin.sym} 800 30 0 0 {name=q2 lab=Y}\n"
GONE = "C {no_such_part.sym} 800 0 0 0 {name=x9}\n"
for name, sheet, reason in shards.part((("absent", None, f"no chip schematic {chip.NAME}.sch"),
                                        ("unknown", dict(extra=[PART]), "unsupported device"),
                                        ("gone", dict(extra=[GONE]), "symbol file"))):
    ed, report, job, path = check(name, chip.layout(), sheet, hand=False)
    assert report["lvs_match"] is None and not submission.passed(report), name
    assert reason in report["submission"]["lvs_note"], report["submission"]["lvs_note"]
    found = dock.findings
    assert "LVS not run" in dock.results.text and "△" in result_rows.verdict(found), result_rows.verdict(found)
    assert reason in found.summary.text and "passed" not in found.summary.text
assert chip_reference.missing_ports(".subckt t A b\n.ends\n", ".SUBCKT t B\n.ENDS\n", "t") == ["A"]
for text, reason in ((".subckt t A w=1u\n.ends\n", "parameters"), (".subckt t A\n.include x\n.ends\n", "unsupported"),
                     (".subckt t A\nX1 A A u\n.ends\n", "unsupported"), (".subckt u A\n.ends\n", "no t"),
                     (".subckt t A\nx1 A u\nX1 A u\n.ends\n.subckt u A\n.ends\n", "two parts"),
                     (".subckt t A\nx1 A u\n.ends\n.subckt u A B\n.ends\n", "unsupported"),
                     *((".subckt t A\n.ends\n" + line + "\n", "unsupported line: " + line)
                       for line in (".include x", ".param w=1u", "XM1 A A A A NMOS w=1u l=1u", ".temp 27")),
                     (".subckt t A\n.subckt u B\n.ends\n.ends\n", "Nested"), (".subckt t A\n", "Missing .ends")):
    try:
        chip_reference.flatten(text, "t", MODELS)
    except ValueError as exc:
        assert reason in str(exc), exc
    else:
        raise AssertionError(text)
assert chip_reference.flatten(".subckt t A\n.ends\n.GLOBAL VDD\n.global GND\n.end\n", "t", MODELS).endswith(
    ".ends\n.GLOBAL VDD\n.global GND\n")
assert "a=1.296e-11" in chip_reference.flatten(
    ".subckt t A B\nD1 A B DN A=expr_eng( 3.6u * 3.6u )\n+ m=1\n.ends\n", "t", MODELS)
print("LVS not run PASS", flush=True)


def changes():
    """The schematic changes while the decks run."""
    folder = root / "changed"
    folder.mkdir()
    chip.layout()[0].write(str(folder / (chip.NAME + ".gds")))
    sheet = chip.schematic(folder / (chip.NAME + ".sch"))
    win.load_layout(str(folder / (chip.NAME + ".gds")), 1)
    dock.attach()
    dock.verify_folders[dock.require()] = folder / "runs"
    dock.buttons["Submission check"].click()
    job = dock.job
    wait(lambda: job.stage_name == "LVS")
    sheet.write_text(sheet.read_text() + "\n")
    wait(lambda: not dock.job)
    assert not dock.report and "changed" in dock.status.text, dock.status.text


for _ in shards.part(("changes while the decks run",)):
    changes()
dock.shutdown_verification()
print("Unread chip schematics PASS", flush=True)
