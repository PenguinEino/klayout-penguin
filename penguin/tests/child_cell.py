# SPDX-License-Identifier: GPL-3.0-or-later
"""Open the cell of a test with Edit cell, from a parent that has it in several places.

A test class puts InChild in front of a class that draws in a top cell. Everything it does with the
mouse then happens in the child. The parent has the child turned, mirrored and one level deeper,
far enough apart that no copy is near another one.
"""
import hashlib
from pathlib import Path
import tempfile
from unittest import mock

import pya
from penguin import editor, schematic, ui

panel, T = ui.panel, pya.Trans
FAR = 1000000
# Placements in the top cell and, as "row/...", in a block that is turned itself.
POSES = {"x1": T(1, True, 0, 0), "x2": T(3, False, FAR, 0), "row/x3": T(2, False, 0, 0), "row/x4": T(0, True, FAR, 0)}
ROW = T(1, False, 0, 3 * FAR)


def sheet(folder, cell, blocks=()):
    """A project without devices. Its nets have the names of the wires in the layout."""
    path = Path(folder) / (cell + ".sch")
    path.write_text(cell)
    return dict(version=1, source=str(path), cell=cell, revision=hashlib.sha256(cell.encode()).hexdigest(),
                pdk=editor.PROCESS.name, spice="*", warnings=[], parameters={}, devices=[], ports=[],
                blocks=[dict(name=name, kind="subcircuit", project=project,
                             pins={p["net"]: p["net"] for p in project["ports"]}) for name, project in blocks])


def place(parent, name, cell, trans):
    inst = parent.insert(pya.CellInstArray(cell.cell_index(), trans))
    inst.set_property(schematic._ID, schematic._uid(name, "block"))
    return inst


def attach(view, cell, project, folder, poses=POSES):
    """Place the cell, attach the parent and enter the child at the first place. Returns its editor."""
    layout = cell.layout()
    project = project or sheet(folder, cell.name)
    root, row = layout.create_cell("PARENT"), None
    blocks, inner = [], []
    for name, trans in poses.items():
        deep, _, own = name.rpartition("/")
        if deep and row is None:
            row = layout.create_cell("ROW")
            place(root, "row", row, ROW)
        place(row if deep else root, own, cell, trans)
        (inner if deep else blocks).append((own, project))
    if row:
        blocks.append(("row", sheet(folder, "ROW", inner)))
    view.active_cellview().cell = root
    parent = panel.add_editor(view, root, sheet(folder, "PARENT", blocks))
    panel.scope.currentText = cell.name
    panel.buttons["Edit cell"].click()
    assert panel.ed.parent is parent and panel.ed.top == cell, panel.status.text
    return panel.ed


class InChild:
    """The mouse works in the child of a parent."""
    poses = POSES
    top_level = staticmethod(panel.add_editor)

    def _inside(self, method, *args, **kwargs):
        """Whatever attaches the cell of the test gets the editor of the child."""
        folder = tempfile.TemporaryDirectory(prefix="child-")
        self.addCleanup(folder.cleanup)

        def add_editor(view, cell, project=None):
            with mock.patch.object(panel, "add_editor", self.top_level):
                ed = attach(view, cell, project, folder.name, self.poses)
            self.parent = ed.parent
            return ed

        with mock.patch.object(panel, "add_editor", add_editor):
            return method(*args, **kwargs)

    def start(self, *args, **kwargs):
        return self._inside(super().start, *args, **kwargs)

    def attach(self):
        return self._inside(super().attach)

    def metal_in_parent(self, name, box, net="P", layer="M1"):
        """Metal of the parent, at this place of the child in one of its placements."""
        item = next(p for p in panel.context.items if p.path.endswith("/" + name))
        root = self.parent.top
        shape = root.shapes(root.layout().layer(*editor.LAYERS[layer])).insert(item.transform * box)
        shape.set_property(editor.NET, editor.PREFIX + net)
        self.parent.refresh()
        self.ed.refresh()
        pya.Application.instance().process_events()
