# SPDX-License-Identifier: GPL-3.0-or-later
"""Grid-exact, transactional placement of bound devices and child instances."""
from . import device_copy, device_guard, eco, editor, occurrences, pick_up, schematic, wording
from .staging import STAGE, staged
from .tech import pya

SWAP = "Swap"


def staged_units(top, project):
    """Visit only bound units, once per schematic definition even if shared."""
    for name, spec in eco._cells(project).items():
        cell = top if name == project["cell"] else top.layout().cell(name)
        for inst in schematic._instances(cell, spec).values():
            if staged(inst):
                yield name, inst


def entries(top, project):
    """Keep bindings separate from human-readable labels including multiplicity."""
    labels = {uid: label for uid, _, label in schematic._devices(project)}
    for uid, inst in schematic._instances(top, project).items():
        yield uid, labels.get(uid, schematic.instance_name(inst)), inst


def _swapped(selected, grid):
    """Exchange position and orientation. Different masters exchange their centers."""
    if len(selected) != 2 or any(staged(inst) for inst in selected):
        raise ValueError(wording.pick("置いた素子を 2 つ選んでください", "Select two placed units"))
    a, b = selected
    if a.cell_index == b.cell_index:
        return [b.trans, a.trans]
    result = []
    for inst, other in ((a, b), (b, a)):
        pose = pya.Trans(other.trans.rot, 0, 0)
        shift = other.bbox().center() - (pose * inst.cell.bbox()).center()
        result.append(pya.Trans(*(round(v / grid) * grid for v in (shift.x, shift.y))) * pose)
    return result


def _possible_overlap(ed, poses):
    """Project candidate bounds at each use of the edited definition."""
    moved, fixed = pya.Region(), pya.Region()
    callers = set(ed.top.caller_cells()) if ed.parent else set()

    def visit(cell, trans):
        for inst in cell.each_inst():
            if not schematic.instance_name(inst):
                continue
            if cell == ed.top and (pose := poses.get(inst.property(schematic._ID))) is not None:
                moved.insert(trans * pose * inst.cell.bbox())
            elif inst.cell_index == ed.top.cell_index() or inst.cell_index in callers:
                visit(inst.cell, trans * inst.cplx_trans)
            else:
                fixed.insert(trans * inst.bbox())

    visit((ed.parent or ed).top, pya.ICplxTrans())
    return not moved.merged(2).is_empty() or not moved.overlapping(fixed).is_empty()


def preflight(ed, proposals):
    # Cancelling an instance edit can reorder GDS records and expire
    # verification. Only try a detached layout for a potential collision
    # involving at least one changed pose. move() checks the live DB again.
    poses = {inst.property(schematic._ID): pose for inst, pose in proposals
             if pose != inst.cplx_trans}
    if not poses or not _possible_overlap(ed, poses):
        return
    scope = ed.parent or ed
    layout = editor._trial_layout(scope.top)
    top = layout.cell(ed.top.cell_index())
    trial = schematic._instances(top, ed.project)
    for uid, pose in poses.items():
        trial[uid].cplx_trans = pose
    root = layout.cell(scope.top.cell_index())
    try:
        editor.snapshot(root, scope.project)
    except device_guard.BrokenContact as exc:
        if not ed.parent or not exc.fault:
            raise
        # The marker belongs in the edited child, even if its sibling
        # supplied the other device at a different orientation.
        paths = list(occurrences._paths(root, top.cell_index(), set(top.caller_cells()),
                                        root.name, pya.ICplxTrans()))
        bounds = pya.Region()
        for uid in poses:
            bounds.insert(trial[uid].bbox())
        fault = occurrences._localize(exc.fault, paths, {exc.fault.layer: bounds}, bounds_only=True)
        raise device_guard.BrokenContact(exc.label, fault.message, fault=fault) from exc


