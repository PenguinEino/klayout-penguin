# SPDX-License-Identifier: GPL-3.0-or-later
"""Paired TR-1um fault injections at the native transaction boundary.

Run with QT_QPA_PLATFORM=offscreen and isolated PENGUIN_HOME and PENGUIN_RESULTS
through penguin/run -nc -z -r "$PWD/penguin/tests/test_guard_matrix.py".
"""
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import editor, schematic

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import examples
from inverter_fixture import route_inverter
from penguin import wording

wording.language = "en"

if not __debug__:
    raise RuntimeError("The guard matrix requires Python assertions")

P, B, T, V = pya.Point, pya.Box, pya.Trans, pya.Vector
window = pya.MainWindow.instance()
rows = []
MODES = ("Enforce", "Notify", "Post Edit")
EXPECTED = """
endpoint.clear endpoint.touch midspan.detour midspan.cross
via.same via.cross open.redundant open.last
width.at.1800 width.below.1750 width.above.1850
spacing.at.1400 spacing.below.1350 spacing.above.1450
enclosure.at.1000 enclosure.below.950 enclosure.above.1050
array.single array.bridge bulk.rail bulk.gate hierarchy.same hierarchy.x2
binding.valid binding.duplicate schematic.current schematic.stale
""".split()


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def properties(item):
    return sorted(item.properties().items(), key=repr)


def placement(inst):
    array = inst.cell_inst
    return (inst.cell.name, str(array.cplx_trans), str(array.a), str(array.b),
            array.na, array.nb, properties(inst))


def fingerprint(ed):
    """Record multiplicity, native shape types, hierarchy and bindings, ignoring record order."""
    layout = ed.top.layout()
    layers = sorted((i, str(layout.get_info(i))) for i in layout.layer_indexes())
    cells = {}
    for index in [ed.top.cell_index(), *ed.top.called_cells()]:
        cell = layout.cell(index)
        shapes = sorted(((i, str(s), properties(s)) for i, _ in layers
                         for s in cell.shapes(i).each()), key=repr)
        instances = sorted((placement(i) for i in cell.each_inst()), key=repr)
        params = sorted(cell.pcell_parameters_by_name().items()) if cell.is_pcell_variant() else []
        cells[cell.name] = (properties(cell), repr(params), instances, shapes)
    return digest([ed.top.name, layout.dbu, layers, cells, ed.revision, ed.project, ed.projects])


def shapes(top, layer="M1"):
    return top.shapes(top.layout().layer(*editor.LAYERS[layer]))


def put(top, net, box, layer="M1"):
    editor.put(top, net, {layer: pya.Region(box)})


@contextmanager
def fixture(project=None):
    cv = window.create_layout("TR-1um", 1)
    try:
        top = cv.layout().create_cell(project["cell"] if project else "MATRIX")
        cv.cell = top
        if project:
            schematic.apply(top, project)
        for layer in ("M1", "M2", "V1"):
            shapes(top, layer)
        yield top
    finally:
        window.close_current_view()


def extract(ed):
    # Full extraction, without consulting Guard, previous issues or the
    # incremental verdict. A malformed binding can prevent extraction itself.
    try:
        state = editor.snapshot(ed.top, ed.project)
    except ValueError as exc:
        return [], str(exc)
    return state.report(True), ""


def run(top, project, cases):
    ed = editor.Editor(window.current_view(), top, project)
    try:
        baseline, error = extract(ed)
        assert not error and all(v.rule == "OPEN" for v in baseline), (error, baseline)
        original = fingerprint(ed)
        for mode in MODES:
            ed.mode = mode
            redo = None
            for name, action, rule, nets in cases:
                # OPEN is a routable intermediate state. Only Enforce
                # rejects pure dimension violations. Connectivity always blocks.
                dimensional = rule in ("M1.W1", "M1.S1", "M2.V1")
                veto = rule not in ("", "OPEN") and (mode == "Enforce" or not dimensional)
                stale = rule == "STALE"
                if stale:
                    source = Path(project["source"])
                    saved = source.read_bytes()
                    changed = saved.replace(b"10.2u", b"13.6u")
                    assert changed != saved
                    source.write_bytes(changed)
                try:
                    if project:
                        assert schematic.stale(project) == stale
                    redo = exercise(ed, original, baseline, redo, name, action, rule, nets, veto)
                finally:
                    if stale:
                        source.write_bytes(saved)
    finally:
        ed.close()


