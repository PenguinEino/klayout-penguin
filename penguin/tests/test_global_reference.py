# SPDX-License-Identifier: GPL-3.0-or-later
"""DRC + LVS of a cell whose schematic has a .GLOBAL supply, against the official deck run by hand."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pya
from penguin import editor, schematic, submission, ui, verify, wording

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import chip_fixture as chip
import examples
import shards
from submission_fixture import wait
import together

wording.language = "en"
dock = ui.panel
dock.timer.stop()
root = Path(tempfile.mkdtemp(prefix="global-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
chip.global_inverter(root)


def official(report, sheet):
    """Xschem's own netlist and the unmodified deck on the submitted layout."""
    out = Path(tempfile.mkdtemp(dir=root))
    subprocess.run(["xschem", "-x", "-q", "-n", "-s", "-o", out, "--tcl", "set lvs_netlist 1", sheet],
                   check=True, cwd=root, capture_output=True)
    args = dict(input=Path(report["directory"]) / "layout.gds", top_cell=sheet.stem, circuit=out / (sheet.stem + ".spice"),
                extracted=out / "extracted", report=out / "lvs.lvsdb", strict_stdcel_pins="true")
    text = subprocess.run(["klayout", "-b", "-r", chip.PDK / "klayout/tech/lvs/run.lvs",
                           *(a for k, v in args.items() for a in ("-rd", f"{k}={v}"))],
                          check=True, cwd=out, env=verify.verifier_env(), capture_output=True, text=True).stdout
    match = "INFO : Congratulations! Netlists match." in text
    assert match != ("ERROR : Netlists don't match" in text)
    return match


PINS = dict(VDD=(30, -40), A=(-20, 0), Y=(100, 0), GND=(30, 40))
chip.global_inverter(root, "INV_B", hidden=("VDD", "GND"))
chip.global_inverter(root, "INV_K", hidden=(), kept=("VDD", "GND"))  # A pin and a .GLOBAL label on the same net.

chip.global_inverter(root, "INV_L")
small = root / "INV_L.sch"  # Its .GLOBAL supply is written vdd. SPICE and the deck read VDD.
small.write_text(small.read_text().replace("lab=VDD", "lab=vdd"))


def sheet(name, ports, *blocks):
    """A chain of blocks, each (symbol, {pin: net})."""
    result = examples._Sheet(ports)
    for i, (symbol, nets) in enumerate(blocks):
        result.lines.append(f"C {{{symbol}.sym}} {300 * i} 0 0 0 {{name=x{i + 1}}}\n")
        for pin, net in nets.items():
            result._terminal(300 * i + PINS[pin][0], PINS[pin][1], net)
    return Path(result.write(root / (name + ".sch")))


FULL = dict(VDD="iopin", A="ipin", Y="opin", Z="opin", GND="iopin")
X1 = "INV_X1", dict(VDD="VDD", A="A", Y="Y", GND="GND")
WITH_GND = dict(A="Y", Y="Z", GND="GND")
sheet("MID", dict(A="ipin", Y="opin", GND="iopin"), ("INV_G", dict(A="A", Y="Y", GND="GND")))
shutil.copyfile(root / "INV_G.sym", root / "MID.sym")
PAIR = sheet("PAIR", FULL, X1, ("INV_G", WITH_GND))
BOTH = sheet("BOTH", FULL, X1, ("INV_B", dict(A="Y", Y="Z")))
DEEP = sheet("DEEP", FULL, X1, ("MID", WITH_GND))
MIXED = sheet("MIXED", dict(FULL, W="opin"), ("INV_K", X1[1]), ("INV_G", WITH_GND), ("INV_B", dict(A="Z", Y="W")))
INNER = sheet("INNER", dict(A="ipin", Y="opin", Z="opin", GND="iopin"),
              ("INV_G", dict(A="A", Y="Y", GND="GND")), ("INV_G", WITH_GND))
FLAT = root / "INV_G.sch"
LOWER = sheet("LOWER", FULL, X1, ("INV_L", WITH_GND))
TWO = sheet("TWO", dict(A="ipin", Y="opin", Z="opin", GND="iopin"),
            ("INV_G", dict(A="A", Y="Y", GND="GND")), ("INV_L", WITH_GND))


def label(ed, net):
    """The pin label that the deck asks for on the metal of a supply without a port."""
    at = next(a for a in editor.anchors(ed.top, ed.project) if a.net == net and a.layer == "M1")
    ed.top.shapes(ed.top.layout().layer(48, 0)).insert(pya.Text(net, at.point.x, at.point.y))


