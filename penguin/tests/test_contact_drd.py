# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare normal MOS contact markers with the unmodified TR-1um DRC deck.

Run with QT_QPA_PLATFORM=offscreen ./penguin/run -nc -z -r "$PWD/penguin/tests/test_contact_drd.py".
Set PENGUIN_RESULTS to keep the GDS, report, logs and case map.
"""
from collections import Counter
import os
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch
import weakref

import pya
from penguin import reports
from penguin.physical import Physical
from penguin.tech import current

TECH = current()
RULES = {"CO.WM", "CO.SM", "CO.GG"}
B, R = pya.Box, pya.Region
PITCH = 100000


def markers(issues):
    return Counter((v.rule, v.box) for v in issues if v.rule in RULES)


def insert(cell, layer, shape):
    return cell.shapes(cell.layout().layer(*TECH.layers[layer])).insert(shape)


def fixture():
    ly = pya.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("CONTACTS")
    cases = {}

    def row(name, cuts, half=1500, gates=(0,), pmos=False, esd=False, rotation=0, mirror=False, side=3300):
        cell = ly.create_cell(name)
        i = len(cases)
        cases[i] = name
        t = pya.Trans(rotation, mirror, i * PITCH, 0)
        top.insert(pya.CellInstArray(cell.cell_index(), t))
        if pmos:
            insert(cell, "WN", B(-30000, -30000, 30000, 30000))
        if esd:
            insert(cell, "ESD", B(-20000, -20000, 20000, 20000))
        insert(cell, "AP" if pmos else "AN", B(min(gates)-side, -half, max(gates)+side, half))
        for x in gates:
            insert(cell, "GC", B(x-500, -half-2000, x+500, half+2000))
        for cut in cuts:
            insert(cell, "CO", cut)
            insert(cell, "M1", cut.enlarged(800))

    def contact(y, x=2000, width=1000):
        return B(x-500, y-500, x-500+width, y+500)

    row("normal", [contact(0, -2000), contact(0)])
    # Original test_physical MOS fixture. Both columns lack two row ends.
    row("oversized_active", [contact(0, -2000), contact(0)], half=3000, side=3000)
    row("no_contact", [], half=3000)
    row("esd_excluded", [contact(0)], half=3000, esd=True)
    for delta in (-1, 0, 1):
        suffix = str(delta+1)
        row("width"+suffix, [contact(0, width=1000+delta)], rotation=1)
        row("pitch"+suffix, [contact(-1000), contact(1000+delta)], half=2500, rotation=2)
        row("offset"+suffix, [contact(0, 2000+delta)], pmos=True, mirror=True)
        row("end"+suffix, [contact(0)], half=2300+delta, rotation=3)
    row("long_complete", [contact(y) for y in range(-9000, 9001, 2000)], half=10500)
    row("long_gap", [contact(y) for y in range(-9000, 9001, 2000) if y != -1000], half=10500)
    row("long_last", [contact(9000)], half=10500, pmos=True, rotation=1)
    row("shared_diffusion", [contact(y) for y in (-1000, 1000)], half=2500, gates=(0, 4000))
    row("shared_gap", [contact(-1000)], half=2500, gates=(0, 4000), mirror=True)
    row("unaligned", [contact(-1000), contact(1000, 2050)], half=2500)
    row("off_center", [contact(50)], half=2300, rotation=2)
    row("both_dimensions", [B(1500, -500, 2499, 501)])
    # The original hand-bound shared diffusion used a 2 µm gate gap.
    for name, gap in (("shared_far", 3000), ("shared_aligned", 2000)):
        positions = [gate + sign*gap for gate in (-5000, 5000) for sign in (-1, 1)]
        row(name, [contact(0, x) for x in positions], half=2000, gates=(-5000, 5000), side=5000)
    return ly, top, cases


def official(top, folder):
    gds, report = folder / "contacts.gds", folder / "contacts.lyrdb"
    top.write(str(gds))
    deck = Path(os.environ["PDK_ROOT"]) / TECH.name / TECH.drc_deck
    env = os.environ.copy()
    env.pop("DYLD_LIBRARY_PATH", None)
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("KLAYOUT_PYTHONPATH", None)
    with (folder / "drc.log").open("wb") as out:
        subprocess.run(["klayout", "-b", "-r", str(deck), "-rd", f"input={gds}",
                        "-rd", f"report={report}", "-rd", f"top_cell={top.name}"],
                       cwd=folder, env=env, stdout=out, stderr=subprocess.STDOUT, timeout=60, check=True)
    db = pya.ReportDatabase("DRC")
    db.load(str(report))
    result = Counter()
    for item in db.each_item():
        rule = db.category_by_id(item.category_id()).name().partition(":")[0]
        if rule not in RULES:
            continue
        assert db.cell_by_id(item.cell_id()).name() == top.name
        box = B()
        for value in item.each_value():
            for geom in reports._geometry(value):
                obj = geom.to_itype(top.layout().dbu)
                box += obj if isinstance(obj, B) else obj.bbox()
        assert not box.empty()
        result[rule, box] += 1
    return result


def check_updates(top, intact, expected):
    """Remove and restore each cut in a transformed child, one at a time."""
    count = 0
    for inst in top.each_inst():
        shapes = inst.cell.shapes(top.layout().find_layer(*TECH.layers["CO"]))
        for box in [s.bbox() for s in shapes.each()]:
            next(s for s in shapes.each() if s.bbox() == box).delete()
            missing = Physical(top, [])
            remaining = markers(missing.report(True))
            proposed = {"CO": R(inst.trans * box)}
            added = markers(missing.check("D", proposed))
            assert added == expected - remaining, (inst.cell.name, box, added, expected - remaining)
            # The stock editor checks removals using a snapshot. Also
            # compare the same local context for subtraction and restoration.
            removed = markers(missing.violations_since(intact))
            assert removed == remaining - expected, (inst.cell.name, box, removed, remaining - expected)
            for state, subtract, prior, target in ((intact, True, expected, remaining),
                                                    (missing, False, remaining, expected)):
                before = state._drc_context(proposed)
                cut = proposed["CO"]
                after = dict(before)
                after["CO"] = before["CO"] - cut if subtract else (before["CO"] + cut).merged()
                old = markers(state.process.drc(before, proposed))
                new = markers(state.process.drc(after, proposed))
                assert (new - old, old - new) == (target - prior, prior - target), (inst.cell.name, box)
            shapes.insert(box)
            count += 1
    assert markers(Physical(top, []).report(True)) == expected
    print("Hierarchical removals and restorations", count)


def check_masks(top, intact):
    # Masks are previewed around the drawing (#184). The local difference
    # must be the difference of the full reports, also for the whole MOS.
    for name, layer in (("long_last", "ESD"), ("oversized_active", "WN")):
        inst = next(i for i in top.each_inst() if i.cell.name == name)
        changes = {layer: R(inst.bbox().enlarged(1000))}
        before = intact._drc_context(changes)
        after = dict(before)
        after[layer] = (before[layer] + changes[layer]).merged()
        baseline = markers(intact.report(True))
        old = markers(intact.process.drc(before, changes))
        new = markers(intact.process.drc(after, changes))
        gone = old - new
        assert gone and not new - old
        shape = insert(top, layer, changes[layer].bbox())
        current = Physical(top, [])
        assert markers(current.report(True)) == baseline - gone
        assert markers(intact.violations_since(current)) == gone
        shape.delete()
        assert markers(Physical(top, []).report(True)) == baseline


def check_reuse(top, intact, expected):
    # Other process rules still see the new metal. Old MOS violations
    # remain visible without counting them as new violations.
    thin = insert(top, "M1", B(-70000, 0, -68000, 1000))
    before = Physical(top, [])
    with patch.object(before.process, "_mos_contacts", wraps=before.process._mos_contacts) as check:
        faults = before.violations_since(intact)
        assert not check.called
    assert not markers(faults) and any(v.rule == "M1.W1" for v in faults)
    assert markers(before.report(True)) == expected
    assert markers(Physical(top, []).report(True)) == expected
    thin.delete()

    for layer in ("CO", "GC", "AN", "AP", "WN", "ESD", "GR"):
        # Full extraction still runs. Every input must force MOS recomputation
        # even where this particular change doesn't alter the output.
        box = B(96500, -4000, 103500, 4000)
        if layer == "AN":
            box = B(97000, -4000, 103000, -3000)
        shape = insert(top, layer, box)
        actual = Physical(top, [])
        with patch.object(actual.process, "_mos_contacts", wraps=actual.process._mos_contacts) as check:
            actual.violations_since(intact)
            assert check.call_count == 1, layer
        reference = Physical(top, [])
        assert markers(actual.report(True)) == markers(reference.report(True)), layer
        shape.delete()

    # A successor must neither retain its parent nor alias its mutable
    # public markers. Also exercise a clean (empty) cached result.
    import gc
    old = Physical(top, [])
    old_ref = weakref.ref(old.process)
    v = next(v for v in old.report(True) if v.rule in RULES)
    v.box.move(1, 2)
    successor = Physical(top, [])
    successor.violations_since(old)
    assert markers(successor.report(True)) == expected
    del old
    gc.collect()
    assert old_ref() is None
    cell = top.layout().cell("normal")
    clean = Physical(cell, [])
    assert not markers(clean.report(True))
    next_clean = Physical(cell, [])
    with patch.object(next_clean.process, "_mos_contacts", wraps=next_clean.process._mos_contacts) as check:
        next_clean.violations_since(clean)
        assert not check.called
    assert not markers(next_clean.report(True))


with tempfile.TemporaryDirectory(prefix="mos-cuts-") as work:
    directory = Path(os.environ.get("PENGUIN_RESULTS", work)).resolve() / "contacts"
    directory.mkdir(parents=True, exist_ok=True)
    layout, top, cases = fixture()
    expected = official(top, directory)
    intact = Physical(top, [])
    actual = markers(intact.report(True))
    with (directory / "cases.txt").open("w") as f:
        for index, name in cases.items():
            found = sorted((code, str(box)) for code, box in expected.elements()
                           if round(box.center().x / PITCH) == index)
            print(index, name, found, file=f)
    print("Official MOS contact markers", len(cases), sum(expected.values()), directory, flush=True)
    assert {rule for rule, box in expected} == RULES
    assert expected == actual, (expected - actual, actual - expected)
    check_updates(top, intact, expected)
    check_masks(top, intact)
    check_reuse(top, intact, expected)
    print("TR-1um MOS contact DRD PASS")
