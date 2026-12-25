# SPDX-License-Identifier: GPL-3.0-or-later
"""An edit legal in a definition can still short one transformed occurrence."""
from pathlib import Path
import sys
import tempfile

import pya
from penguin import ui, editor, schematic, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
import examples


def check():
    dock = ui.panel
    with tempfile.TemporaryDirectory() as folder:
        parent = dock.generate(examples.make(folder)["hierarchy"])
        master = list(parent.top.each_inst())[1]
        a, b = pya.Point(40000, 0), pya.Point(50000, 3000)
        lo, hi = master.trans * a, master.trans * b
        draw.box(parent, "Y", "M1", lo, hi)
        original = verify.revision(parent.top)
        dock.scope.currentText = master.cell.name
        dock.buttons["Edit cell"].click()
        child = dock.ed
        assert child.parent is parent
        dock.buttons["Attach"].click()
        assert "top cell" in dock.status.text and dock.ed is child and parent in dock.editors
        assert verify.revision(parent.top) == original
        try:
            draw.box(child, "A", "M1", a, b)
        except ValueError as exc:
            assert "Short" in str(exc) and "MID" in str(exc) and "Y" in str(exc), exc
        else:
            raise AssertionError("Missed short in second instance")
        assert verify.revision(parent.top) == original
        # Child Y maps to parent Y for the second occurrence and MID for the first.
        draw.box(child, "Y", "M1", a, b)
        fresh = editor.snapshot(parent.top, parent.project)
        assert fresh.probe("M1", lo) == {"Y"}
        assert fresh.probe("M1", next(parent.top.each_inst()).trans * a) == {"MID"}
        dock.window.cm_undo()
        assert verify.revision(parent.top) == original
        dock.window.cm_redo()
        dock.scope.currentText = parent.top.name
        dock.buttons["Edit cell"].click()
        assert dock.ed is parent, dock.status.text
        assert not [v for v in parent.issues if v.blocking]
        print("Shared child parent guard, legal control, undo and redo PASS")

        # A child definition can change between two polls of the parent
        # bridge. A message for the broken child must not survive Undo.
        edited = verify.revision(parent.top)
        parent.bridge = schematic.Bridge(parent.project)
        incoming = parent.bridge._dir / "to-klayout"
        parent.protect = False
        labels = master.cell.shapes(parent.top.layout().find_layer(*schematic._PIN))
        label, = [s for s in labels.each() if s.is_text() and s.text_string == "Y"]
        parent.view.transaction("Remove shared child label")
        label.delete()
        parent.view.commit()
        incoming.write_text("NY")
        dock.window.cm_undo()
        assert not incoming.exists() and verify.revision(parent.top) == edited
        dock.tick()
        incoming.write_text("NY")
        dock.tick()
        assert not incoming.exists() and dock.net.currentText == "Y" and dock.lines
        print("Shared child stale probe discarded and fresh parent probe accepted PASS")


check()
