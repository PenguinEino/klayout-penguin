# SPDX-License-Identifier: GPL-3.0-or-later
"""Parent-context checks on real TR-1um child geometry. Run with penguin/run -nc -z -r."""
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import time

import pya
from penguin import editor, occurrences, schematic, ui, verify

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import draw
import examples

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region


def check(folder):
    dock = ui.panel
    parent = dock.generate(examples.make(folder)["hierarchy"])
    master = schematic._instances(parent.top, parent.project)["pg1:x2:block"]
    master.trans = T(1, True, 500000, 500000)
    trans = master.trans
    parent.refresh()
    before = verify.revision(parent.top)
    a, b = P(40000, 0), P(50000, 3000)
    draw.box(parent, "Y", "M1", trans * a, trans * b)
    original = verify.revision(parent.top)
    dock.scope.currentText = master.cell.name
    dock.buttons["Edit cell"].click()
    child = dock.ed
    assert child.parent is parent
    metal = {"M1": R(B(a, b))}
    route = {"M1": draw.path([P(35000, 1500), P(45000, 1500)], 1800)}
    via = child.base.via(P(45000, 1500))
    polygon = {"M1": R(pya.Polygon([a, P(50000, 0), P(50000, 7000), P(47000, 7000),
                                    P(47000, 3000), P(40000, 3000)]))}
    for adds in (metal, route, via, polygon):
        assert not child.base.check("A", adds)
        faults = occurrences.check(child, adds, True, "A")
        short = next(f for f in faults if f.rule == "SHORT")
        assert short.nets == ("MID", "Y"), short
        assert parent.top.name + "/x2" in short.message, short
        assert B(a, b).enlarged(1).contains(short.box.center()), (short, str(short.box))
        assert not occurrences.check(child, adds, True, net="Y")
    near = {"M1": R(B(40000, 4000, 50000, 7000))}
    assert not occurrences.check(child, near, False, "A")
    spacing = next(v for v in occurrences.check(child, near, True, "A") if v.rule == "M1.S1")
    assert spacing.box.bottom == 3000 and spacing.box.top == 4000, spacing
    assert not occurrences.check(child, {"M1": R(B(40000, 4400, 50000, 7400))}, True, "A")
    assert verify.revision(parent.top) == original
    dock.window.cm_undo()
    assert verify.revision(parent.top) == before
    parent.refresh()
    child.refresh()
    assert not occurrences.check(child, metal, True, "A")
    dock.window.cm_redo()
    assert verify.revision(parent.top) == original
    parent.refresh()
    child.refresh()
    elapsed = []
    for _ in range(30):
        start = time.perf_counter()
        assert any(f.rule == "SHORT" for f in occurrences.check(child, route, True, "A"))
        elapsed.append((time.perf_counter() - start) * 1000)
    print(f"Mirrored child, via, spacing and undo/redo PASS (parent check only p95 {sorted(elapsed)[28]:.2f} ms)")

    center = P(95000, 95000)
    child.refresh()
    saved = verify.revision(parent.top)

    class Veto(pya.EditorCheck):
        def validate(self, description):
            self.called = True
            return False

    veto = Veto()
    veto.called = False
    veto.watch(parent.top.layout())
    try:
        draw.via(child, "A", "M2", center)
    except ValueError as exc:
        assert veto.called and "rejected" in str(exc), exc
    else:
        raise AssertionError("Vetoed child edit accepted")
    finally:
        veto.detach()
    assert verify.revision(parent.top) == saved
    draw.via(child, "A", "M2", center)
    assert editor.snapshot(parent.top, parent.project).probe("V1", trans * center) == {"MID"}
    dock.window.cm_undo()
    assert verify.revision(parent.top) == saved
    print("Child via commit, veto and undo PASS")


def nested_array():
    layout = pya.Layout()
    root, row, cell = (layout.create_cell(name) for name in ("ROOT", "ROW", "UNIT"))
    root.insert(pya.CellInstArray(row.cell_index(), T(1, True, 0, 50000)))
    row.insert(pya.CellInstArray(cell.cell_index(), T(), pya.Vector(10000, 0), pya.Vector(), 2, 1))
    parent = SimpleNamespace(top=root, project=None, base=editor.snapshot(root, None), dirty=False)
    child = SimpleNamespace(top=cell, project=None, parent=parent,
                            base=editor.snapshot(cell, None))
    # Each copy is clear against the old parent. Only the two new shapes touch.
    assert not occurrences.check(child, {"M1": R(B(0, 0, 8000, 2000))}, True, "A")
    faults = occurrences.check(child, {"M1": R(B(0, 0, 11000, 2000))}, True, "A")
    short = next(f for f in faults if f.rule == "SHORT")
    assert short.nets == ("ROW[0]/UNIT[0]/A", "ROW[0]/UNIT[1]/A"), short
    assert "ROOT/ROW[0]/UNIT[" in short.message
    assert cell.is_empty()
    root.clear_insts()
    try:
        occurrences.check(child, {"M1": R(B(0, 0, 8000, 2000))}, True, "A")
    except ValueError as exc:
        assert "ROOT" in str(exc) and "UNIT" in str(exc), exc
    else:
        raise AssertionError("Missing occurrence accepted")
    print("Simultaneous additions in nested array PASS")


def repeated_anchors():
    """A shared definition keeps separate net names, coordinates and duplicate tags in every copy."""
    layout = pya.Layout()
    root, row, cell = (layout.create_cell(name) for name in ("ROOT", "ROW", "UNIT"))
    poses = (T(1, True, 0, 50000), T(3, False, 90000, 0))
    for pose in poses:
        root.insert(pya.CellInstArray(row.cell_index(), pose))
    row.insert(pya.CellInstArray(cell.cell_index(), T(), pya.Vector(10000, 0), pya.Vector(), 2, 1))
    for _ in range(2):
        editor.put(cell, "A", {"M1": R(B(0, 0, 5000, 2000))})
    expected = [(f"ROW[{i}]/UNIT[{j}]/A", pose * P(j * 10000, 0))
                for i, pose in enumerate(poses) for j in range(2) for _ in range(2)]
    assert [(a.net, a.point) for a in editor.anchors(root, None)] == expected
    # The next extraction has to see changes made inside the shared definition.
    editor.put(cell, "B", {"M1": R(B(0, 4000, 5000, 6000))})
    added = [(a.net, a.point) for a in editor.anchors(root, None) if a.net.endswith("/B")]
    assert added == [(f"ROW[{i}]/UNIT[{j}]/B", pose * P(j * 10000, 4000))
                     for i, pose in enumerate(poses) for j in range(2)]
    print("Array anchors · names, reflections, repeated tags and a fresh extraction PASS")


with tempfile.TemporaryDirectory() as folder:
    check(folder)
nested_array()
repeated_anchors()
