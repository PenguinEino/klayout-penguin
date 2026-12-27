# SPDX-License-Identifier: GPL-3.0-or-later
"""Technology-aware routing transactions. Coordinates are integer DBU, including previews."""
import errno
import json
import hashlib
import os
import time
from collections import Counter
from contextlib import contextmanager

import pya
from . import child_outline, device_edit, device_guard, kept_selection, schematic, staging, taps, wording
from .physical import Physical, Anchor
from .retained import owned_array
from .tech import Violation, current
from .wording import reason, say

# Only interpret properties carrying our namespace. 122 belongs to schematic.py.
# 121 marked the pours of older versions. Such metal is an ordinary wire now.
NET, REVISION = 120, 123
PREFIX = "penguin:"
PROCESS = current()
LAYERS, LABELS = PROCESS.layers, PROCESS.labels
MODES = ("Enforce", "Notify", "Post Edit")  # They judge every edit alike.
WHILE_DRAWING = "While drawing"  # Judges only new objects, see open_edits.
CHOICES = (WHILE_DRAWING, *MODES)
ROUTING = PROCESS.routing


def default_mode():
    """The mode of a new design. PENGUIN_MODE is for tests of the other modes."""
    mode = os.environ.get("PENGUIN_MODE", WHILE_DRAWING)
    return mode if mode in CHOICES else WHILE_DRAWING


def layers(top, table):
    for layer, pair in table.items():
        index = top.layout().find_layer(*pair)
        if index is not None:
            yield layer, top.shapes(index)


def tag(shape, key):
    value = shape.property(key)
    return value[len(PREFIX):] if isinstance(value, str) and value.startswith(PREFIX) else ""


def _local_anchors(top, project):
    # schematic.anchors already validated the linked labels and pads.
    # A copied port ID on another layer or in an unbound occurrence is
    # just metadata and must not hide an electrical label.
    ports = ({schematic._uid(p["name"], "port"): p["net"] for p in project["ports"]}
             if project else {})
    allowed = set(schematic.nets(project)) if project else None
    tech = current(top)
    spelled, others = {}, []
    for layer, shapes in layers(top, tech.labels):
        for s in shapes.each(pya.Shapes.STexts):
            port = ports.get(str(s.property(schematic._ID)), "")
            if (port and layer == project.get("fixed_ports", {}).get(port, {}).get(
                    "layer", schematic.process.PORT_LAYER) and schematic.spice.same_name(port, s.text_string)):
                spelled[port] = s.text_string
            else:
                others.append((layer, s))
    # The deck joins two spellings on one wire into a third name. A further
    # label has to be written like the label of the port.
    names = {n: n for n in allowed or ()}
    for port, name in spelled.items():
        names.pop(port, None)
        names[name] = port
    for layer, s in others:
        name = s.text_string
        # Imported blank texts have no owner. Physical compares raw
        # label records separately so a newly added blank is rejected.
        if name.strip():
            # Check the definition before translating names to parent nets.
            # Unlinked definitions retain their own local namespace.
            net = names.get(name, name)
            prefix = "unknown." if allowed is not None and name not in names else "label."
            yield Anchor(net, layer, s.text.trans.disp.to_p(), prefix + net)
    for layer, shapes in layers(top, {k: tech.layers[k] for k in tech.routing}):
        wires = []
        for s in shapes.each():
            name = tag(s, NET)
            if name and (s.is_box() or s.is_polygon() or s.is_path()):
                wires.append(Anchor(name, layer, s.polygon.point_hull(0), "wire"))
        # Undo can reinsert a moved wire at a different iterator position.
        # Keep duplicates and give fresh and reused reports the same order.
        yield from sorted(wires, key=lambda a: (a.point.x, a.point.y, a.net))


def _hierarchy_anchors(cell, project, cache, fixed_labels=None):
    yield from _local_anchors(cell, project)
    blocks = {b["name"]: b for b in project.get("blocks", [])} if project else {}
    ordinal = {}
    for inst in cell.each_inst():
        if inst.prop_id and (tagged := taps.identity(inst)):
            yield taps.witness(inst, tagged)
            continue
        # Only the anchors in the child's coordinates are shared. An array
        # element or mirrored copy still has its own transform and net names.
        block = blocks.get(schematic.instance_name(inst)) if blocks else None
        spec = block and block["project"]
        key = inst.cell_index, id(spec)
        if key not in cache:
            child = inst.cell
            cache[key] = (() if child.is_library_cell() or child.is_pcell_variant()
                          else tuple(_hierarchy_anchors(child, spec, cache)))
        items = cache[key]
        if not items:
            continue
        name = inst.cell.name
        bindings = fixed_labels.get(inst.property(schematic._ID), {}) if fixed_labels else {}
        for trans in inst.cell_inst.each_cplx_trans():
            n = ordinal.get(name, 0)
            ordinal[name] = n + 1
            for a in items:
                net = (schematic._parent_net(block, a.net) if block else
                       f"{name}[{n}]/{a.net}")
                if bindings and a.layer == schematic.process.PORT_LAYER and a.label == "label." + a.net:
                    net = bindings.get((a.net, a.point), net)
                yield Anchor(net, a.layer, trans * a.point, a.label)