def exercise(ed, original, baseline, redo, name, action, rule, nets, veto):
    assert fingerprint(ed) == original
    ed.rejected = ""
    ed.view.transaction(name)
    try:
        action()
        candidate = fingerprint(ed)
        assert candidate != original, name
        issues, error = extract(ed)
        fresh = list((Counter(issues) - Counter(baseline)).elements())
    except BaseException:
        ed.view.cancel_transaction()
        raise
    ed.view.commit()
    assert not ed.view.is_transacting()
    after = fingerprint(ed)
    rejected = ed.guard.vetoed
    fault = ed.last_fault
    row = dict(name=name, mode=ed.mode, expected_rule=rule or "CONTROL", expected_nets=nets,
               expect_veto=veto, veto=rejected, reason=ed.rejected, before=original,
               candidate=candidate, after=after, extraction_error=error,
               new_issues=[(v.rule, v.nets) for v in fresh])
    rows.append(row)
    failures = []
    if rule == "BINDING":
        if "duplicated or arrayed binding" not in error or "duplicated or arrayed binding" not in ed.rejected:
            failures.append("binding diagnostic")
    elif error:
        failures.append("extraction")
    elif rule == "STALE":
        if "Save Xschem" not in ed.rejected:
            failures.append("freshness diagnostic")
    elif veto and (not fault or fault.rule != rule or fault.nets != nets):
        failures.append("guard diagnostic")
    expected = [] if rule in ("", "BINDING", "STALE") else [(rule, nets)]
    if name == "bulk.gate":
        # The PMOS well tap is no longer connected to its old VDD rail.
        expected.append(("OPEN", ("VDD",)))
    if name == "hierarchy.x2":
        # The misplaced MID landing touches Y but is isolated from the
        # original MID terminals on the two inverters.
        expected.append(("OPEN", ("MID",)))
    row["expected_new_issues"] = expected
    if Counter((v.rule, v.nets) for v in fresh) != Counter(expected):
        failures.append("unexpected extraction delta")
    if rejected != bool(ed.rejected):
        failures.append("veto status")
    if not rejected:
        if after != candidate or extract(ed) != (issues, error):
            failures.append("committed candidate mismatch")
        redo = candidate
        window.cm_undo()
        row["undo"] = fingerprint(ed)
        if row["undo"] != original:
            failures.append("undo")
    # Every veto follows an accepted and undone control in this same view.
    # Its Redo must still be the control, never the aborted transaction.
    window.cm_redo()
    row["expected_redo"] = redo
    row["redo"] = fingerprint(ed)
    if redo is None or row["redo"] != redo:
        failures.append("redo")
    window.cm_undo()
    row["restored"] = fingerprint(ed)
    if row["restored"] != original or extract(ed) != (baseline, ""):
        failures.append("restore")
    row["failures"] = failures
    if failures or rejected != veto or (rejected and after != original):
        print("Mismatch", row, flush=True)
    return redo


def bridges():
    with fixture() as top:
        put(top, "A", B(-20000, -2000, -12000, 2000))
        put(top, "B", B(-2000, -12000, 2000, 12000))
        put(top, "A", B(12000, -2000, 20000, 2000))
        metal = shapes(top)

        def path(y):
            return metal.insert(pya.Path([P(-15000, 0), P(-15000, y), P(15000, y), P(15000, 0)], 2000))

        run(top, None, [
            ("endpoint.clear", lambda: metal.insert(B(-13000, -1000, -5000, 1000)), "", ()),
            ("endpoint.touch", lambda: metal.insert(B(-13000, -1000, -2000, 1000)), "SHORT", ("A", "B")),
            ("midspan.detour", lambda: path(16000), "", ()),
            ("midspan.cross", lambda: path(10000), "SHORT", ("A", "B")),
        ])


