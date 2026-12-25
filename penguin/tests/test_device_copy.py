# SPDX-License-Identifier: GPL-3.0-or-later
"""Private M1 trim on one of two placed devices sharing a PCell master."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import device_copy, eco, editor, schematic as sch, streams, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
import private_copy


dock = ui.panel
first, second = "pg1:M1:0", "pg1:M2:0"


def unit(uid=first):
    return sch._instances(ed.top, ed.project)[uid]


def state(cell):
    layout = cell.layout()
    return (cell.name, sorted(cell.properties().items()),
            sorted((str(inst.cell_inst), sorted(inst.properties().items())) for inst in cell.each_inst()),
            sorted((li, str(s), sorted(s.properties().items()))
                   for li in layout.layer_indices() for s in cell.shapes(li).each()))


def design():
    return sorted(state(c) for c in ed.top.layout().each_cell())


def refuse(reason, action, *args):
    before = design()
    try:
        action(*args)
    except ValueError as exc:
        assert reason in str(exc), exc
        assert design() == before and not ed.view.is_transacting()
        return
    raise AssertionError(f"Expected rejection: {reason}")


def metal(cell):
    return pya.Region(cell.begin_shapes_rec(cell.layout().find_layer(*sch._M1))).merged()


def chamfer(cell):
    # Remove a real 100 nm corner outside the M1 stem, keeping the contact
    # enclosed. The effective, flattened metal must change by the same area.
    shapes = cell.shapes(cell.layout().find_layer(*sch._M1))
    pad = next(s for s in shapes.each() if s.is_box() and s.box.contains(pya.Point()))
    b = pad.box
    d = round(0.1 / cell.layout().dbu)
    pad.delete()
    shapes.insert(pya.Polygon([pya.Point(b.left, b.bottom+d), pya.Point(b.left, b.top),
                               pya.Point(b.right, b.top), pya.Point(b.right, b.bottom),
                               pya.Point(b.left+d, b.bottom)]))
    return d*d//2


def reject_native(action):
    before = design()
    ed.rejected = ""
    ed.view.transaction("Damage copy")
    action()
    ed.view.commit()
    assert ed.rejected and design() == before, ed.rejected


with tempfile.TemporaryDirectory() as folder:
    paths = examples.make(folder)
    source = Path(paths["mirror"])
    ed = dock.generate(source)
    channels.place_and_route(dock)
    assert unit().cell_index == unit(second).cell_index
    initial = design()
    terminals = sch.anchors(ed.top, ed.project)
    transform = unit().cplx_trans
    sibling = unit(second).cell_inst
    props = unit(second).properties()
    master = unit(second).cell
    original = [state(master)] + [state(master.layout().cell(i)) for i in master.called_cells()]
    original_area = metal(ed.top).area()
    old_sidecar = Path(folder) / "before.json"
    sch.save(old_sidecar, ed.project, ed.top)

    dock.call(private_copy.make, ed, first)
    local = unit().cell
    assert local != master and local.is_leaf() and not local.is_library_cell() and not local.is_pcell_variant()
    assert unit().cplx_trans == transform and sch.anchors(ed.top, ed.project) == terminals
    origin = unit().property(device_copy.ORIGIN)
    assert master.name in origin and first in origin
    assert (metal(master) ^ metal(local)).is_empty()
    copied = design()
    refuse("differ from the sidecar", sch.load, old_sidecar, ed.top)
    dock.window.cm_undo()
    assert design() == initial
    dock.window.cm_redo()
    assert design() == copied

    ed.view.transaction("Trim one terminal")
    area = chamfer(unit().cell)
    ed.view.commit()
    assert not ed.rejected, ed.rejected
    assert original_area - metal(ed.top).area() == area == (metal(master) ^ metal(unit().cell)).area()
    assert unit(second).cell_inst == sibling and unit(second).properties() == props
    assert original == [state(master)] + [state(master.layout().cell(i)) for i in master.called_cells()]
    assert unit().cplx_trans == transform and sch.anchors(ed.top, ed.project) == terminals
    trimmed = design()
    dock.window.cm_undo()
    assert design() == copied
    dock.window.cm_redo()
    assert design() == trimmed
    reject_native(lambda: unit().delete_property(device_copy.ORIGIN))
    reject_native(lambda: unit().set_property(sch._ID, second))
    active = ed.top.layout().find_layer(*editor.LAYERS["AN"])
    reject_native(lambda: next(unit().cell.shapes(active).each()).delete())

    for ext in ("gds", "oas"):
        path = Path(folder) / ("edited." + ext)
        streams.export(ed, path)
        layout = pya.Layout()
        layout.read(str(path))
        top = layout.top_cell()
        project = sch.load(streams.sidecar(path), top)
        instances = sch._instances(top, project)
        assert instances[first].property(device_copy.ORIGIN) == origin
        assert instances[first].cplx_trans == transform and sch.anchors(top, project) == terminals
        assert (metal(instances[first].cell) ^ metal(unit().cell)).is_empty()
        assert (metal(instances[second].cell) ^ metal(master)).is_empty()
        assert not editor.snapshot(top, project).report(True)
    output = Path(os.environ.get("PENGUIN_RESULTS", folder)) / "device-copy"
    result = verify.run(top, project, output)
    assert result["drc_count"] == 0 and result["lvs_match"], result
    print("Trimmed mirror", result["directory"])
    # The name, saved origin, transform and every pin still look authentic.
    # Corrupt the active layer of the detached stream only.
    instances[first].cell.shapes(layout.find_layer(*editor.LAYERS["AN"])).clear()
    refuse("AN differs", sch.load, streams.sidecar(path), top)

    # An unrelated rename must preserve the edited device, including the trim.
    edited = state(unit().cell)
    text = source.read_text().replace("name=M2 ", "name=M9 ")
    source.write_text(text)
    incoming = sch.read(source)
    aliases = {(ed.top.name, "M2"): "M9"}
    changes = eco.diff(ed.project, incoming, aliases)
    assert [c.kind for c in changes] == ["rename"]
    dock.update(incoming, [changes[0].id], aliases)
    assert state(unit().cell) == edited and unit().property(device_copy.ORIGIN) == origin
    source.write_text(text.replace("6.8u", "8.0u", 1))
    incoming = sch.read(source)
    ids = [c.id for c in eco.diff(ed.project, incoming)]
    assert len(ids) == 1
    refuse("overwrite", ed.update, incoming, ids)
    source.write_text(text)
    refuse("latest", ed.update, incoming, ids)
    assert state(unit().cell) == edited

    # A reviewed rename of the copy changes ownership but never its geometry.
    source.write_text(text.replace("name=M1 ", "name=M8 "))
    incoming = sch.read(source)
    refuse("removal", ed.update, incoming, [c.id for c in eco.diff(ed.project, incoming)])
    aliases = {(ed.top.name, "M1"): "M8"}
    changes = eco.diff(ed.project, incoming, aliases)
    dock.update(incoming, [c.id for c in changes], aliases)
    assert state(unit("pg1:M8:0").cell) == edited
    assert "pg1:M8:0" in unit("pg1:M8:0").property(device_copy.ORIGIN)
    assert private_copy.make(ed, "pg1:M9:0") != edited[0]
    assert state(unit("pg1:M8:0").cell) == edited

print("Editable copy · private trim, identity, undo/redo, ECO, GDS/OAS, DRC 0, strict LVS PASS")