class _Inputs(list):
    """Electrical anchors plus non-conducting placement witnesses."""
    witnesses = ()
    unknown_labels = ()


def anchors(top, project):
    fixed_labels = {}
    pins = schematic.anchors(top, project, fixed_labels=fixed_labels) if project else ()
    items = _Inputs(Anchor(*a) for a in pins)
    witnesses, unknown = [], []
    for a in _hierarchy_anchors(top, project, {}, fixed_labels):
        if a.label.startswith("unknown."):
            unknown.append(a)
        else:
            (items if a.layer is not None else witnesses).append(a)
    items.unknown_labels = tuple(unknown)
    items.witnesses = tuple(witnesses)
    return items


def snapshot(top, project, *, allow_damaged=False):
    tech = current(top)
    if project and (tech is not PROCESS or project.get("pdk", tech.name) != tech.name):
        raise ValueError(f"Incompatible schematic process for {tech.name}")
    state = Physical(top, anchors(top, project), tech)
    if project:
        state.allowed_labels = frozenset(schematic.nets(project))
    if state.witnesses:
        taps.validate(state, top)
    if project:
        state.bodies = device_edit.Bodies(top, project, state.process)
        try:
            device_guard.validate(top, project, state)
        except device_guard.BrokenContact as exc:
            if not allow_damaged:
                raise
            pin = state.pin(exc.label)
            box = pya.Box(pin.point, pin.point).enlarged(state.grid)
            state.device_fault = exc.fault or Violation("INVALID", str(exc), pin.layer, box, (pin.net,))
        state.capture_placements(top, schematic.instance_name)
    return state


def put(top, net, additions):
    tech = current(top)
    for layer, region in additions.items():
        out = top.shapes(top.layout().layer(*tech.layers[layer]))
        for poly in region.each_merged():
            shape = out.insert(poly)
            if layer in tech.routing:
                shape.set_property(NET, PREFIX + net)


def trial(ed):
    """A detached copy in which confirmed device changes are already allowed."""
    layout = _trial_layout(ed.top)
    device_edit.release(layout.cell(ed.top.cell_index()), ed.project, ed.warned)
    return layout


class OutsideScope(ValueError):
    """An edit would reach a placement outside the protected root."""


def checked_callers(root, cell):
    # caller_cells includes indirect ancestors. In an acyclic hierarchy every
    # uncovered path ends at another top, even if it shares an intermediate
    # definition with the active root.
    if root.layout() != cell.layout() or root.parent_cells():
        raise OutsideScope(f"Open {cell.name} from its root layout to check all placements")
    if cell == root:
        return set()
    callers = set(cell.caller_cells())
    if root.cell_index() not in callers:
        raise ValueError(f"Parent {root.name} no longer contains {cell.name}. Reopen the child.")
    for index in callers - {root.cell_index()}:
        other = root.layout().cell(index)
        if not other.parent_cells():
            raise OutsideScope(f"Review other callers of {cell.name}: {other.name} is outside {root.name}")
    return callers


def _trial_layout(top):
    # Layout.dup() copies the live Undo manager. Destruction of that copy
    # would then clear both the pending edit and the view's Undo history.
    trial = pya.Layout()
    trial.assign(top.layout())
    return trial


def _shared_descendants(top, descendants):
    # Native hierarchy edits may target a descendant with no child editor
    # attached. Track only definitions reachable through an external edge.
    layout = top.layout()
    inside = descendants | {top.cell_index()}
    shared = set()
    for index in descendants:
        cell = layout.cell(index)
        if any(parent not in inside for parent in cell.each_parent_cell()):
            shared.update([index, *cell.called_cells()])
    return shared


def _check_callers(top, before):
    """Compare local definitions across both sides of a native transaction."""
    previous = before.cell(top.cell_index())
    previous_inside = set(previous.called_cells())
    previous_shared = _shared_descendants(previous, previous_inside)
    layout = top.layout()
    inside = set(top.called_cells())
    shared = _shared_descendants(top, inside)
    # A transfer to an outside root may leave no shared edge at either end.
    transferred = {i for i in previous_inside - inside
                   if layout.is_valid_cell_index(i) and layout.cell(i).parent_cells()}
    for index in previous_shared | shared | transferred:
        if not layout.is_valid_cell_index(index):
            raise OutsideScope(f"Cannot delete shared definition {before.cell(index).name}")
        cell = layout.cell(index)
        if (not before.is_valid_cell_index(index)
                or _definition(cell) != _definition(before.cell(index))):
            checked_callers(top, cell)
            raise OutsideScope(f"Cannot edit formerly shared {cell.name} while detaching it")


def _definition(cell):
    shapes = Counter((i, str(s), s.prop_id) for i in cell.layout().layer_indexes()
                     for s in cell.shapes(i).each())
    # KLayout exposes its const instance iterator only on a mutable Cell.
    # Consume it here without returning any instance handles to the caller.
    source = cell._const_cast() if cell._is_const_object() else cell
    instances = Counter((owned_array(inst), inst.prop_id) for inst in source.each_inst())
    return cell.name, cell.prop_id, shapes, instances