def cuts():
    with fixture() as top:
        put(top, "A", B(-20000, -2000, 20000, 2000))
        for x, net in ((-10000, "A"), (10000, "B")):
            put(top, net, B(x-2000, -20000, x+2000, 20000), "M2")

        def paste(x):
            shapes(top).insert(B(19000, -1000, 30000, 1000))
            shapes(top, "V1").insert(B(x-700, -700, x+700, 700))

        run(top, None, [
            ("via.same", lambda: paste(-10000), "", ()),
            ("via.cross", lambda: paste(10000), "SHORT", ("A", "B")),
        ])
    with fixture() as top:
        for layer in ("M1", "M2"):
            put(top, "Y", B(-12000, -2000, 12000, 2000), layer)
        cuts = shapes(top, "V1")
        for x in (-6000, 6000):
            cuts.insert(B(x-700, -700, x+700, 700))
        run(top, None, [
            ("open.redundant", lambda: next(cuts.each()).delete(), "", ()),
            ("open.last", cuts.clear, "OPEN", ("Y",)),
        ])


def boundaries():
    with fixture() as top:
        put(top, "A", B(-5000, 0, 0, 5000))
        cases = []
        for label, delta in (("at", 0), ("below", -50), ("above", 50)):
            for name, threshold, rule in (("width", 1800, "M1.W1"), ("spacing", 1400, "M1.S1")):
                n = threshold + delta
                box = B(5000, 0, 5000+n, 5000) if name == "width" else B(n, 0, 6000, 5000)
                cases.append((f"{name}.{label}.{n}", lambda box=box: put(top, "B", box),
                              rule if delta < 0 else "", ()))
        run(top, None, cases)
    with fixture() as top:
        put(top, "A", B(-2500, -2500, 2500, 2500))

        def via(edge):
            put(top, "A", B(-1700, -1700, edge, 1700), "M2")
            shapes(top, "V1").insert(B(-700, -700, 700, 700))

        run(top, None, [
            ("enclosure.at.1000", lambda: via(1700), "", ()),
            ("enclosure.below.950", lambda: via(1650), "M2.V1", ()),
            ("enclosure.above.1050", lambda: via(1750), "", ()),
        ])


def array():
    with fixture() as top:
        child = top.layout().create_cell("Hand")
        put(child, "RAIL", B(0, 0, 4000, 4000))

        def pair(pitch):
            return pya.CellInstArray(child.cell_index(), T(1, True, 0, 0), V(pitch, 0), V(), 2, 1)

        top.insert(pair(16000)).set_property(93, "original")

        def stretch(end):
            inst = next(top.each_inst())
            inst.cell_inst = pair(20000)
            inst.set_property(93, "changed")
            shapes(top).insert(B(2000, 0, end, 4000))

        run(top, None, [
            ("array.single", lambda: stretch(14000), "", ()),
            ("array.bridge", lambda: stretch(22000), "SHORT", ("Hand[0]/RAIL", "Hand[1]/RAIL")),
        ])


def bulk(project):
    with fixture(project) as top:
        route_inverter(top, project)
        pins = {key: pt for _, _, pt, key, _ in schematic.anchors(top, project)}
        bg, src, gate, vdd = (pins[k] for k in ("M7.BG", "M7.S", "M7.G", "port.VDD"))
        # Same diversion as the strict extractor control in test_bulk_fault.
        metal = shapes(top)
        rail, = [s for s in metal.each() if s.is_path() and list(s.path.each_point()) == [vdd, src]]
        up = V(0, 8000)
        rail.path = pya.Path([vdd, vdd + up, src + up, src], 1800)
        branch = pya.Path([bg, bg + up], 1800)
        metal.insert(branch)

        def divert(points):
            tap, = [s for s in metal.each() if s.is_path() and s.path == branch]
            tap.path = pya.Path(points, 1800)

        y = gate.y + 4000
        run(top, project, [
            ("bulk.rail", lambda: divert([bg, bg + up + V(0, 500)]), "", ()),
            ("bulk.gate", lambda: divert([bg, P(bg.x, y), P(gate.x, y), gate]), "SHORT", ("A", "VDD")),
        ])


