# SPDX-License-Identifier: GPL-3.0-or-later
"""Redo and native edits of a finished circuit stay guarded while edits are held back."""
from pathlib import Path
import sys
import tempfile

import pya
from penguin import editor, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

panel = ui.panel
with tempfile.TemporaryDirectory() as folder:
    ed = panel.generate(examples.make(folder)["mirror"])
    channels.place_and_route(panel)
    assert not ed.issues and not ed.base.flightlines(), panel.status.text
    routed = verify.revision(ed.top)

    # Undo may return gates to pending. Redo of a cut that removes their
    # discharge path is still a forward edit under the current protection.
    panel.protected.checked = False
    ed.view.transaction("Cut the gate net")
    for layer, shapes in editor.layers(ed.top, editor.LAYERS):
        for shape in list(shapes.each()):
            # Via cuts carry no net. Remove them with the metal around them.
            if (editor.tag(shape, editor.NET) == "REF" or layer == "V1"
                    and ed.base.probe("M1", shape.bbox().center()) == {"REF"}):
                shape.delete()
    ed.view.commit()
    assert verify.revision(ed.top) != routed
    panel.window.cm_undo()
    panel.protected.checked = True
    assert verify.revision(ed.top) == routed
    panel.window.cm_redo()
    assert "Redo" in ed.rejected and "lost its discharge path" in ed.rejected, ed.rejected
    assert verify.revision(ed.top) == routed and panel.window.manager().has_redo()

    ports = {a.label: a.point for a in ed.base.anchors}
    out, ref = ports["port.OUT"], ports["port.REF"]
    metal = ed.top.shapes(ed.top.layout().layer(*editor.LAYERS["M1"]))
    ed.view.transaction("Short output to reference")
    metal.insert(pya.Box(out.x, out.y - 1000, ref.x, ref.y + 1000))
    ed.view.commit()
    assert "Short" in ed.rejected, ed.rejected
    assert verify.revision(ed.top) == routed
print("Redo of a cut and a native short stay refused PASS")
