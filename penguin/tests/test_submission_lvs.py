# SPDX-License-Identifier: GPL-3.0-or-later
"""LVS of a framed chip in the submission check, against the official deck run by hand."""
from pathlib import Path
import sys

from penguin import submission, verify

sys.path.insert(0, str(Path(__file__).parent))
import chip_fixture as chip
from chip_check import check, dock
import result_rows
import shards


def match():
    """Legal: the whole chip passes, with the official deck and options only."""
    ed, report, job, path = check("match", chip.layout(), {})
    extra = report["submission"]
    assert report["lvs_match"] is True and submission.passed(report), dock.results.text
    # The logo and the edge seal of the frame are metal without a net.
    assert dock.results.text == ("Submission check · DRC 0 · LVS match · mask layers 0 · 2 unconnected metal shapes, "
                                 "not part of the comparison"), dock.results.text
    found = dock.findings
    assert "✓" in result_rows.verdict(found) and "passed" in found.summary.text and extra["schematic"] == str(path)
    deck = (chip.PDK / "klayout/tech/lvs/run.lvs").resolve()
    assert report["input_sha256"][str(deck)] == verify.digest(deck)
    assert [c[3].rpartition("/")[2] for c in report["commands"]] == ["run.drc", "run.lvs", "run_mdp.drc", "run_IP62.drc"]
    assert str(path.resolve()) in report["input_sha256"]
    frame = next(f for f in report["input_sha256"] if f.endswith("OSS_ESD_5V_ANA.sch"))
    assert report["input_sha256"][frame] == verify.digest(frame)
    dock.call(found._check)
    assert dock.report is report, dock.status.text
    # The result belongs to this schematic.
    path.write_text(path.read_text() + "\n")
    dock.call(found._check)
    assert not dock.report and "match" not in dock.results.text, dock.results.text
    print("Framed chip match PASS", flush=True)


def illegal(name, layout, sheet):
    """One wire to a pad is open, or two are swapped."""
    ed, report, job, path = check(name, chip.layout(**layout), sheet)
    found = dock.findings
    assert report["lvs_match"] is False and not submission.passed(report), name
    assert "LVS mismatch" in dock.results.text and "✕" in result_rows.verdict(found), dock.results.text
    problem = next(p for p in found.entries if p and p.kind == "chip")
    assert problem.places and "pad" in problem.body[0] and len(problem.body) > 1, problem
    result_rows.select(found, found.entries.index(problem))
    assert dock.focus, dock.status.text
    assert dock.report is report, dock.status.text
    print(f"{name} PASS", flush=True)


def label():
    """A wrong label drops the pin of the chip."""
    ed, report, job, path = check("label", chip.layout(labels={"A": "B"}), {})
    assert report["lvs_match"] is False


for test, *args in shards.part(((match,), (illegal, "open", dict(cut=("A",)), {}),
                                (illegal, "swapped", {}, dict(pads={"A": "P7", "Y": "P6"})),
                                (illegal, "supply", {}, dict(pads={"GND": "VDD", "VDD": "VSS"})), (label,))):
    test(*args)
dock.shutdown_verification()
print("Submission LVS PASS", flush=True)
