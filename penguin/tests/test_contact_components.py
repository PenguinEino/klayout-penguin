# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent short components with overlapping or identical terminal spans."""
from pathlib import Path
import tempfile
from types import SimpleNamespace

import pya
from penguin import editor, occurrences, verify

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region


def fixture(pose, dy):
    layout = pya.Layout()
    top, row, unit = [layout.create_cell(name) for name in ("TOP", "ROW", "UNIT")]
    top.insert(pya.CellInstArray(row.cell_index(), pose))
    row.insert(pya.CellInstArray(unit.cell_index(), T(), pya.Vector(10000, dy), pya.Vector(), 4, 1))
    parent = SimpleNamespace(layout=layout, top=top, project=None, dirty=False, base=editor.snapshot(top, None))
    return SimpleNamespace(top=unit, parent=parent, project=None, base=editor.snapshot(unit, None),
                           net="A", work=None)


def shorts(child, region):
    adds = {"M1": region}
    assert not child.base.check("A", adds)
    return [f for f in occurrences.check(child, adds, True, "A") if f.rule == "SHORT"]


def diagonal(pose):
    child = fixture(pose, 10000)
    top = child.parent.top
    original = verify.revision(top)
    a = R(pya.Polygon([P(1000, -1000), P(-1000, 1000), P(12000, 14000), P(14000, 12000)]))
    b = a.moved(0, 7000)
    expected = [P(11500, 11500), P(11500, 18500)]
    for region, center in zip((a, b), expected):
        single, = shorts(child, region)
        assert single.box.center() == center
    for region in (a + b, b + a):
        faults = shorts(child, region)
        assert len(faults) == 2 and faults[0].nets == faults[1].nets
        sites = sorted([f.box.center() for f in faults], key=lambda pt: pt.y)
        assert sites == expected, [str(p) for p in sites]
        assert all("UNIT[0] ↔ TOP/ROW[0]/UNIT[1]" in f.message for f in faults)
    assert not shorts(child, a & R(B(-2000, -2000, 7500, 7500)))
    assert verify.revision(top) == original and child.top.is_empty()

    # Confirm the rejected geometry on a separate layout read from disk.
    editor.put(child.top, "A", {"M1": a + b})
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "negative.gds")
        top.layout().write(path)
        fresh = pya.Layout()
        fresh.read(path)
        faults = [f for f in editor.snapshot(fresh.cell("TOP"), None).report(True) if f.rule == "SHORT"]
        assert len(faults) == 2 and faults[0].box.overlaps(faults[1].box)
    print("PASS diagonal", pose, [str(p) for p in sites], flush=True)


def retained():
    pose = T(1, True, 40000, 50000)
    child = fixture(pose, 0)
    top = child.parent.top
    editor.put(top, "Z", {"M1": R(pose * B(34000, 20000, 36000, 26000))})
    child.parent.base = editor.snapshot(top, None)
    a, b = R(B(0, 0, 13000, 2000)), R(B(0, 18000, 6000, 21000))
    single, = shorts(child, b)
    faults = shorts(child, a + b)
    assert len(faults) == 2 and single in faults
    assert "UNIT[3] ·" in single.message and "↔" not in single.message
    assert B(3998, 19998, 4000, 20000).contains(single.box.center())
    print("PASS retained metal alongside joint contact", flush=True)


def coincident(pose):
    # Two separate rows of overlapping child wires. Route their ends to
    # opposite corners of one terminal box, taking one lead around the outside.
    child = fixture(pose, 0)
    top = child.parent.top
    strips = R(B(0, 0, 13000, 2000)) + R(B(0, 20000, 13000, 22000))
    editor.put(child.top, "A", {"M1": strips})
    metal = top.shapes(top.layout().layer(*editor.LAYERS["M1"]))
    anchors = editor.anchors(top, None)
    for route in (
        [(-10000, 30000), (-10000, 1000), (1000, 1000)],
        [(53000, -10000), (53000, 1000), (42000, 1000)],
        [(-10000, -10000), (-20000, -10000), (-20000, 40000), (1000, 40000), (1000, 21000)],
        [(53000, 30000), (53000, 21000), (42000, 21000)],
    ):
        points = [pose * P(*xy) for xy in route]
        metal.insert(pya.Path(points, 2000))
        anchors.append(editor.Anchor("ROW[0]/UNIT[0]/A", "M1", points[0], "terminal"))
    state = editor.Physical(top, anchors)
    faults = [f for f in state.report(True) if f.rule == "SHORT"]
    assert len(faults) == 2 and faults[0] == faults[1] and faults[0] is not faults[1]
    paths = list(occurrences._paths(top, child.top.cell_index(), set(child.top.caller_cells()),
                                    top.name, pya.ICplxTrans()))
    for order in (faults, faults[::-1]):
        pieces = state.short_wire_points(order)
        assert len(pieces) == 2
        for i, fault in enumerate(order):
            point = next(iter(pieces[i]["M1"]))
            result = occurrences._localize(fault, paths, {"M1": strips}, pieces[i])
            assert result.box.center() == P(11500, (pose.inverted() * point).y + 1000)
    print("PASS coincident reports", pose, str(faults[0].box), flush=True)


for rotation, mirror in ((1, True), (0, False), (3, False), (2, True)):
    diagonal(T(rotation, mirror, 40000, 50000))
retained()
coincident(T())
coincident(T(1, True, 40000, 50000))
