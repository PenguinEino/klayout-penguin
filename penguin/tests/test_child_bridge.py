# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic Xschem deliveries during shared-cell edits, using real TR-1um devices."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import schematic, ui

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples


def check(folder):
    dock = ui.panel
    dock.timer.stop()
    dock.window.show()
    root = dock.generate(examples.make(folder)["hierarchy"])
    root.bridge = link = schematic.Bridge(root.project)
    incoming = link._dir / "to-klayout"
    receipt = link._dir / "reading"
    panel = dock.placement
    group = ("x2/M2", "x2/M7")
    command = "M" + "\n".join(group)

    def annotate(ed, x):
        ed.view.transaction("Non-electrical annotation")
        ed.top.shapes(ed.top.layout().layer(999, 0)).insert(pya.Box(x, -90000, x + 4000, -86000))
        ed.view.commit()
        assert not ed.guard.vetoed, ed.rejected

    def select(ed, x):
        incoming.write_text(command)
        annotate(ed, x)
        assert incoming.exists()
        dock.tick()
        assert not incoming.exists() and receipt.read_text() == command
        assert panel.group == group and len(dock.focus) == 2

    annotate(root, -100000)
    select(root, -90000)
    dock.scope.currentText = schematic._instances(root.top, root.project)["pg1:x2:block"].cell.name
    dock.buttons["Edit cell"].click()
    child = dock.ed
    assert child.parent is root and not child.bridge and panel.selection() == [0, 1]
    dock.net.currentText = "A"
    assert "Child A → Parent MID" in dock.context.info.text, dock.context.info.text
    assert dock.context.current().path == "InverterChain/x2"
    dock.context.choice.currentIndex = next(i for i, item in enumerate(dock.context.items)
                                           if item.path == "InverterChain/x1")
    assert "Child A → Parent A" in dock.context.info.text
    incoming.write_text("C")
    dock.tick()
    assert not panel.selection()
    assert dock.context.markers
    root.protect = child.protect = False
    labels = child.top.shapes(child.top.layout().find_layer(*schematic._PIN))
    label, = [s for s in labels.each() if s.is_text() and s.text_string == "Y"]
    child.view.transaction("Remove child port")
    label.delete()
    child.view.commit()
    dock.call(dock.tick)
    assert child.dirty, dock.status.text
    incoming.write_text(command)
    dock.window.cm_undo()
    assert not incoming.exists() and receipt.read_text() == command, "stale child group survived Undo"
    dock.tick()
    assert not child.dirty and not panel.selection() and not dock.focus
    dock.window.cm_redo()
    dock.call(dock.tick)
    assert child.dirty
    incoming.write_text(command)
    dock.call(dock.tick)
    assert not incoming.exists() and not panel.selection()
    dock.window.cm_undo()
    select(child, -80000)
    assert panel.selection() == [0, 1]
    dock.call(panel.focus)
    message = (link._dir / "to-xschem").read_text()
    assert message.startswith("M") and sorted(message[1:].splitlines()) == list(group), message
    assert "Child A → Parent MID" in dock.context.info.text and dock.context.markers
    print("Legal annotations, dirty group suppression, fresh group after Undo and child Show PASS", flush=True)


assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
with tempfile.TemporaryDirectory() as folder:
    check(folder)
