# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-layer shared-wire previews and independent commit checks."""
from types import SimpleNamespace

import pya
from penguin import editor, occurrences, ui, verify

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region


def via_route(child, layer, length):
    adds = child.base.via(P(2000, 2000))
    adds[layer] += R(B(0, 0, length, 4000))
    return adds


def preview(child, adds, expected):
    assert not child.base.check("A", adds)
    faults = occurrences.check(child, adds, True, "A")
    assert len(faults) == len(expected), faults
    for fault in faults:
        assert fault.rule == "SHORT" and fault.blocking and len(fault.nets) == 4
        assert (fault.layer, fault.box) in expected, (fault.layer, str(fault.box), fault.message)
        assert fault.message.startswith("Parent TOP/ROW[0]/UNIT[0] ↔ TOP/ROW[0]/UNIT[1]"), fault
    assert {(f.layer, f.box) for f in faults} == expected
    return faults


def check(pose, mixed=False, pitch=10000):
    window = pya.MainWindow.instance()
    cv = window.create_layout(editor.PROCESS.name, 1)
    layout = cv.layout()
    top, row, unit = [layout.create_cell(k) for k in ("TOP", "ROW", "UNIT")]
    top.insert(pya.CellInstArray(row.cell_index(), pose))
    if mixed:
        for index in range(4):
            mirror = bool(index % 2)
            step = T(0, mirror, 10000 * index, 4000 if mirror else 0)
            row.insert(pya.CellInstArray(unit.cell_index(), step))
    else:
        row.insert(pya.CellInstArray(unit.cell_index(), T(), pya.Vector(pitch, 0), pya.Vector(), 4, 1))
    cv.cell = top
    dock = ui.panel
    parent = dock.add_editor(window.current_view(), top)
    try:
        child = SimpleNamespace(top=unit, parent=parent, net="A", project=None, work=None,
                                base=editor.snapshot(unit, None))
        original = verify.revision(top)
        site = B(10000, 0, 13000, 4000) if pitch > 0 else B(0, 0, 3000, 4000)
        # No preview has run. The via is remote and the legal M1 wire
        # shares the M2 hull origin, but only the M2 copies join.
        raw = child.base.via(P(2000, 20000))
        raw["M1"] += R(B(0, 0, 8000, 4000))
        raw["M2"] += R(B(0, 0, 13000, 4000))
        parent.view.transaction("unrelated via")
        editor.put(unit, "A", raw)
        parent.view.commit()
        assert parent.guard.vetoed and parent.last_fault.layer == "M2"
        assert parent.last_fault.box == pose * site and "UNIT[0] ↔ TOP/ROW[0]/UNIT[1]" in parent.rejected
        assert verify.revision(top) == original
        # Retry before the dock consumes the previous veto.
        parent.view.transaction("immediate retry")
        editor.put(unit, "A", via_route(child, "M2", 8000))
        parent.view.commit()
        assert not parent.guard.vetoed and not parent.rejected and parent.last_fault is None
        dock.tick()
        assert not dock.focus
        window.cm_undo()
        assert verify.revision(top) == original
        for layer in ("M2", "M1"):
            adds = via_route(child, layer, 13000)
            fault, = preview(child, adds, {(layer, site)})
            assert verify.revision(top) == original and unit.is_empty()
            parent.view.transaction("via-connected short")
            editor.put(unit, "A", adds)
            parent.view.commit()
            assert parent.guard.vetoed and parent.last_fault.rule == fault.rule
            assert parent.last_fault == fault._replace(box=pose * site), (
                parent.last_fault.layer, str(parent.last_fault.box), parent.last_fault.message)
            assert parent.rejected == fault.message
            dock.tick()
            figure, = dock.focus
            assert figure.fault.box == pose * site, figure.fault.box
            location = dock.location(parent, fault._replace(box=pose * site))
            assert fault.message + location in dock.status.text, dock.status.text
            refusal = dock.status.text
            dock.tick()
            assert refusal == dock.status.text == dock.status.toolTip
            print("DISPLAY", refusal, flush=True)
            newer = "Verification complete" if layer == "M1" else None
            if newer:
                dock.say(newer)
            assert verify.revision(top) == original and unit.is_empty()

            legal = via_route(child, layer, 8000)
            preview(child, legal, set())
            parent.view.transaction("shorter via route")
            editor.put(unit, "A", legal)
            parent.view.commit()
            assert not parent.guard.vetoed and parent.last_fault is None
            dock.tick()
            assert not dock.focus and not parent.rejected
            def check_status():
                dock.tick()
                assert not dock.focus
                assert dock.status.text == dock.status.toolTip
                assert "Rejected" not in dock.status.text, dock.status.text
                if newer:
                    assert dock.status.text == newer, dock.status.text

            check_status()
            fresh = editor.snapshot(top, None)
            assert not fresh.report(True)
            for index in range(4):
                point = pose * P(pitch * index + 2000, 2000)
                for metal in ("M1", "M2"):
                    assert fresh.probe(metal, point) == {f"ROW[0]/UNIT[{index}]/A"}
            edited = verify.revision(top)
            window.cm_undo()
            assert verify.revision(top) == original and unit.is_empty()
            check_status()
            window.cm_redo()
            check_status()
            assert verify.revision(top) == edited and not editor.snapshot(top, None).report(True)
            window.cm_undo()
            assert verify.revision(top) == original
            print("PASS", pose, layer, str(fault.box), fault.message, flush=True)

        # Follow the same extracted component across the cut. The isolated
        # opposite-layer pad must be in this component, even though it
        # cannot supply the contact between callers.
        trial = editor._trial_layout(top)
        editor.put(trial.cell(unit.cell_index()), "A", via_route(child, "M2", 13000))
        state = editor.snapshot(trial.cell(top.cell_index()), None)
        report = [f for f in state.report() if f.rule == "SHORT"]
        points = state.short_wire_points(report)
        assert set(points) == {0} and set(points[0]) == {"M1", "M2"}
        assert all(len(group) == 4 for group in points[0].values())

        # Identical projected hull vertices and net names, but no cut at
        # the crossing. An unrelated via must not collapse these two shorts.
        separate = child.base.via(P(2000, 20000))
        for layer in ("M1", "M2"):
            separate[layer] += R(B(0, 0, 13000, 4000))
        preview(child, separate, {("M1", site), ("M2", site)})
        # The same contours with a real via through both form one component.
        joined = via_route(child, "M2", 13000)
        joined["M1"] += R(B(0, 0, 13000, 4000))
        preview(child, joined, {("M1", site)})
        assert verify.revision(top) == original
        print("PASS independent layers and connected control", pose, "mixed", mixed, flush=True)

        if pose == T():
            parent.view.transaction("Reject before switching tabs")
            editor.put(unit, "A", via_route(child, "M2", 13000))
            parent.view.commit()
            dock.tick()
            assert dock.focus and "M2 (11.5, 2) µm" in dock.status.text
            peer = window.create_layout(editor.PROCESS.name, 1)
            peer.cell = peer.layout().create_cell("OTHER")
            try:
                other = dock.add_editor(window.current_view(), peer.cell)
                dock.tick()
                assert not dock.focus and "Rejected" not in dock.status.text
                message = "Rejected · OTHER verification"
                dock.say(message, True)
                parent.view.transaction("Retry in background")
                editor.put(unit, "A", via_route(child, "M2", 8000))
                parent.view.commit()
                dock.tick()
                assert not parent.guard.vetoed and verify.revision(top) != original
                assert dock.ed is other and dock.status.text == dock.status.toolTip == message
            finally:
                window.close_current_view()
            dock.tick()
            assert dock.ed is parent and not dock.focus
            assert "Rejected" not in dock.status.text and dock.status.text == dock.status.toolTip
            print("PASS background retry and tab return", flush=True)
    finally:
        window.close_current_view()
        dock.tick()


check(T(3, True, 40000, 50000), pitch=-10000)
check(T())
for rotation, mirror in ((0, False), (2, False), (1, True), (3, False), (2, True)):
    check(T(rotation, mirror, 40000, 50000))
check(T(1, True, 40000, 50000), mixed=True)
