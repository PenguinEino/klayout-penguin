# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless native transactions on disposable TR-1um wrappers and static copies.

Reproduce from the repository root after building the fork::

    ./penguin/env bash
    export QT_QPA_PLATFORM=offscreen PENGUIN_RESULTS="$(mktemp -d)"
    export PENGUIN_HOME="$PENGUIN_RESULTS/home"
    mkdir -p "$PENGUIN_HOME"
    ./penguin/run -nc -z -r "$PWD/penguin/tests/test_device_trim.py"
    find "$PENGUIN_RESULTS/device-trim" -name result.json

Each case writes a separate verification directory with the actual deck reports.
The legal M1 chamfer and repaired drain pass both decks. Protected transactions
reject removing the sole M2.D cut. To reproduce the original defect, the test
disables protection on a local copy and calls the decks directly. This produces
zero DRC findings but a strict LVS mismatch in missing-contact. Restoring the
cut clears INVALID. In redundant, retaining one of four M7 drain contacts keeps
strict LVS matching. Enforce rejects this incomplete array. Notify retains the
edit and reports CO.SM and CO.GG, which the official DRC also flags.
"""
from pathlib import Path
import os
import sys
import tempfile
import time

import pya
from penguin import device_guard, editor, schematic as sch, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import examples
from inverter_fixture import route_inverter


dock = ui.panel
B, P, R = pya.Box, pya.Point, pya.Region
drain_cut = B(1500, -500, 2500, 500)


def layout(project, wired=False):
    cv = dock.window.create_layout(project["pdk"], 1)
    top = cv.layout().create_cell(project["cell"])
    cv.cell = top
    assert top.layout().dbu == 0.001
    sch.apply(top, project)
    if wired:
        route_inverter(top, project)
    return top


def wrapper(top, project, name):
    return sch._instances(top, project)[sch._uid(name, 0)]


def leaf(top, project, name="M2"):
    return next(i for i in wrapper(top, project, name).cell.each_inst() if i.cell.name.startswith("fet_"))


def shapes(cell, layer):
    return cell.shapes(cell.layout().layer(*editor.LAYERS[layer]))


def trim(inst, layer, cut):
    """Retarget only this instance. Never write to the original variant."""
    original = inst.cell
    ly = original.layout()
    assert inst.is_pcell() and original.is_library_cell()
    copy = ly.create_cell(original.name + "_local")
    li = ly.layer(*editor.LAYERS[layer])
    for index in ly.layer_indices():
        region = R(original.begin_shapes_rec(index))
        if index == li:
            before = region.area()
            region -= R(cut)
            assert region.area() < before
        copy.shapes(index).insert(region)
    inst.cell_index = copy.cell_index()
    assert not inst.is_pcell() and not copy.is_library_cell()


def signature(top):
    ly = top.layout()
    # A cancelled native transaction may change iteration order.
    return {c.name: (sorted((i.cell.name, str(i.cell_inst), sorted(i.properties().items()))
                            for i in c.each_inst()),
                     sorted((idx, str(s), sorted(s.properties().items()))
                            for idx in ly.layer_indices() for s in c.shapes(idx).each()))
            for c in [top, *(ly.cell(index) for index in top.called_cells())]}


def native(ed, action, reason=None):
    before = signature(ed.top)
    pins = sch.anchors(ed.top, ed.project)
    ed.rejected = ""
    ed.warned.clear()  # Only the first change of a device is refused.
    ed.view.transaction("Test device trimming")
    try:
        action()
    except BaseException:
        ed.view.cancel_transaction()
        raise
    ed.view.commit()
    assert not ed.view.is_transacting()
    assert sch.anchors(ed.top, ed.project) == pins
    if reason:
        assert reason in ed.rejected, (reason, ed.rejected)
        assert signature(ed.top) == before, ed.rejected
        print("Rolled back", ed.mode, ed.rejected, flush=True)
    else:
        assert not ed.rejected and signature(ed.top) != before, ed.rejected


def verify_case(top, project, folder, match, expected_rules=()):
    result = verify.run(top, project, folder)
    print("DRC", result["drc_count"], "strict LVS", result["lvs_match"], result["directory"], flush=True)
    assert result["lvs_match"] == match
    assert result["drc_count"] == len(expected_rules)
    if expected_rules:
        text = Path(result["drc_report"]).read_text()
        for rule in expected_rules:
            assert f"<category>'{rule}:" in text
    return result


def check_inverter(project, folder):
    top = layout(project, wired=True)
    ed = dock.add_editor(dock.window.current_view(), top, project)
    assert not ed.issues
    for mode in editor.MODES:
        ed.mode = mode
        native(ed, lambda: trim(leaf(top, project), "CO", drain_cut), "M2.D")
        assert leaf(top, project).is_pcell()
    ed.mode = "Enforce"
    native(ed, lambda: trim(leaf(top, project), "AN", B(-3300, 1600, 3300, 1700)), "M2")
    native(ed, lambda: trim(leaf(top, project), "M1", B(1900, -100, 2100, 100)), "terminal geometry")
    native(ed, lambda: trim(leaf(top, project), "M1", B(3200, -1300, 3300, 1300)), "enclosure")
    native(ed, lambda: wrapper(top, project, "M2").flatten(1), "missing")
    # One surviving PMOS drain contact preserves connectivity but leaves
    # an incomplete row. Only the design rules should object to this edit.
    def thin_row():
        trim(leaf(top, project, "M7"), "CO", B(1500, -3500, 2500, 1500))
    native(ed, thin_row, "CO.SM")
    ed.mode = "Notify"
    native(ed, thin_row)
    dock.tick()
    assert {v.rule for v in ed.issues} == {"CO.SM", "CO.GG"}, ed.issues
    verify_case(top, project, folder / "redundant", True, ("CO.SM", "CO.GG"))
    ed.mode = "Enforce"
    dock.window.cm_undo()
    dock.tick()
    assert leaf(top, project, "M7").is_pcell() and not ed.issues
    # A small legal bevel and an adjoining untagged route pass both decks.
    bevel = pya.Polygon([P(3200, 1300), P(3300, 1300), P(3300, 1200)])
    native(ed, lambda: trim(leaf(top, project), "M1", bevel))
    native(ed, lambda: shapes(top, "M1").insert(B(2000, -900, 7000, 900)))
    dock.refresh()
    assert not ed.issues and ed.base.probe("M1", P(6000, 0)) == {"Y"}
    valid = signature(top)
    dock.run_verify(folder / "legal")
    deadline = time.monotonic() + 60
    while dock.job and time.monotonic() < deadline:
        dock.check_job()
        time.sleep(0.025)
    assert dock.report and dock.report["drc_count"] == 0 and dock.report["lvs_match"]
    print("Legal M1 trim and lead", dock.results.text, dock.report["directory"], flush=True)

    # Deliberately bypass protection on this disposable layout to exercise
    # INVALID, report invalidation, Undo, then a physical contact repair.
    def remove_contact():
        cell = leaf(top, project).cell
        assert not cell.is_library_cell()
        co = shapes(cell, "CO")
        next(s for s in co.each() if s.bbox() == drain_cut).delete()
    ed.protect = False
    native(ed, remove_contact)
    ed.protect = True
    dock.tick()
    assert dock.issues.count == 1 and dock.issues.item(0).text.startswith("INVALID  M2.D")
    assert dock.report is None and "pending" in dock.results.text
    try:
        ed.fresh()
    except ValueError as exc:
        assert "M2.D" in str(exc)
    else:
        raise AssertionError("A damaged device was trusted for routing or signoff")
    verify_case(top, project, folder / "missing-contact", False)
    dock.window.cm_undo()
    dock.tick()
    assert signature(top) == valid and not ed.issues
    dock.window.cm_redo()
    dock.tick()
    assert signature(top) == valid and not ed.issues
    assert "M2.D" in dock.status.text and dock.window.manager().has_redo()
    # Replay the damage explicitly unprotected for the repair fixture.
    ed.set_protection(False)
    dock.window.cm_redo()
    ed.set_protection(True)
    dock.tick()
    assert ed.issues[0].rule == "INVALID"
    native(ed, lambda: shapes(top, "M1").insert(B(2000, -900, 8000, 900)), "M2.D")

    def repair(extra=False):
        shapes(leaf(top, project).cell, "CO").insert(drain_cut)
        if extra:
            shapes(top, "M1").insert(B(60000, 60000, 61000, 63000))
    native(ed, lambda: repair(True), "M1.W1")
    native(ed, repair)
    dock.tick()
    ed.fresh()
    assert not ed.issues
    verify_case(top, project, folder / "repaired", True)


def check_attachment(project):
    top = layout(project)
    view = dock.window.current_view()
    trim(leaf(top, project), "CO", drain_cut)
    before = list(dock.editors)
    try:
        dock.add_editor(view, top, project)
    except device_guard.BrokenContact as exc:
        assert exc.label == "M2.D"
    else:
        raise AssertionError("Attached a damaged static copy")
    assert dock.editors == before
    view.transaction("Restore detached terminal")
    shapes(leaf(top, project).cell, "CO").insert(drain_cut)
    view.commit()
    ed = dock.add_editor(view, top, project)
    # Flatten the leaf, preserving its enclosing bound wrapper and Xschem ID.
    native(ed, lambda: leaf(top, project, "M7").flatten(1))
    ed.fresh()


def check_fingers(project):
    top = layout(project)
    ed = dock.add_editor(dock.window.current_view(), top, project)
    native(ed, lambda: trim(leaf(top, project, "M1"), "CO", B(3500, -500, 4500, 500)), "S[1]")
    # Leave the contact intact but cut the gate runner between two fingers.
    def split_gate():
        runner = shapes(wrapper(top, project, "M1").cell, "GC")
        edited = R(runner) - R(B(-700, 5100, 700, 6300))
        runner.clear()
        runner.insert(edited)
    native(ed, split_gate, "every finger")


def check_other_terminals(paths):
    chain = sch.read(paths["hierarchy"])
    top = layout(chain)
    ed = dock.add_editor(dock.window.current_view(), top, chain)
    child = sch.child_project(chain, "INV_X1")
    cell = top.layout().cell(child["cell"])
    native(ed, lambda: trim(leaf(cell, child), "CO", drain_cut), "x1/M2.D")

    network = sch.read(paths["passive"])
    top = layout(network)
    ed = dock.add_editor(dock.window.current_view(), top, network)
    for device, cell_prefix, box, terminal in (
            ("D1", "diode_n", B(-1000, -1000, 1000, 1000), "MINUS"),
            ("C1", "moscap", B(-12000, -12000, 12000, 12000), "1"),
            ("R1", "res_poly", B(-11500, -1000, -9500, 1000), "PLUS")):
        cell = wrapper(top, network, device).cell
        part = next(i for i in cell.each_inst() if i.cell.name.startswith(cell_prefix))
        native(ed, lambda: trim(part, "CO", box), f"{device}.{terminal}")


with tempfile.TemporaryDirectory(prefix="penguin-device-trim-") as work:
    examples_by_name = examples.make(work)
    inv = sch.read(examples_by_name["inv"])
    results = Path(os.environ.get("PENGUIN_RESULTS", work)) / "device-trim"
    check_inverter(inv, results)
    check_attachment(inv)
    check_fingers(sch.read(examples_by_name["mirror"]))
    check_other_terminals(examples_by_name)
    print("Protected trims, device contacts, repair, attachment and strict LVS PASS")
