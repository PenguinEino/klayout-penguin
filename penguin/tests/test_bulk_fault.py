# SPDX-License-Identifier: GPL-3.0-or-later
"""Divert a real TR-1um PMOS well tap while preserving its source and all ports.

Run from the repository root with the built fork::

    export QT_QPA_PLATFORM=offscreen PENGUIN_RESULTS="$(mktemp -d)"
    export PENGUIN_HOME="$PENGUIN_RESULTS/home"
    mkdir -p "$PENGUIN_HOME"
    ./penguin/run -nc -z -r "$PWD/penguin/tests/test_bulk_fault.py"
    find "$PENGUIN_RESULTS/bulk-fault" -name layout.extracted

The three stock deck runs must give DRC 0 throughout and strict LVS match,
mismatch, match. Only the fourth PMOS node in layout.extracted changes.
"""
from copy import deepcopy
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import editor, schematic as sch, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import examples
from inverter_fixture import route_inverter


dock = ui.panel


def wire(top, project):
    route_inverter(top, project)
    pts = {label: pt for _, _, pt, label, _ in sch.anchors(top, project)}
    bg, src, gate, vdd = (pts[k] for k in ("M7.BG", "M7.S", "M7.G", "port.VDD"))
    ly = top.layout()
    metal = top.shapes(ly.find_layer(*sch._M1))
    # Route VDD above the well tap so only the branch needs to move.
    rail, = [s for s in metal.each() if s.is_path() and list(s.path.each_point()) == [vdd, src]]
    width = rail.path.width
    up = pya.Vector(0, round(8 / ly.dbu))
    rail.path = pya.Path([vdd, vdd + up, src + up, src], width)
    branch = pya.Path([bg, bg + up], width)
    metal.insert(branch)
    y = gate.y + round(4 / ly.dbu)
    wrong = pya.Path([bg, pya.Point(bg.x, y), pya.Point(gate.x, y), gate], width)
    return metal, branch, wrong


def divert(ed, metal, branch, wrong):
    # Reacquire the untagged route after each native rollback.
    tap, = [s for s in metal.each() if s.is_path() and s.path == branch]
    assert not tap.properties()
    ed.rejected = ""
    ed.view.transaction("Connect M7.BG to A")
    try:
        tap.path = wrong
    except BaseException:
        ed.view.cancel_transaction()
        raise
    ed.view.commit()
    assert not ed.view.is_transacting()


def signoff(ed, directory, bulk):
    result = verify.run(ed.top, ed.project, directory)
    folder = Path(result["directory"])
    assert result["drc_count"] == 0, result["drc_report"]
    assert result["lvs_match"] == (bulk == "VDD"), result["lvs_log"]
    assert "strict_stdcel_pins=true" in result["commands"][1]
    assert (folder / "reference.spice").read_text() == ed.project["spice"]
    # Check the actual extractor output independently of the editor's net names.
    records = [line.split() for line in (folder / "layout.extracted").read_text().splitlines()]
    ports, = [r[1:] for r in records if r and r[0] == ".SUBCKT"]
    assert ports[0] == "INV_X1" and sorted(ports[1:]) == ["A", "GND", "VDD", "Y"], ports
    mos = sorted(r[1:6] for r in records if r and r[0].startswith("XM"))
    assert mos == [["Y", "A", "GND", "GND", "NMOS"], ["Y", "A", "VDD", bulk, "PMOS"]], mos
    print(directory.name, "M7.BG", bulk, "DRC 0, strict LVS", result["lvs_match"], folder, flush=True)
    decks = {f: h for f, h in result["input_sha256"].items() if Path(f).parent != folder}
    return result["layout_sha256"], decks


def check(project, results):
    cv = dock.window.create_layout(project["pdk"], 1)
    top = cv.layout().create_cell(project["cell"])
    cv.cell = top
    sch.apply(top, project)
    routes = wire(top, project)
    ed = dock.add_editor(dock.window.current_view(), top, project)
    assert not ed.issues, ed.issues
    original = deepcopy(project)
    clean, decks = signoff(ed, results / "before", "VDD")
    ed.protect = True
    for mode in editor.MODES:
        ed.mode = mode
        divert(ed, *routes)
        assert ed.rejected and ed.last_fault.rule == "SHORT", ed.rejected
        assert set(ed.last_fault.nets) == {"A", "VDD"}, ed.last_fault
        print(mode, "rejected", ed.rejected, flush=True)
        dock.tick()
        assert verify.revision(top) == clean and ed.project == original and not ed.issues

    # Inject the very same fault in this disposable layout only.
    ed.protect = False
    try:
        divert(ed, *routes)
    finally:
        ed.protect = True
    assert not ed.rejected and ed.project == original
    dock.tick()
    assert {(v.rule, v.nets) for v in ed.issues} == {("SHORT", ("A", "VDD")), ("OPEN", ("VDD",))}, ed.issues
    changed, same_decks = signoff(ed, results / "fault", "A")
    assert changed != clean and same_decks == decks

    dock.window.cm_undo()
    dock.tick()
    assert not ed.issues and ed.project == original
    assert signoff(ed, results / "undo", "VDD") == (clean, decks)


with tempfile.TemporaryDirectory(prefix="penguin-bulk-") as work:
    check(sch.read(examples.make(work)["inv"]), Path(os.environ.get("PENGUIN_RESULTS", work)) / "bulk-fault")
    print("PMOS bulk wiring, protected rollback and strict LVS after Undo PASS")
