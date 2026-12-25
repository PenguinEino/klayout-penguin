# SPDX-License-Identifier: GPL-3.0-or-later
"""Change a real PCell through the native DB and via an approved schematic ECO."""
from pathlib import Path
import sys
import tempfile

from penguin import eco, schematic, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples


def device():
    inst = schematic._instances(ed.top, ed.project)["pg1:M7:0"]
    return next(i for i in inst.cell.each_inst() if i.cell.name.startswith("fet_p"))


def geometry(top):
    # The native undo manager can reorder cell instances. Compare the entire
    # design hierarchy with all shape and instance properties, ignoring order.
    layout = top.layout()
    cells = [top] + [layout.cell(i) for i in top.called_cells()]
    return {cell.name: (sorted(cell.properties().items()),
                        sorted((inst.cell.name, str(inst.cell_inst), sorted(inst.properties().items()))
                               for inst in cell.each_inst()),
                        sorted((layer, str(shape), sorted(shape.properties().items()))
                               for layer in layout.layer_indices() for shape in cell.shapes(layer).each()))
            for cell in cells}


dock = ui.panel
with tempfile.TemporaryDirectory() as folder:
    source = Path(examples.make(folder)["inv"])
    ed = dock.generate(source)
    start = geometry(ed.top)
    original = device().pcell_parameters_by_name()
    assert original["w"] == 10.2
    for mode in ("Enforce", "Notify", "Post Edit"):
        ed.mode = mode
        ed.rejected = ""
        ed.warned.clear()  # Only the first change of a device is refused.
        ed.view.transaction("Change PCell parameter outside schematic")
        device().change_pcell_parameters({"w": 13.6})
        assert device().pcell_parameters_by_name()["w"] == 13.6
        ed.view.commit()
        assert ed.rejected and not ed.view.is_transacting(), ed.rejected
        assert device().pcell_parameters_by_name() == original and geometry(ed.top) == start
        print(mode, "rollback", ed.rejected)
    ed.mode = "Enforce"
    source.write_text(source.read_text().replace("10.2u", "13.6u"))
    incoming = schematic.read(source)
    changes = eco.diff(ed.project, incoming)
    assert len(changes) == 1 and changes[0].kind == "parameters"
    dock.update(incoming, [changes[0].id])
    assert device().pcell_parameters_by_name()["w"] == 13.6
    dock.window.cm_undo()
    dock.tick()
    assert device().pcell_parameters_by_name() == original
    dock.window.cm_redo()
    dock.tick()
    assert device().pcell_parameters_by_name()["w"] == 13.6
    channels.place_and_route(dock)
    report = verify.run(ed.top, ed.project, folder)
    assert not report["drc_count"] and report["lvs_match"]
    print("PCell · approved dimension change via ECO, undo/redo, DRC 0, strict LVS match PASS")