class PlacementFocus:
    """Only retire the marker created by this tool, never a later probe."""
    def __init__(self, dock):
        self.dock = dock
        self.markers = {}

    def remember(self, marker):
        self.markers = {None: marker} if marker is not None else {}

    def remember_units(self, uids):
        self.markers = dict(zip(uids, self.dock.focus))

    def retire_all(self):
        self.retire(tuple(self.markers))

    def retire(self, moved=()):
        for uid in (None, *moved):
            self.retire_unit(uid)

    def retire_unit(self, uid):
        old = self.markers.pop(uid, None)
        if old is None:
            return
        for index, marker in enumerate(self.dock.focus):
            if marker is old:
                self.dock.clear([self.dock.focus.pop(index)])
                break


def rejection(dock, ed, exc, focus=None):
    """Show the same device marker and location from all placement tools."""
    if isinstance(exc, device_guard.BrokenContact) and exc.fault:
        marker = dock.present_rejection(ed, immediate=exc.fault)
        if focus is not None and marker is not None:
            focus.remember(marker)
        return str(exc) + dock.location(ed, exc.fault)
    return str(exc)


def move(ed, uids, pose, title):
    """Give the units new transforms in one step of Undo. pose maps instances to transforms.

    Only a mode that holds edits checks them. Else this passes like a native Move.
    """
    if ed.free:
        ed.sync_project()
    else:
        ed.fresh()
    ed.refresh()
    if not uids or len(set(uids)) != len(uids):
        raise ValueError("Select one or more distinct units")
    units = schematic._instances(ed.top, ed.project)
    if any(uid not in units for uid in uids):
        raise ValueError("The selected bindings changed")
    selected = [units[uid] for uid in uids]
    transforms = pose(selected)
    if not ed.free:
        preflight(ed, ((inst, pya.ICplxTrans(t)) for inst, t in zip(selected, transforms)))
    with ed.change(title):
        for inst, trans in zip(selected, transforms):
            inst.trans = trans
            if staged(inst):
                inst.delete_property(STAGE)
        if ed.free:
            return
        after = editor.snapshot(ed.top, ed.project)
        faults = after.violations_since(ed.base, drc=ed.holds_edits, allow_device_moves=True)
        if faults:
            raise ValueError(f"{ed.top.name} · {faults[0].message}")


def swap(ed, uids):
    move(ed, uids, lambda selected: _swapped(selected, ed.base.grid), SWAP)