def hierarchy(project):
    with fixture(project) as top:
        second = schematic._instances(top, project)["pg1:x2:block"]
        second.trans = T(1, True, 500000, 500000)
        child = second.cell
        spec = schematic.child_project(project, child.name)
        route_inverter(child, spec)
        pin, = [p for _, _, p, label, _ in schematic.anchors(child, spec) if label == "port.Y"]
        # A new tap on the output is shared. The landing touches only x2.
        def tap(net):
            shapes(child).insert(pya.Path([pin, pin + V(10000, 0)], 1800))
            put(top, net, second.trans * B(pin + V(8000, -1000), pin + V(14000, 1000)))

        run(top, project, [
            ("hierarchy.same", lambda: tap("Y"), "", ()),
            ("hierarchy.x2", lambda: tap("MID"), "SHORT", ("MID", "Y")),
        ])


def binding(project):
    with fixture(project) as top:
        route_inverter(top, project)
        pin, = [p for _, _, p, label, _ in schematic.anchors(top, project) if label == "port.Y"]

        def extend():
            shapes(top).insert(pya.Path([pin, pin + V(5000, 0)], 1800))

        def mark(duplicate=False):
            inst = schematic._instances(top, project)["pg1:M2:0"]
            inst.set_property(93, "reviewed")
            if duplicate:
                inst.set_property(schematic._ID, "pg1:M7:0")

        run(top, project, [
            ("binding.valid", mark, "", ()),
            ("binding.duplicate", lambda: mark(True), "BINDING", ()),
            ("schematic.current", extend, "", ()),
            ("schematic.stale", extend, "STALE", ()),
        ])


def summary():
    return dict(cases=len(rows), expected_vetoes=sum(r["expect_veto"] for r in rows),
                vetoes=sum(r["veto"] for r in rows),
                accepted=sum(not r["veto"] for r in rows),
                false_accepts=sum(r["expect_veto"] and not r["veto"] for r in rows),
                false_rejects=sum(not r["expect_veto"] and r["veto"] for r in rows),
                changed_db_after_veto=sum(r["veto"] and r["before"] != r["after"] for r in rows),
                failed_checks=sum(bool(r.get("failures", True)) for r in rows))


with tempfile.TemporaryDirectory(prefix="guard-matrix-") as work:
    output = Path(os.environ.get("PENGUIN_RESULTS", work)) / "guard-matrix.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    complete = False
    try:
        bridges()
        cuts()
        boundaries()
        array()
        paths = examples.make(work)
        inv = schematic.read(paths["inv"])
        bulk(inv)
        hierarchy(schematic.read(paths["hierarchy"]))
        binding(inv)
        assert len(EXPECTED) == len(set(EXPECTED)) == 27 and len(rows) == 81
        assert Counter((r["name"], r["mode"]) for r in rows) == Counter(
            (case, mode) for case in EXPECTED for mode in MODES)
        assert Counter(r["mode"] for r in rows if r["expect_veto"]) == {
            "Enforce": 11, "Notify": 8, "Post Edit": 8}
        complete = True
    finally:
        counts = summary()
        output.write_text(json.dumps(dict(complete=complete, counts=counts, cases=rows), indent=2) + "\n")
        print("Guard matrix", counts, output, flush=True)
    assert not any(counts[k] for k in ("false_accepts", "false_rejects", "changed_db_after_veto", "failed_checks"))