def judge(hand, report, path, loose, labels, match):
    print(path.stem, loose, labels, "deck", hand, "Penguin", report["lvs_match"], report["port_error"], flush=True)
    assert report["deck_lvs_match"] is report["lvs_match"] is hand is match and not report["port_error"]


reports = []
checks = together.Verifications()
# The taps join every GND through the substrate, with or without a wire.
# (sheet, hidden nets left unwired, supplies labelled in the top cell, verdict)
for path, loose, labels, match in shards.part((
        (FLAT, (), (), False), (FLAT, (), ("VDD",), True),
        (PAIR, (), (), True), (PAIR, (("x2", "VDD"),), (), False),
        (BOTH, (), (), True), (BOTH, (("x2", "VDD"),), (), False), (BOTH, (("x2", "GND"),), (), True),
        (DEEP, (), (), True), (DEEP, (("x2", "VDD"),), (), False),
        (MIXED, (), (), True), (MIXED, (("x3", "GND"),), (), True), (MIXED, (("x2", "VDD"),), (), False),
        # Only the blocks use this supply. The deck wants its pin at the top all the same.
        (INNER, (), ("VDD",), True), (INNER, (), (), False), (INNER, (("x2", "VDD"),), ("VDD",), False),
        (LOWER, (), (), True), (LOWER, (("x2", "VDD"),), (), False),
        (TWO, (), ("VDD",), True), (TWO, (("x2", "VDD"),), ("VDD",), False))):
    dock.generate(str(path))
    channels.place_and_route(dock, loose)
    ed = dock.require()
    # The live state treats the supply as one net: it is open while a block is not wired, and never a short.
    rules = {(i.rule, i.nets) for i in ed.issues}
    assert rules == {("OPEN", (net,)) for _, net in loose if net != "GND"}, (path.stem, rules)
    for net in labels:
        label(ed, net)
    checks.run(ed.top, ed.project, root / "runs",
               lambda report, case=(path, loose, labels, match): reports.append((report, *case)))
checks.finish()
together.in_order(lambda report, path, *_: official(report, path), reports, judge)
print("Global supply of a cell PASS", flush=True)

# While drawing: a guide leads to the open supply, a wire of VDD may end there and one of another net may not.
for path, open_net in shards.part(((PAIR, "x2"), (DEEP, "x2"))):
    dock.generate(str(path))
    channels.place_and_route(dock, ((open_net, "VDD"),))
    ed = dock.require()
    dock.call(dock.refresh)
    assert len(dock.lines) == 1, (path.stem, len(dock.lines))
    inner = next(a for a in editor.anchors(ed.top, ed.project)
                 if a.net == "VDD" and a.label.startswith(open_net + "/") and a.label.endswith("M7.S"))
    wire = {"M1": pya.Region(pya.Box(inner.point, inner.point).enlarged(700, 700))}
    assert ed.base.probe(inner.layer, inner.point) == {"VDD"}
    assert not ed.base.check("VDD", wire), [str(v) for v in ed.base.check("VDD", wire)]
    assert "SHORT" in {v.rule for v in ed.base.check("A", wire)}
    # Xschem names the net by its place in the hierarchy.
    bridge = schematic.Bridge(ed.project)
    deep = [target for target, owner in bridge._aliases.items() if owner == "VDD"]
    assert any(target.startswith("x2/") and target.endswith("/VDD") for target in deep), deep
print("Global supply while drawing PASS", flush=True)


def unread():
    """Any other line outside of the circuits stops LVS, never silently. The submission check still runs the rest."""
    odd = root / "ODD.sch"
    odd.write_text(FLAT.read_text() + 'C {devices/netlist_at_end.sym} 700 0 0 0 {name=s4 value=".include more.spice"}\n')
    dock.generate(str(odd))
    channels.place_and_route(dock)
    ed = dock.require()
    try:
        verify.run(ed.top, ed.project, root / "runs")
    except verify.Unread as exc:
        assert str(exc) == "LVS not run: unsupported line in the schematic: .include more.spice", exc
    else:
        raise AssertionError("An unread line was ignored")
    dock.verify_folders[ed] = root / "runs"
    dock.buttons["Submission check"].click()
    assert dock.job, dock.status.text
    wait(lambda: not dock.job)
    report = dock.report
    assert report["lvs_match"] is None and not submission.passed(report), dock.status.text
    assert ".include more.spice" in report["submission"]["lvs_note"] and "LVS not run" in dock.results.text


for scene in shards.part((unread,)):
    scene()
dock.shutdown_verification()
print("Unread line PASS", flush=True)
