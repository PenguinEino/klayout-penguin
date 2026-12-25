# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared child contacts across a nested array, with a real parent commit guard."""
from types import SimpleNamespace

import pya
from penguin import editor, occurrences, verify
from penguin.tech import Violation

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region


def check(count, rotation, mirror):
    window = pya.MainWindow.instance()
    cv = window.create_layout(editor.PROCESS.name, 1)
    layout = cv.layout()
    root, row, cell = [layout.create_cell(k) for k in ("TOP", "ROW", "UNIT")]
    root.insert(pya.CellInstArray(row.cell_index(), T(rotation, mirror, 40000, 50000)))
    row.insert(pya.CellInstArray(cell.cell_index(), T(), pya.Vector(10000, 0), pya.Vector(), count, 1))
    cv.cell = root
    parent = editor.Editor(window.current_view(), root)
    try:
        child = SimpleNamespace(parent=parent, top=cell, project=None, net="A", work=None,
                                base=editor.snapshot(cell, None))
        original = verify.revision(root)
        candidate = {"M1": R(B(0, 0, 13000, 2000))}
        legal = {"M1": R(B(0, 0, 8000, 2000))}
        assert not child.base.check("A", candidate)
        for _ in range(2):
            faults = occurrences.check(child, candidate, True, "A")
            short = next(f for f in faults if f.rule == "SHORT")
            assert short.blocking and len(short.nets) == count
            names = [f"TOP/ROW[0]/UNIT[{i}]" for i in range(count)]
            assert all(name in short.message for name in names), short.message
            assert B(10000, 0, 13000, 2000).contains(short.box.center()), (count, str(short.box))
            assert short.message.startswith(f"Parent {names[0]} ↔ {names[1]}"), short.message
            assert cell.is_empty() and verify.revision(root) == original

        # The contact is above the anchors on a bent wire, and has zero
        # area when the end is flush with the next occurrence.
        for width in (13000, 10000):
            bent = R(B(0, 0, 2000, 10000)) + R(B(0, 8000, width, 10000))
            faults = occurrences.check(child, {"M1": bent}, True, "A")
            join = next(f for f in faults if f.rule == "SHORT")
            assert B(10000, 8000, min(width, 12000), 10000).contains(join.box.center()), join.box

        strips = candidate["M1"] + R(B(0, 20000, 13000, 22000))
        faults = occurrences.check(child, {"M1": strips}, True, "A")
        sites = sorted(f.box.center().y for f in faults if f.rule == "SHORT")
        assert sites == [1000, 21000], sites

        # Exercise commit independently of preview, then retry the legal edit.
        parent.view.transaction("shared short")
        editor.put(cell, "A", candidate)
        parent.view.commit()
        assert parent.guard.vetoed and cell.is_empty() and verify.revision(root) == original
        assert not occurrences.check(child, legal, True, "A")
        parent.view.transaction("shorter wire")
        editor.put(cell, "A", legal)
        parent.view.commit()
        fresh = editor.snapshot(root, None)
        assert not parent.guard.vetoed and not fresh.report(True)
        assert len(fresh.anchors) == count
        edited = verify.revision(root)
        window.cm_undo()
        assert verify.revision(root) == original and cell.is_empty()
        window.cm_redo()
        assert verify.revision(root) == edited and not editor.snapshot(root, None).report(True)
        print("PASS", count, rotation, mirror, str(short.box), short.message, flush=True)
    finally:
        parent.close()
        window.close_current_view()


def unordered():
    # The first two entries are disjoint. The third bridges them and is
    # mirrored in the first occurrence's frame.
    pose = pya.ICplxTrans(T(3, True, 80000, 40000))
    paths = [("a", pose), ("b", pose * T(20000, 0)), ("c", pose * T(2, True, 23000, 0))]
    fault = Violation("SHORT", "Short", "M1", pose * B(0, 0, 23000, 0))
    result = occurrences._localize(fault, paths, {"M1": R(B(0, 0, 13000, 2000))})
    assert result.message.startswith("Parent a ↔ c + b"), result.message
    assert B(10000, 0, 13000, 2000).contains(result.box.center()), result.box
    print("PASS nonadjacent mirrored pair", result.message, flush=True)


unordered()
for args in ((4, 1, True), (2, 0, False), (3, 3, False), (6, 2, True)):
    check(*args)
