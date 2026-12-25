# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only occurrence context for the dock and native child drawings."""
from itertools import combinations
from typing import NamedTuple

from . import editor, occurrences, schematic
from .tech import pya


class Placement(NamedTuple):
    path: str
    transform: object
    indices: tuple
    blocks: tuple

    def parent_net(self, name):
        for block in reversed(self.blocks):
            if not block:
                return "unbound"
            name = schematic._parent_net(block, name)
        return name


def placements(ed):
    target = ed.top.cell_index()
    callers = set(ed.top.caller_cells())

    def visit(cell, spec, placement):
        if cell.cell_index() == target:
            yield placement
            return
        blocks = {b["name"]: b for b in spec.get("blocks", [])}
        for i, (inst, label, step) in enumerate(occurrences.steps(cell)):
            if inst.cell_index != target and inst.cell_index not in callers:
                continue
            block = blocks.get(schematic.instance_name(inst))
            if block and block["project"]["cell"] != inst.cell.name:
                block = None
            child = Placement(placement.path + "/" + label, placement.transform * step,
                              placement.indices + (i,), placement.blocks + (block,))
            yield from visit(inst.cell, block["project"] if block else {}, child)

    root = ed.parent.top
    yield from visit(root, ed.parent.project, Placement(root.name, pya.ICplxTrans(), (), ()))


def backdrop(root, placement):
    """Descend only the chosen path. Keep siblings even at identical poses."""
    layers = [root.layout().find_layer(*editor.LAYERS[k]) for k in editor.ROUTING]

    def visit(cell, trans, indices):
        for layer in layers:
            if layer is None:
                continue
            shapes = cell.shapes(layer) if indices else cell.begin_shapes_rec(layer)
            for poly in pya.Region(shapes).each():
                yield poly.transformed(trans)
        if indices:
            for i, (inst, _, step) in enumerate(occurrences.steps(cell)):
                if i != indices[0]:
                    yield from visit(inst.cell, trans * step, ())
                elif len(indices) > 1:
                    yield from visit(inst.cell, trans * step, indices[1:])

    yield from visit(root, placement.transform.inverted(), placement.indices)


class Context:
    def __init__(self, dock):
        self.dock = dock
        self.markers = []
        self.choice = pya.QComboBox()
        self.info = pya.QLabel()
        self.info.wordWrap = True
        self.clear()
        self.choice.currentIndexChanged += self.draw
        dock.net.currentTextChanged += self.describe

    def clear(self):
        self.dock.clear(self.markers)
        self.items = []
        self.choice.clear()
        self.choice.hide()
        self.info.hide()

    def refresh(self, ed):
        # Native Descend already supplies its own cellview context.
        if not ed.parent or not ed.project or ed.view.active_cellview().context_path:
            self.clear()
            return
        selected = self.current()
        self.clear()
        items = list(placements(ed))
        for item in items:
            pose = item.transform
            self.choice.addItem(f"{item.path} · {'Mirror · ' if pose.is_mirror() else ''}{pose.angle:g}°")
        if selected:
            for i, item in enumerate(items):
                if item.path == selected.path:
                    self.choice.currentIndex = i
                    break
        self.items = items
        self.choice.show()
        self.info.show()
        self.draw()

    def select_occurrence(self, prefix):
        path = self.dock.ed.parent.top.name + "/" + prefix
        for index, item in enumerate(self.items):
            if item.path == path:
                self.choice.currentIndex = index
                return

    def current(self):
        i = self.choice.currentIndex
        return self.items[i] if 0 <= i < len(self.items) else None

    def describe(self, *_):
        item = self.current()
        if item:
            net = self.dock.net.currentText
            self.info.text = (f"Shared ×{len(self.items)} · Xschem {item.path}\n"
                              f"Child {net} → Parent {item.parent_net(net)}")
        else:
            self.info.text = "No parent placement"

    def draw(self, *_):
        self.dock.clear(self.markers)
        self.describe()
        item = self.current()
        if item:
            for poly in backdrop(self.dock.ed.parent.top, item):
                self.dock.mark(self.markers, poly, 0x747E8A, 1)


class Chooser:
    """The small window of Edit cell: which cell of the design, and at which of its places."""
    def __init__(self, panel):
        self.panel = panel
        self.dialog = pya.QDialog(panel.window)
        self.dialog.windowTitle = "Edit cell"
        self.dialog.setMinimumWidth(360)
        col = pya.QVBoxLayout(self.dialog)
        row = pya.QHBoxLayout()
        row.addWidget(panel.scope, 1)
        self.button = pya.QPushButton("Edit cell")
        self.button.default = True
        self.button.clicked += lambda *_: panel.call(self.switch)
        row.addWidget(self.button)
        col.addLayout(row)
        col.addWidget(panel.context.choice)
        col.addWidget(panel.context.info)
        panel.buttons["Edit cell"] = self.button

    def open(self):
        self.dialog.show()
        self.dialog.raise_()
        self.panel.scope.setFocus()

    def switch(self):
        self.panel.switch_cell()
        self.dialog.hide()