class Placement:
    def __init__(self, dock):
        self.dock = dock
        self.placement_focus = PlacementFocus(dock)
        self.dialog = pya.QDialog(dock.window)
        self.dialog.windowTitle = "Penguin · Placement"
        self.dialog.resize(440, 440)
        col = pya.QVBoxLayout(self.dialog)
        self.units = pya.QListWidget()
        self.units.selectionMode = pya.QAbstractItemView.ExtendedSelection
        self.units.itemDoubleClicked += lambda *_: dock.call(self.focus)
        col.addWidget(self.units, 1)
        self.group = None
        self.order = []
        self.units.itemSelectionChanged += self._ordered
        row = pya.QHBoxLayout()
        self.pickup = pick_up.PickUp(dock)
        self.pick = pya.QPushButton("Pick up")
        self.pick.toolTip = wording.pick("未配置の素子を、選んだ順にカーソルで置く。選ばなければ全部",
                                         "Place unplaced units with the pointer, in the order selected. "
                                         "Without a selection, all of them")
        self.pick.clicked += lambda *_: dock.call(self.pick_up)
        row.addWidget(self.pick)
        self.together = pya.QCheckBox(wording.pick("まとめて", "Together"))
        self.together.toolTip = wording.pick("重ならないように並べて、1 つの塊として動かす",
                                             "Pack the units without overlap and move them as one")
        row.addWidget(self.together)
        self.swap = pya.QPushButton(SWAP)
        self.swap.toolTip = wording.pick("置いた素子 2 つの位置と向きを入れ替える。一覧かキャンバスで選ぶ",
                                         "Exchange position and orientation of two placed units. "
                                         "Select them in the list or on the canvas")
        self.swap.clicked += lambda *_: dock.call(self.swap_units)
        row.addWidget(self.swap)
        col.addLayout(row)
        self.hint = pya.QLabel()
        self.hint.wordWrap = True
        col.addWidget(self.hint)

    def open(self):
        ed = self.dock.require()
        if not ed.project:
            raise ValueError("Attach a schematic to place devices")
        self.ed = ed
        self.hint.text = wording.pick("行を選んで Pick up を押すと、その素子がカーソルに付きます。選ばなければ全部です。",
                                      "Select rows and press Pick up to carry them with the pointer. Without a selection, all of them.")
        self.reload()
        self.dialog.show()
        self.dialog.raise_()

    def _ordered(self, *_):
        chosen = [self.rows[i][0] for i in range(min(self.units.count, len(self.rows)))
                  if self.units.item(i).isSelected()]
        self.order = [uid for uid in self.order if uid in chosen]
        self.order += [uid for uid in chosen if uid not in self.order]

    def pick_up(self):
        self.selection()
        uids = self.order or [uid for uid, _ in self.rows]
        try:
            self.pickup.start(self.ed, uids, self.together.checked)
        except Exception as exc:
            self.hint.text = str(exc)
            raise
        self.dialog.hide()

    def swap_units(self):
        """Exchange two units chosen in the list, or else on the canvas."""
        uids = [self.rows[i][0] for i in self.selection()]
        if not uids:
            uids = [str(path.path[0].inst().property(schematic._ID)) for path in self.ed.view.object_selection
                    if path.is_cell_inst() and path.path_length() == 1]
        try:
            swap(self.ed, uids)
        except Exception as exc:
            self.hint.text = rejection(self.dock, self.ed, exc, self.placement_focus)
            raise ValueError(self.hint.text) from exc
        self.placement_focus.retire(uids)
        self.dock.refresh()
        self.reload(keep_group=True)
        for i, (uid, _) in enumerate(self.rows):
            self.units.item(i).setSelected(uid in uids)
        self.hint.text = wording.pick("位置と向きを入れ替えました", "Swapped position and orientation")
        self.dock.say(self.hint.text, short="")

    def _row(self, uid, name, inst):
        state = "Staged" if staged(inst) else "Placed"
        if "fixed_masters" in self.ed.project:
            state = "Fixed"
        elif not uid.endswith(":block") and device_copy.is_copy(inst):
            state += " · Editable"
        return f"{state}    {name}    {inst.cell.name}    {inst.trans.to_dtype(self.ed.dbu)}"

    def update_rows(self):
        """Follow a native Move or Undo without touching the selection."""
        ed = self.dock.ed
        if (not self.dialog.isVisible() or getattr(self, "ed", None) is not ed or not ed.project
                or self.project is not ed.project):
            return
        units = schematic._instances(ed.top, ed.project)
        for i, (uid, name) in enumerate(self.rows):
            if uid in units:
                self.units.item(i).text = self._row(uid, name, units[uid])

    def reload(self, *, keep_group=False):
        if not keep_group:
            self.group = None
        self.project = self.ed.project
        self.rows = []
        self.units.clear()
        ed = self.ed
        # The first selected row is the alignment reference. Undo can
        # reverse the database iteration order without moving any unit.
        order = [uid for uid, _, _ in schematic._devices(ed.project)]
        order.extend(schematic._uid(b["name"], "block") for b in ed.project.get("blocks", []))
        rank = {uid: i for i, uid in enumerate(order)}
        for uid, name, inst in sorted(entries(ed.top, ed.project), key=lambda row: rank[row[0]]):
            self.units.addItem(self._row(uid, name, inst))
            self.rows.append((uid, name))
        self.base_title = "Placement · " + ed.top.name
        self.update_title()

    def update_title(self):
        title = self.base_title
        if self.group and self.ed.parent:
            prefix = self.group[0].rpartition("/")[0]
            title += f" · {prefix} · edits affect all occurrences"
        self.dialog.windowTitle = title

    def selection(self):
        if self.ed is not self.dock.require():
            raise ValueError("Reopen placement for this layout")
        self.ed.sync_project()
        if self.group and (self.group_bridge is not self.ed.probe_bridge
                           or self.group_project is not self.group_bridge.project
                           or self.group_project is not (self.ed.parent or self.ed).project
                           or self.group_bridge.scopes.get(self.group[0].rpartition("/")[0]) != self.group_cell):
            raise ValueError("Xschem link changed. Reselect devices")
        if self.project is not self.ed.project:
            raise ValueError("Schematic changed. Reopen placement")
        return [i for i in range(len(self.rows)) if self.units.item(i).isSelected()]

    def clear_group(self):
        if self.group is not None:
            self.units.clearSelection()
            self.group = None
            if hasattr(self, "base_title"):
                self.update_title()
            self.placement_focus.retire_all()

    def shared_group(self, root, cell):
        if (self.group and root.bridge and self.group_bridge is root.bridge
                and self.group_project is root.project and self.group_cell == cell):
            return self.group
        return None

    def receive(self, names, *, parent=False):
        """Resolve the complete group before exposing any editable rows."""
        if not names:
            self.clear_group()
            return
        ed = self.dock.require()
        ed.fresh()
        prefix = names[0].rpartition("/")[0]
        bridge = ed.parent.bridge if parent else ed.bridge
        cell = bridge.scopes[prefix]
        if parent and (not prefix or cell != ed.top.name):
            self.clear_group()
            return
        local = {name.rpartition("/")[2] for name in names}
        chosen = {uid for uid, item, _ in schematic._devices(ed.project)
                  if item["name"] in local or item.get("array") in local}
        chosen.update(schematic._uid(b["name"], "block") for b in ed.project.get("blocks", [])
                      if b["name"] in local or b.get("array") in local)
        selected = ({self.rows[i][0] for i in self.selection()}
                    if self.dialog.isVisible() and self.ed is ed else set())
        if selected and (selected != chosen or (prefix and not parent)):
            # A non-modal dialog can have an explicit subset. Never
            # retarget its buttons from a timer callback.
            self.hint.text = "Kept placement selection. Clear the rows and reselect in Xschem to replace it."
            self.dock.say(self.hint.text, short="")
            return
        self.clear_group()
        self.group_cell = cell
        self.group_bridge = bridge
        self.group_project = bridge.project
        if prefix and not parent:
            # Only the occurrence has a unique transform. Editing its definition
            # would move every sibling, so keep the top-level probe read-only.
            from . import probe
            boxes = [box for name in names for box in probe._instances(ed.top, ed.project, name)]
            self.dialog.hide()
            self.group = names
            self.show_boxes(boxes)
            self.placement_focus.remember_units(range(len(boxes)))
            self.dock.say("Probe · " + ", ".join(names) + f" · Edit cell: {self.group_cell} (shared)")
            return
        self.open()
        if not chosen.issubset(uid for uid, _ in self.rows):
            raise ValueError("Missing placement binding. Review Update")
        for i, (uid, _) in enumerate(self.rows):
            if uid in chosen:
                self.units.item(i).setSelected(True)
        # Keep the order of the selection in Xschem.
        ranks = {name.rpartition("/")[2]: i for i, name in enumerate(names)}
        labels = {uid: name for uid, name in self.rows}
        self.order.sort(key=lambda uid: ranks.get(labels[uid], ranks.get(labels[uid].partition("[")[0], len(ranks))))
        self.group = names
        self.focus(send=False)
        if parent:
            self.dock.context.select_occurrence(prefix)
            self.update_title()

    def show_boxes(self, boxes):
        ed = self.dock.require()
        self.dock.clear(self.dock.focus)
        bounds = pya.Box()
        for box in boxes:
            self.dock.mark(self.dock.focus, box, 0xFFBB47)
            bounds += box
        if not bounds.empty():
            ed.view.zoom_box(bounds.to_dtype(ed.dbu).enlarged(10))

    def focus(self, send=True):
        indices = self.selection()
        if not indices:
            return
        self.ed.fresh()
        units = schematic._instances(self.ed.top, self.ed.project)
        selected = [units[self.rows[i][0]] for i in indices]
        self.show_boxes(inst.bbox() for inst in selected)
        self.placement_focus.remember_units(self.rows[i][0] for i in indices)
        count = sum(staged(inst) for inst in selected)
        self.dock.say(f"Placement · {len(selected)} selected · {count} staged")
        if send:
            names = [schematic.instance_name(inst) for inst in selected]
            prefix = self.dock.probe_prefix(self.ed)
            if self.ed.probe_bridge and prefix is not None:
                self.ed.probe_bridge.highlight_instances(prefix + name for name in names)