class _DockProtection(pya.EditorCheck):
    """Keep the dock's protection requirement independent of its validator."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.watch(owner.top.layout())

    def before_edit(self):
        # Registered before Guard. A detached or destroyed validator cannot
        # acknowledge preparation, even when no other observers remain.
        self.prepared = False

    def history(self, before, undo):
        if before:
            self.before_edit()
            return True
        return self.validate("Undo" if undo else "Redo")

    def validate(self, description):
        ed = self.owner
        if self.prepared or not ed.protect or ed.view._destroyed() or ed.top._destroyed():
            return True
        # Views share a manager. A disconnected background view must not
        # reject an edit in another layout when its own inputs are unchanged.
        if ed.view != pya.MainWindow.instance().current_view():
            binding = schematic.instance_name if ed.project else None
            try:
                if (ed.top.property(REVISION) == ed.revision and ed.base.matches(
                        ed.top, ed.anchors(), binding, identities=True)):
                    return True
            except (ValueError, RuntimeError):
                pass  # Unreadable, so not proven unchanged.
        ed.rejected = "Edit check disconnected. Reattach the layout to restore protection."
        ed.last_fault = None
        Guard.culprit = ed
        ed.guard.vetoed = True
        return False

    def rolled_back(self):
        ed = self.owner
        if not self.prepared and not ed.view._destroyed():
            ed.view.clear_object_selection()
            ed.view.clear_transient_selection()
            ed.invalidate()

    def validate_final(self, description, changed):
        return not changed or self.validate(description)


class Guard(pya.EditorCheck):
    """Post-geometry, pre-commit inspection including stock move/paste edits."""
    culprit = None  # The editor whose check stopped the last edit of any tab.

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.edit_number = 0  # Two independent transactions can reject exactly the same geometry.
        self.pending_cancel = None
        self.internal_child = None
        self.pending_internal = False
        self.wires = self.next_wires = None  # What Keep connected has to redraw
        self.vetoed = False
        self.child_contact = None

    def _background(self):
        return (not self.owner.view._destroyed()
                and self.owner.view != pya.MainWindow.instance().current_view())

    def _untouched(self):
        """True only if this edit left the whole layout of a background tab alone.

        Views share one history. A tab that cannot be checked, e.g. with a
        deleted device, must not stop an edit in another design. Compare with
        the copy taken before the edit, not with the last extraction.
        """
        ed = self.owner
        try:
            if ed.internal or self.internal_child is not None or not self._background():
                return False
            before, layout = self.before_layout(), ed.top.layout()
            if before is None or before.dbu != layout.dbu:
                return False
            indexes = [c.cell_index() for c in layout.each_cell()]
            return (len(indexes) == before.cells() and all(before.is_valid_cell_index(i) for i in indexes)
                    and all(str(before.get_info(i)) == str(layout.get_info(i)) if before.is_valid_layer(i)
                            else all(c.shapes(i).is_empty() for c in layout.each_cell())
                            for i in layout.layer_indexes())
                    and all(layout.is_valid_layer(i) for i in before.layer_indexes())
                    and all(_definition(layout.cell(i)) == _definition(before.cell(i)) for i in indexes))
        except Exception:
            return False

    def _active(self):
        # Protect edits controls native tools. Penguin child transactions
        # still require the parent check.
        ed = self.owner
        return not ed.view._destroyed() and (ed.protect or self.internal_child is not None)

    def _sync_cancel(self):
        # A Cancel observer may edit or replay history before the dock's
        # observer runs. Give the old drawing one chance to withdraw its
        # own message while its edit number and fault are still intact.
        if self.pending_cancel is None:
            return
        pending, self.pending_cancel = self.pending_cancel, None
        try:
            sync = pending()
            if sync:
                sync(self)
        except Exception:
            pass  # A stale overlay must never interfere with the check.

    def history(self, before, undo):
        # A history item may change the schematic revision. Inspect those
        # actual endpoints without publishing a tentative project to the UI.
        ed = self.owner
        try:
            if before:
                self._sync_cancel()
                if ed._protection is not None and ed.guard is self:
                    ed._protection.prepared = True
                self.history_settings = ed.protect, ed.mode
            elif self.history_settings != (ed.protect, ed.mode):
                raise ValueError("Protection changed during history replay")
            if not ed.protect or ed.view._destroyed():
                return True
            top = ed.top
            if top._destroyed():
                raise ValueError("Protected top removed")
            revision = top.property(REVISION)
            if revision not in ed.projects:
                raise ValueError("Unknown schematic revision. Reattach the saved layout.")
            # A live hierarchy may have been attached after the editor
            # opened, without an ECO changing the cell revision.
            project = ed.project if revision == ed.revision else ed.projects[revision]
            if before:
                ed.last_fault = None
                if not ed.free:
                    self.capture_layout(top.layout())
                return True
            if ed.free:
                from . import open_edits
                ed.remember_history(open_edits.survey(top, project), project)
                ed.passed = True
                return True

            from . import rebuild
            if rebuild.known_state(ed, top):
                return True
            # Materialize only while both endpoints are alive. An earlier veto
            # can skip this callback entirely, so retain no layout in Python.
            layout = self.before_layout()
            if not ed.parent:
                _check_callers(top, layout)
            old = layout.cell(top.cell_index())
            old_revision = old.property(REVISION)
            # The extractor uses KLayout iterators exposed only on mutable cells.
            old_project = ed.project if old_revision == ed.revision else ed.projects[old_revision]
            previous = snapshot(old._const_cast(), old_project, allow_damaged=True)
            current = snapshot(top, project, allow_damaged=True)
            if (revision == old_revision and current.same_inputs(previous)
                    and getattr(current, "device_fault", None) == getattr(previous, "device_fault", None)):
                ed.remember_history(current, project)
                return True
            ed.check_scope()
            if hasattr(current, "device_fault"):
                self.check_faults([current.device_fault])
            # Undo can legitimately restore unbound metal, or device definitions.
            # Compare complete electrical and process reports, including pre-existing faults that this step repairs.
            faults = current.lasting(current.new_issues(previous, ed.mode == "Enforce", undo=undo), previous, undo=undo)
            if faults and project is None and old_project and "fixed_masters" in old_project:
                # Releasing imported devices drops the schematic terminals
                # that classified incomplete connections as pending, and the
                # binding that mapped their local labels to parent nets. Only
                # discount completion markers and label conflicts of the same
                # unbound input. Never waive an electrical or geometry edit.
                unbound = snapshot(old._const_cast(), None)
                if current.same_inputs(unbound, ignore_anchor_order=True):
                    released = current.process.completion_rules | {"SHORT"}
                    faults = [f for f in faults if f.rule not in released]
            self.check_faults(faults)
            ed.remember_history(current, project)
            return True
        except Exception as exc:
            if (not before and self.history_settings == (ed.protect, ed.mode) and self._untouched()):
                ed.last_fault = None
                return True
            ed.rejected = ("Undo" if undo else "Redo") + " · " + str(exc)
            return False
        finally:
            if not before:
                ed.invalidate()

    def before_edit(self):
        self._sync_cancel()
        self.edit_number += 1
        Guard.culprit = None
        self.wires, self.next_wires = self.next_wires, None
        self.final_context = None
        self.move_check = None
        self.published = False
        self.vetoed = False
        ed = self.owner
        if ed._protection is not None and ed.guard is self:
            ed._protection.prepared = True
        ed._display_candidate = None
        self.can_reuse = False
        self.rejected = False
        ed.native_fault = None
        self.active_at_start = self._active()
        ed.kept_selection = None
        if self.active_at_start and not ed.internal:
            try:
                ed.kept_selection = kept_selection.capture(ed)
            except Exception:
                pass  # A convenience only. The edit check must still run.
        if self.active_at_start and self.child_contact:
            ed.rejected = ""
            self.child_contact = None
        # Caller coverage spans the entire transaction, including the
        # changes an internal tool makes before its electrical baseline.
        if self.active_at_start and (not ed.parent or self._background()):
            self.capture_layout(ed.top.layout())
        # Internal tools authorize their own geometry. Their callback
        # baseline is available only after those checks have completed.
        self.pending_internal = ed.internal and self.active_at_start
        if self.active_at_start and not self.pending_internal:
            self.prepare_geometry()

    def prepare_geometry(self):
        from .stock_move import MoveCheck
        ed = self.owner
        self.pending_internal = False
        try:
            ed.last_fault = None
            key = ed.revision
            ed.sync_project()
            binding = schematic.instance_name if ed.project else None
            if key != ed.revision or not ed.base.matches(
                    ed.top, ed.anchors(), binding, identities=True):
                ed.refresh()
            self.move_check = MoveCheck(ed)
            ed.prepare_error = ""
            self.can_reuse = not (self.internal_child is not None or ed.parent or hasattr(ed.base, "device_fault"))
        except Exception as exc:
            ed.prepare_error = str(exc)

    def rolled_back(self):
        self.final_context = None
        self.vetoed = True
        ed = self.owner
        if ed.kept_selection is not None:
            ed.kept_selection.rejected = True
        if not ed.view._destroyed():
            ed.view.clear_object_selection()
            ed.view.clear_transient_selection()
            # A later guard may have vetoed the state that we already published.
            if self.published:
                ed.refresh()
            elif self.can_reuse and self.rejected:
                try:
                    restored = ed.base.after_rollback(ed.top)
                except RuntimeError:
                    restored = None
                if restored is not None:
                    ed.base = restored
                    ed.remember_display()
            ed.dirty = True

    def check_faults(self, faults, previous=None, current=None):
        if faults:
            fault = faults[0]
            if fault.rule == "SHORT" and current is not None:
                from . import occurrences
                contact = occurrences.committed_contact(self.owner.top, previous, current, fault)
                if contact:
                    fault, self.child_contact = contact
            self.owner.last_fault = fault
            raise ValueError(fault.message)

    def validate(self, description):
        ed = self.owner
        move, self.move_check = self.move_check, None
        self.description = description
        self.final_context = ed.base, ed.placement, move
        try:
            staging.release_moved(ed)
        except (ValueError, RuntimeError):
            pass  # A damaged binding is reported by the validation itself.
        return self._validate(move)

    def validate_final(self, description, changed):
        # A later validator can append to this layout, even from another
        # view. Compare the combined edit with the original preparation.
        context, self.final_context = self.final_context, None
        if not changed and self._active() == self.active_at_start:
            return True
        ed = self.owner
        ed.base, ed.placement, move = context
        ed._display_candidate = None
        self.description = description
        return self._validate(move, final=True)

    def _draws(self):
        from . import open_edits
        return open_edits.drawing(self.description)

    def _passes(self):
        """An edit of an existing object always passes in the default mode, also one of the dock."""
        ed = self.owner
        if not ed.free or ed.top._destroyed() or self._draws():
            return False
        return ed.top.property(REVISION) == ed.revision

    def _device_fault(self, exc):
        """Is a refusal only the result of a changed schematic device?"""
        owner = self.owner
        if owner.last_fault:
            return owner.last_fault if owner.last_fault.rule == "DEVICE" else None
        if not isinstance(exc, ValueError) or getattr(getattr(exc, "fault", None), "rule", "") == "SHORT":
            return None
        try:
            return device_edit.explain(owner.top, owner.project, owner.base, exc)
        except (ValueError, RuntimeError):
            return None

    def _validate(self, move, *, final=False, confirmed=False):
        owner = self.owner
        current = None
        try:
            active = self._active()
            if active != self.active_at_start:
                raise ValueError("Protection changed during edit. Retry the edit.")
            if not active:
                # Flush coalesced geometry changes before a rapid Undo.
                if owner.bridge and not owner.top._destroyed():
                    owner.top.layout().update()
                return True
            if self._passes():
                from . import open_edits
                open_edits.accept(self, final)
                self.published = owner.dirty = True
                return True
            if self.pending_internal:
                raise ValueError("Internal edit validation incomplete")
            if getattr(owner, "prepare_error", ""):
                raise ValueError(owner.prepare_error)
            top = owner.top
            if top._destroyed():
                raise ValueError("Protected top removed")
            if self.internal_child is not None:
                checked_callers(top, top.layout().cell(self.internal_child))
            if not owner.parent:
                _check_callers(top, self.before_layout())
            if top.property(REVISION) != owner.revision:
                raise ValueError("Use Update to change schematic binding")
            # A confirmed retry continues with the wires already drawn.
            if self.wires and not final and not confirmed and (owner.internal or not self.wires.commit(owner)):
                self.wires = None
            enforce = owner.holds_edits or owner.free and self._draws()
            current = owner.read(before=owner.base)
            if self.wires:
                self.wires.mark(current)
            self.check_faults(list(move.faults(owner, current)))
            previous = owner.baseline
            if previous is owner.base and current.same_inputs(owner.base):
                return True
            owner.check_scope()
            owner.fresh(allow_repair=True)
            self.check_faults(current.violations_since(previous, drc=enforce, allow_device_moves=owner.moved()),
                              previous, current)
            if self.wires:
                cut = self.wires.fault(owner.baseline, current, owner.project)
                self.check_faults([cut] if cut else [])
            if current.witnesses or owner.base.witnesses:
                taps.check_retained(owner.base, current, owner.moved())
            self.published = True
            owner.base = current
            owner.placement = owner.placements()
            if self.can_reuse:
                owner.remember_display()
            owner.dirty = True
            return True
        except Exception as exc:
            if self._active() == self.active_at_start and self._untouched():
                owner.last_fault = None
                return True
            changed = self._device_fault(exc)
            if changed and not confirmed and device_edit.confirmed(owner, changed):
                # The mark belongs to the same transaction and undo step.
                device_edit.release(owner.top, owner.project, set(changed.devices))
                owner.last_fault = None
                return self._validate(move, final=final, confirmed=True)
            self.rejected = True
            Guard.culprit = owner
            if changed:
                owner.last_fault = changed
            elif isinstance(exc, device_guard.BrokenContact):
                owner.last_fault = exc.fault
            owner.rejected = changed.message if changed else str(exc)
            device_edit.warn(owner, changed)
            if owner.last_fault and not owner.parent:
                try:
                    from .child_context import native
                    scope = native(owner, definition=True)
                    if scope:
                        owner.native_fault = scope, scope.rejected(owner.last_fault, current)
                except Exception:
                    # A missing diagnostic must never affect rollback.
                    owner.native_fault = None
            owner.dirty = True
            return False


def background_rejection():
    """Name the other tab that stopped the last edit, and why."""
    ed = Guard.culprit
    if ed is None or ed.view._destroyed() or not ed.rejected:
        return ""
    return tab_reason(ed)


def tab_reason(ed):
    title = "" if ed.view.title == ed.top.name else ed.view.title + " · "
    return wording.pick("裏のタブ ", "Background tab ") + f"{title}{ed.top.name} · {ed.rejected}"


class _Alone:
    """An editor of a child cell without its parent."""
    parent = None

    def __init__(self, owner):
        self.__dict__["owner"] = owner

    def __getattr__(self, name):
        return getattr(self.owner, name)

    def __setattr__(self, name, value):
        setattr(self.owner, name, value)


class Editor:
    def __init__(self, view, top, project=None, parent=None, *, dock=False, repair=None, mode=None):
        self.parent = parent
        # A snap in a child cell looks at the shapes of this cell only, in its own coordinates.
        self.alone = _Alone(self) if parent else self
        self.outline = child_outline.Outline(self) if parent else None  # But it goes no closer to the parent.
        self.view, self.top, self.project = view, top, project
        self.tech = current(top)
        self.dbu = top.layout().dbu
        self.mode = mode or (parent.mode if parent else default_mode())
        self.passed = False  # An edit went through unjudged. The dock says what it left.
        self.edits = 0  # Counts them.
        self.surveyed, self.drawn, self.sites, self.meetings, self.loose_nets = None, None, {}, {}, {}  # For the markers of shorts, see open_edits.located.
        self.reading = 0  # Seconds that the last extraction of the whole layout took.
        self._sound = None  # The last extraction with all devices intact.
        self.internal = self.dirty = False
        self.geometry_generation = 0
        self._display_candidate = None
        self._history_state = None  # Extraction and instances of the last Undo or Redo.
        self._settled = None  # Geometry generation that self.base already describes.
        self.protect = True
        self.warned = parent.warned if parent else set()  # Devices, see device_edit
        self.bridge = None
        self.native_fault = None
        self._failed_extraction_bridge = None
        self.rejected = ""
        self.kept_selection = None
        self.keep_connected = False  # The dock turns this on for its editors.
        self.keep_devices = False  # Wires also follow a moved device. No control in the dock (#193).
        self.placing = ()  # Units held by Pick up. Their Move also places them.
        self.last_fault = None
        self.revision = top.property(REVISION)
        self.projects = {self.revision: project}
        if repair is not None:
            self.places = repair.places
        if repair is None or self.free:
            self.refresh()
        else:
            # Opened only to be repaired. The base is the intact design, so
            # every protected edit is refused until the layout is complete.
            self.base, self._intact = repair.base, repair.layout
            self.missing, self.issues = repair.missing, []
            self.placement = self.placements()
            self.dirty = True
        self._protection = _DockProtection(self) if dock else None
        self.guard = Guard(self)
        self.guard.watch(top.layout())
        view.on_geometry_changed += self.invalidate

    @property
    def free(self):
        """Do edits of existing objects pass unjudged?"""
        return self.mode == WHILE_DRAWING

    @property
    def stops_drawing(self):
        """Does a design rule stop something new?"""
        return self.mode in (WHILE_DRAWING, "Enforce")

    snaps = stops_drawing  # Only a click that could be refused needs a legal position.
    square = False  # Shift is down: the native tools draw at right angles only. See snap_hold.

    @property
    def holds_edits(self):
        """Does a design rule stop an edit of something that exists?"""
        return self.mode == "Enforce"

    @property
    def baseline(self):
        """What an edit is compared with. A damaged device needs the state before the damage."""
        return self.base if self.free else getattr(self.base, "repair_base", self.base)

    def read(self, top=None, *, before=None):
        """Extract the layout or a copy. Raises for damaged devices, if they matter here.

        With ``before``, only new damage raises.
        """
        top = self.top if top is None else top
        started = time.perf_counter()
        if not self.free:
            state = snapshot(top, self.project)
        else:
            from . import open_edits
            state = open_edits.survey(top, self.project)
        self.reading = time.perf_counter() - started
        if not self.free:
            return state
        return state if before is None else open_edits.refuse_damage(before, state)

    def anchors(self, top=None):
        top = self.top if top is None else top
        if not self.free:
            return anchors(top, self.project)
        from . import open_edits
        return open_edits.anchors(top, self.project)

    @property
    def probe_bridge(self):
        """Child definitions receive occurrence-qualified probes via the root."""
        return self.bridge or (self.parent and self.parent.bridge)

    def invalidate(self):
        was_dirty = self.dirty
        self.dirty = True
        self.geometry_generation += 1
        self._display_candidate = None
        self.pending_focus = None
        # The geometry signal precedes the mutation, including Undo. A
        # delivery belongs to the outgoing state, which may never have
        # reached the dock timer between two edits.
        failed, self._failed_extraction_bridge = self._failed_extraction_bridge, None
        if failed is not None and failed is self.probe_bridge:
            failed.discard_probes()
        elif was_dirty and self.bridge and self.project and self.bridge.has_pending_probe():
            try:
                schematic.check_probe_ports(self.top, self.project)
            except (ValueError, RuntimeError):
                self.bridge.discard_probes()

    @property
    def stale(self):
        """The base may be out of date. ``dirty`` alone also waits for the dock lists."""
        return self.dirty and self._settled != self.geometry_generation

    def settle(self):
        """Read the live layout once, so that a whole gesture can use the base.

        The dock still sees its dirty flag. It withdraws old reports and
        updates its lists on the next timer tick, reusing this extraction.
        Returns whether the base was just compared with the layout. Where an
        edit can be refused, a child also depends on its parent, so its trials
        read both every time.
        """
        if self.parent and not self.free or not self.stale:
            return False
        focus = self.pending_focus
        self.refresh(for_display=True)
        self.pending_focus = focus
        self.remember_display()
        self.dirty = True
        self._settled = self.geometry_generation
        return True

    def set_protection(self, enabled):
        if enabled and not self.protect:
            if self.guard._destroyed():
                self.guard = Guard(self)
            self.guard.watch(self.top.layout())
        self.protect = enabled

    def close(self):
        if self._protection is not None:
            self._protection.detach()
            self._protection.owner = None
        if not self.guard._destroyed():
            self.guard.detach()
        self.guard.owner = None
        if not self.view._destroyed():
            self.view.on_geometry_changed -= self.invalidate
            if hasattr(self, "selection_callback"):
                self.view.on_selection_changed -= self.selection_callback
                self.view.on_geometry_changed -= self.geometry_callback
        if self.bridge:
            self.bridge.close()

    def sync_project(self):
        if current(self.top) is not self.tech:
            raise ValueError("Layout technology changed. Reattach the design")
        # The cell property participates in the native undo transaction, even
        # for pin-only ECOs where no physical geometry needs to move.
        key = self.top.property(REVISION)
        if key == self.revision:
            return
        if key not in self.projects:
            raise ValueError("Unknown schematic revision. Reattach the saved layout.")
        self.revision = key
        self.project = self.projects[key]
        if self.bridge and self.project is None:
            # Undo of the original static binding detaches Xschem.
            self.bridge.close()
            self.bridge = None
        elif self.bridge:
            self.bridge.reindex(self.project)
        self.invalidate()

    def check_scope(self):
        if self.parent and (self.parent.parent or self.parent.view != self.view):
            raise OutsideScope("Open the child from its root layout to check all placements")
        return checked_callers((self.parent or self).top, self.top)

    def fresh(self, *, allow_repair=False):
        if self.parent:
            self.parent.fresh(allow_repair=allow_repair)
            if schematic.child_project(self.parent.project, self.top.name) != self.project:
                raise ValueError("Child changed. Reopen it from the parent.")
        self.sync_project()
        if not allow_repair and self.project and not self.free:
            if self.dirty:
                # Preserve the dirty flag for report invalidation in the dock.
                device_guard.validate(self.top, self.project)
            elif hasattr(self.base, "device_fault"):
                raise ValueError(self.base.device_fault.message + ". Undo or repair the device first")
        modified = self.bridge and self.bridge.modified
        if self.bridge and self.bridge.disconnected:
            raise ValueError(say("Xschem が閉じられました。Update を押して、回路図との違いを確かめてください",
                                 "Xschem disconnected · press Update to check the saved schematic"))
        if self.project and (gone := schematic.missing(self.project)):
            raise ValueError(reason(FileNotFoundError(errno.ENOENT, "", str(gone))))
        if self.project and self.project.get("pending"):
            raise ValueError(say("まだ反映していない回路図の変更があります。Update で確かめてください",
                                 "Schematic changes are pending · review them with Update"))
        if self.project and (modified or schematic.stale(self.project, schematic._known)):
            raise ValueError(say("回路図が変わっています。Xschem で保存し、Update で反映してください",
                                 "The schematic changed. Save Xschem and press Update"))

    def placements(self):
        def collect(top, project):
            for i in top.each_inst():
                if schematic.instance_name(i):
                    yield (top.name, str(i.property(122))), i.cell_index, str(i.cplx_trans)
            if project:
                for spec in schematic.children(project):
                    cell = top.layout().cell(spec["cell"])
                    if cell is not None:
                        yield from collect(cell, spec)
        return sorted(collect(self.top, self.project))

    def moved(self):
        new = self.placements()
        return bool(self.project and new != self.placement and
                    [i[:2] for i in new] == [i[:2] for i in self.placement])

    def _display_key(self):
        # Include instance properties even for unlinked layouts where
        # Physical.matches compares only the flattened process geometry.
        return self.base, self.revision, id(self.project), self.mode, self._instances()

    def _instances(self):
        layout = self.top.layout()
        return Counter((index, owned_array(inst), inst.prop_id)
                       for index in [self.top.cell_index(), *self.top.called_cells()]
                       for inst in layout.cell(index).each_inst())

    def remember_history(self, state, project):
        """Undo and Redo have just read this layout. The next refresh need not."""
        self._history_state = state, project, self._instances()

    def _from_history(self):
        held, self._history_state = self._history_state, None
        if held is None:
            return None
        state, project, instances = held
        try:
            if (project is not self.project or state.tech != current(self.top)
                    or instances != self._instances()):
                return None
            binding = schematic.instance_name if project else None
            if not state.matches(self.top, self.anchors(), binding, identities=True):
                return None
            if project and not hasattr(state, "device_fault"):
                device_guard.validate(self.top, project, state)
            return state
        except (ValueError, RuntimeError):
            # Something else changed since. Extract again and report it.
            return None

    def remember_display(self):
        # This is only a hint for one timer tick. It cannot authorize edits.
        try:
            self._display_candidate = self._display_key()
        except RuntimeError:
            self._display_candidate = None

    def _matches_display(self, candidate):
        if (not self.protect or self.internal or self.parent or self.view.is_transacting()
                or candidate != self._display_key()):
            return False
        binding = schematic.instance_name if self.project else None
        if not self.base.matches(self.top, self.anchors(), binding):
            return False
        if self.project:
            device_guard.validate(self.top, self.project, self.base)
        return True

    def refresh(self, *, for_display=False):
        self.pending_focus = None
        self.sync_project()
        candidate, self._display_candidate = self._display_candidate, None
        # A previously attached design can be damaged while protection is off.
        # Keep a repair baseline visible, never use it for a new attachment or
        # to approve an edit. Native validation checks the result strictly.
        previous = getattr(self, "base", None)
        reuse = False
        if for_display and candidate:
            try:
                reuse = self._matches_display(candidate)
            except (ValueError, RuntimeError):
                # A later callback may have damaged a device. Re-extract
                # and show INVALID using the usual repair path.
                pass
        try:
            if not reuse:
                held = self._from_history() if previous is not None else None
                self.base = held or (self.read() if self.free else
                                     snapshot(self.top, self.project, allow_damaged=previous is not None))
            self.placement = self.placements()
        except Exception:
            self._failed_extraction_bridge = self.probe_bridge
            raise
        self._failed_extraction_bridge = None
        self.dirty = False
        self.missing = self._intact = None
        from . import twisted, unconnected
        if previous is not None:
            self.base.take_checks(previous)
        self.issues = self.base.report(drc=True) + twisted.listing(self)
        self.notices = (device_edit.altered(self.base) + device_edit.extras(self.base)
                        + unconnected.listing(self))
        if hasattr(self.base, "device_fault"):
            # The missing contact leaves its diffusion unassigned. Check a
            # repair against the last intact state, including any other edits
            # made since then. Do not whitelist contact to arbitrary islands.
            self.base.repair_base = (self._sound or self.base if self.free else
                                     getattr(previous, "repair_base", previous))
        else:
            self._sound = self.base
        fault = getattr(self.base, "device_fault", None)
        if self.free:
            from . import open_edits
            fault = open_edits.last_seen(self)
            self.issues = open_edits.located(self, self.issues)
        else:
            self.drawn = None  # Too old to tell what the next edit changes.
        if fault:
            self.issues.insert(0, fault)

    def _require_idle(self):
        if self.view.is_transacting():
            raise ValueError("Finish the other edit first")

    @contextmanager
    def change(self, description):
        self._require_idle()
        self.check_scope()
        self.internal, left = True, False
        if self.parent:
            self.parent.rejected = ""
            self.parent.guard.internal_child = self.top.cell_index()
        try:
            self.view.transaction("Penguin " + description)
            try:
                yield
                self.check_scope()
                if self.free:
                    self.sync_project()  # The guard judges nothing, but it compares the schematic.
                elif self.guard.pending_internal:
                    # Capture before any validator can append to the approved
                    # edit, regardless of native callback registration order.
                    self.guard.prepare_geometry()
                # Outside a transaction, a new display layer clears KLayout's
                # Undo stack, e.g. for the first via or label on its layer.
                self.view.add_missing_layers()
            except BaseException:
                self.view.cancel_transaction()
                raise
            else:
                self.view.commit()
                # commit() returns normally even if a later native guard vetoed.
                if self.parent and self.parent.rejected:
                    raise ValueError(f"Parent {self.parent.top.name} · {self.parent.rejected}")
                if self.guard.vetoed:
                    raise ValueError(self.rejected or background_rejection() or "Layout edit rejected")
                left = self.free and self.passed
        finally:
            if self.parent:
                self.parent.guard.internal_child = None
            self.internal = False
            if not left:  # Else the dock extracts it like a native edit, and marks what is new.
                self.refresh()

    def update(self, incoming, selected_ids, renames=None):
        from . import eco, eco_nets
        self.refresh()
        disconnected = self.bridge and self.bridge.disconnected
        if self.bridge and self.bridge.modified:
            raise ValueError("Save Xschem before applying changes")
        if self.revision is not None and not str(self.revision).startswith(PREFIX):
            raise ValueError("Cell property 123 is already in use")
        selected_ids = set(selected_ids)
        aliases = eco_nets.plan(self, incoming, selected_ids, renames)
        enforce = self.holds_edits
        with self.change("update from Xschem"):
            if aliases:
                updated, after = eco_nets.apply(self, incoming, selected_ids, renames, aliases)
                faults = after.new_issues(self.base, enforce, all_blocking=True)
            else:
                updated = eco.apply(self.top, self.project, incoming, selected_ids, renames)
                if self.free:
                    from . import open_edits
                    after = open_edits.survey(self.top, updated)
                else:
                    after = snapshot(self.top, updated)
                    eco_nets.check_fixed(self.base, after, self.project)
                eco_nets.check_remaining(self, updated, after)
                faults = after.new_issues(self.base, enforce)
            if faults and not self.free:
                raise ValueError(faults[0].message)
            key = PREFIX + hashlib.sha256(json.dumps(updated, sort_keys=True).encode()).hexdigest()
            self.projects[key] = updated
            self.top.set_property(REVISION, key)
        # Only a committed review can retire a dead session, even when
        # discarding the wire left the revision key unchanged.
        if disconnected:
            self.bridge.close()
            self.bridge = None
