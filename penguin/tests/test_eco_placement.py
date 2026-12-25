# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise staged placement through Xschem ECO, Undo, stream reload and hierarchy."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import placement, schematic, ui

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrange
import channels
import examples

dock = ui.panel
place = dock.placement


def update(*, pair=False):
    dock.buttons["Update"].click()
    review = dock.eco
    assert review.dialog.isVisible() and review.changes, dock.status.text
    if pair:
        review.link.click()
        assert any(c.kind == "rename" for c in review.changes), review.hint.text
    review.all.click()
    review.button.click()
    assert not review.dialog.isVisible(), review.hint.text


def rows():
    dock.buttons["Place"].click()
    assert place.dialog.isVisible(), dock.status.text
    return {name: place.units.item(i).text.split()[0] for i, (_, name) in enumerate(place.rows)}


def position(names, x=100, y=100):
    rows()
    ed = dock.require()
    arrange.place(ed, [uid for uid, name in place.rows if name in names], x * 1000, y * 1000, 200000)
    shown = rows()
    assert all(shown[name] == "Placed" for name in names), shown


def state(ed):
    return {uid: (str(inst.trans), dict(inst.properties()))
            for uid, _, inst in placement.entries(ed.top, ed.project)}


def unready(cell):
    ed = dock.require()
    assert cell in {name for name, _ in placement.staged_units(ed.top, ed.project)}


def step(action):
    action()
    dock.tick()


def mirror(paths):
    source = Path(paths["mirror"])
    ed = dock.generate(source)
    position(["M1", "M2"])
    with ed.change("Designer metadata"):
        untouched = schematic._instances(ed.top, ed.project)["pg1:M2:0"]
        untouched.set_property(placement.STAGE, "designer data")
    before = state(ed)
    source.write_text(source.read_text().replace(" m=1 ", " m=2 ", 1))
    update()
    expected = {"M1[0]": "Placed", "M1[1]": "Staged", "M2": "Placed"}
    assert rows() == expected, rows()
    after = state(ed)
    assert all(after[key] == old for key, old in before.items())
    unready(ed.top.name)
    assert state(ed) == after
    step(dock.window.cm_undo)
    assert state(ed) == before and rows() == {"M1": "Placed", "M2": "Placed"}
    step(dock.window.cm_redo)
    assert state(ed) == after and rows() == expected
    # A native transform preserves the pending flag until explicit placement.
    ed.view.transaction("Move unplaced unit")
    inst = schematic._instances(ed.top, ed.project)["pg1:M1:1"]
    inst.trans = pya.Trans(0, 50000) * inst.trans
    ed.view.commit()
    dock.tick()
    assert state(ed) != after and rows() == expected
    unready(ed.top.name)
    step(dock.window.cm_undo)
    assert state(ed) == after

    # A paired rename preserves *both* states. Only the extra unit is new.
    source.write_text(source.read_text().replace("name=M1 ", "name=M3 ").replace(" m=2 ", " m=3 "))
    update(pair=True)
    expected = {"M3[0]": "Placed", "M3[1]": "Staged", "M3[2]": "Staged", "M2": "Placed"}
    assert rows() == expected, rows()
    current = state(ed)
    for i in range(2):
        assert current[f"pg1:M3:{i}"][0] == after[f"pg1:M1:{i}"][0]
    assert current["pg1:M2:0"] == before["pg1:M2:0"]
    for suffix in ("gds", "oas"):
        path = source.with_suffix("." + suffix)
        dock.save(path)
        cv = dock.window.load_layout(str(path), 1)
        dock.buttons["Attach"].click()
        ed = dock.require()
        assert ed.top == cv.cell and ed.project and state(ed) == current and rows() == expected, dock.status.text
        unready(ed.top.name)
    position(["M3[1]", "M3[2]"], y=260)
    final = state(ed)
    assert final["pg1:M2:0"] == before["pg1:M2:0"]
    assert all(s == "Placed" for s in rows().values())
    step(dock.window.cm_undo)
    assert state(ed) == current and rows() == expected
    step(dock.window.cm_redo)
    assert state(ed) == final and all(s == "Placed" for s in rows().values())
    print("ECO multiplicity, paired rename, metadata, placement, Undo/Redo and GDS/OASIS Attach PASS")


def hierarchy(paths):
    source = Path(paths["hierarchy"])
    local = source.with_name("LocalInv.sym")
    other = source.with_name("OtherInv.sym")
    lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
    for symbol in (local, other):
        symbol.write_bytes((lib / "INV_X1.sym").read_bytes())
        symbol.with_suffix(".sch").write_bytes(Path(paths["inv"]).read_bytes())
    source.write_text(source.read_text().replace("INV_X1.sym", str(local)))
    ed = dock.generate(source)
    assert rows() == {"x1": "Staged", "x2": "Staged"}
    position(["x1", "x2"])
    assert not list(placement.staged_units(ed.top, ed.project))
    # Both occurrences share one definition. Mark only its new unit.
    child = local.with_suffix(".sch")
    child.write_text(child.read_text().replace("3.4u l=1u m=1", "3.4u l=1u m=2"))
    update()
    assert rows() == {"x1": "Placed", "x2": "Placed"}
    pending = list(placement.staged_units(ed.top, ed.project))
    assert len(pending) == 1 and pending[0][0] == local.stem, pending
    unready(local.stem)
    dock.scope.currentText = local.stem
    dock.buttons["Edit cell"].click()
    assert rows() == {"M7": "Placed", "M2[0]": "Placed", "M2[1]": "Staged"}
    position(["M2[1]"], y=200)
    assert not list(placement.staged_units(ed.top, ed.project))
    step(dock.window.cm_undo)
    assert rows()["M2[1]"] == "Staged"
    dock.scope.currentText = ed.top.name
    dock.buttons["Edit cell"].click()
    assert dock.require() is ed
    channels.place_and_route(dock)
    assert not list(placement.staged_units(ed.top, ed.project))
    step(dock.window.cm_undo)
    unready(local.stem)
    step(dock.window.cm_redo)
    assert not list(placement.staged_units(ed.top, ed.project))

    # Keep placement on a replacement. Stage the new occurrence alone.
    ed = dock.generate(source)
    position(["x1"])
    before = state(ed)
    extra = examples._Sheet({})
    extra.number = 8
    extra.inverter(840, "x3", ["VDD", "A", "MID", "GND"])
    source.write_text(source.read_text().replace(str(local), str(other))
                      + "".join(extra.lines[1:]).replace("INV_X1.sym", str(other)))
    dock.buttons["Update"].click()
    review = dock.eco
    assert sorted(c.kind for c in review.changes) == ["add", "replace", "replace"]
    for i, change in enumerate(review.changes):
        review.items.item(i).setSelected(change.kind == "replace")
    review.button.click()
    assert review.dialog.isVisible() and ed.project.get("pending"), review.hint.text
    assert rows() == {"x1": "Placed", "x2": "Staged"}
    review.all.click()
    review.button.click()
    assert not review.dialog.isVisible() and not ed.project.get("pending"), review.hint.text
    assert rows() == {"x1": "Placed", "x2": "Staged", "x3": "Staged"}
    assert all(state(ed)[uid] == old for uid, old in before.items())
    assert {name for name, _ in placement.staged_units(ed.top, ed.project)} == {ed.top.name}
    print("ECO repeated child, parent routing guard, replacement and new occurrence PASS")


with tempfile.TemporaryDirectory() as tmp:
    dock.window.show()
    paths = examples.make(tmp)
    mirror(paths)
    hierarchy(paths)