class Native(NamedTuple):
    """Drawing context only. The attached root retains its transaction guard."""
    parent: object
    top: object
    pose: object

    def _joint(self, fault, area, previous, paths):
        # An untagged crossing can be reported at either retained pad.
        # Require both new pieces to reach distinct owners of this short.
        added = area - occurrences.retained_metal(previous, self.top.name, fault.layer)
        pieces = []
        for name, pose in paths:
            for poly in added.transformed(pose).each_merged():
                piece = pya.Region(poly)
                owners = set()
                for _, _, nets in previous._touches(fault.layer, piece):
                    owners.update(nets)
                if len(owners) == 1 and owners.intersection(fault.nets):
                    pieces.append((name, pose, piece, owners))
        for (name, pose, left, a), (peer, step, right, b) in combinations(pieces, 2):
            if name == peer or a == b or not left.bbox().touches(right.bbox()):
                continue
            if (left + right).interacting(pya.Region(fault.box.enlarged(1))).is_empty():
                continue
            site = previous._contact_box(left, right)
            if site is not None:
                # Descending the second caller must leave the actual joint
                # in place. For another caller project the first leg there.
                frame = step if self.pose == step else pose
                return fault._replace(message=f"Parent {name} ↔ {peer} · {fault.message}",
                                      box=self.pose * (frame.inverted() * site))

    def display(self, fault, areas, previous, current):
        paths = [(p.path, p.transform) for p in placements(self)]
        # A tagged via route may join the other caller on a different
        # layer from the first terminal in the rejection. Keep the exact
        # extracted component, even when several reports share net names.
        if fault.rule == "SHORT" and current is not None:
            anchors = current.short_wire_points([fault]).get(0)
            if anchors:
                pieces = list(occurrences._pieces(paths, areas, anchors))
                active = self.pose if self.parent.view.active_cellview().context_path else None
                joint = occurrences._joint_contact(fault, pieces, active=active)
                if joint:
                    return self._project(joint)
        if fault.rule == "SHORT" and fault.layer in areas and len(paths) > 1:
            joint = self._joint(fault, areas[fault.layer], previous, paths)
            if joint:
                return joint
        local = occurrences._localize(fault, paths, areas, retained=(previous, self.top.name))
        return local if local.box.empty() else self._project(local)

    def _project(self, local):
        return local._replace(box=self.pose * local.box,
                              edges=tuple(self.pose * edge for edge in local.edges))

    def preview(self, layer, shape):
        from .move_parent import ParentTrial
        self.parent.fresh()
        layout = editor._trial_layout(self.parent.top)
        trial = ParentTrial(self, layout)
        # A native drawing carries no dock net. Extract the actual untagged
        # geometry, including contacts supplied only by the parent.
        trial.child.shapes(layout.layer(*editor.LAYERS[layer])).insert(shape)
        areas = {layer: pya.Region(shape.polygon)}
        current, previous, faults = trial.review()
        return [self.display(f, areas, previous, current) for f in faults]

    def rejected(self, fault, current):
        contact = self.parent.guard.child_contact
        if contact and contact.cell_index == self.top.cell_index():
            # The guard has already located this tagged join in root DBU.
            # Keep it there for the second caller. Otherwise project the
            # first leg into the current definition or Descend context.
            if self.parent.view.active_cellview().context_path and self.pose == contact.peer:
                return fault
            return self._project(contact.local)

        # Called before rollback. Compare against the guard's retained
        # before-state, independently of any hover or snap candidate.
        changes = {}
        for layer in editor.ROUTING:
            index = self.top.layout().find_layer(*editor.LAYERS[layer])
            if index is None:
                continue
            before = occurrences.retained_metal(self.parent.base, self.top.name, layer)
            delta = before ^ pya.Region(self.top.shapes(index))
            if not delta.is_empty():
                changes[layer] = delta
        if changes:
            return self.display(fault, changes, self.parent.base, current)


def native(root, *, definition=False):
    from . import device_copy
    if not root.project or root.parent:
        return None
    cv = root.view.active_cellview()
    if not cv.is_valid() or cv.layout() != root.top.layout():
        return None
    cell = cv.cell
    if not cell or cell == root.top or root.top.cell_index() not in cell.caller_cells():
        return None
    if (definition or cv.context_path) and schematic.child_project(root.project, cell.name):
        return Native(root, cell, cv.context_trans())
    for parent in cell.each_parent_inst():
        inst = parent.child_inst()
        if parent.parent_cell_index() == root.top.cell_index() and inst.property(device_copy.ORIGIN):
            return Native(root, cell, cv.context_trans())
