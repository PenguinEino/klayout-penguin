# SPDX-License-Identifier: GPL-3.0-or-later
"""Hand edits on device layers: devices of the schematic and extra ones.

The process adapter decides what forms a device and which edit changes it.
The first change of a schematic device is refused with a warning. The next one
marks its instance and passes. The mark is an instance property, so Undo and
saving treat it like the edit itself. LVS compares the changed device.
"""
from . import schematic
from .tech import Violation, pya
from .wording import pick


CHANGED = 115
_MARK = "penguin:changed"


def changed(inst):
    return inst.property(CHANGED) == _MARK


def release(top, project, keys):
    """Mark devices whose change the user has confirmed, in the open transaction."""
    def visit(cell, spec):
        bound = schematic._instances(cell, spec)
        for uid, _, _ in schematic._devices(spec):
            if (cell.name, uid) in keys and uid in bound and not changed(bound[uid]):
                bound[uid].set_property(CHANGED, _MARK)
        for block in spec.get("blocks", []):
            inst = bound.get(schematic._uid(block["name"], "block"))
            if inst is not None:
                visit(inst.cell, block["project"])
    if project and keys:
        visit(top, project)


def own_form(top, project, keys):
    """Instances, by key, of those devices whose cell is still the one that the schematic asks for."""
    found = {}

    def visit(cell, spec):
        bound = schematic._instances(cell, spec)
        for uid, device, _ in schematic._devices(spec):
            inst = bound.get(uid)
            if ((cell.name, uid) in keys and inst is not None
                    and schematic.is_plain(inst, device) and schematic.matches_plain(inst.cell, device)):
                found[cell.name, uid] = inst
        for block in spec.get("blocks", []):
            inst = bound.get(schematic._uid(block["name"], "block"))
            if inst is not None:
                visit(inst.cell, block["project"])
    if project and keys:
        visit(top, project)
    return found


def alone(top, process, bodies, keys):
    """Those of the devices whose masks no other shape changes, at any of their places."""
    placed = {}
    for entry in bodies._placed:
        placed.setdefault(bodies.keys[entry[0]], []).append(entry)

    def clean(entry):
        body = bodies.body(entry)
        for layer in process.device_layers:
            index = top.layout().find_layer(*process.tech.layers[layer])
            if index is None:
                continue
            here = pya.Region(top.begin_shapes_rec_touching(index, entry[3]))
            if process.changes_device(layer, here.merged() - body.get(layer, pya.Region()), body):
                return False
        return True
    return {key for key in keys if key in placed and all(map(clean, placed[key]))}


class Bodies:
    """The drawn masks of every device in the schematic, at every occurrence.

    Masks are copied once per device cell and transformed only on demand.
    """
    def __init__(self, top, project, process):
        self.process = process
        self._masks, self._placed, self._sum, self._kept = {}, [], {}, {}
        self._unbound = []  # (key, place) of instances that stand for nothing in the schematic
        self.keys, self.marked = {}, set()  # by label
        self._poses = {}
        self._visit(top, project, "", pya.ICplxTrans())

    def _copy(self, cell):
        key = cell.cell_index()
        if key not in self._masks:
            layout, masks = cell.layout(), {}
            for k in self.process.device_layers:
                index = layout.find_layer(*self.process.tech.layers[k])
                if index is not None:
                    region = pya.Region(cell.begin_shapes_rec(index)).merged()
                    if not region.is_empty():
                        masks[k] = region
            bounds = pya.Box()
            for region in masks.values():
                bounds += region.bbox()
            self._masks[key] = masks, bounds
        return key

    def _visit(self, cell, spec, prefix, trans):
        unbound = []
        bound = schematic._instances(cell, spec, unbound=unbound)
        for uid, _, label in schematic._devices(spec):
            if uid not in bound:
                continue
            inst = bound[uid]
            key = self._copy(inst.cell)
            place = trans * inst.cplx_trans
            self.keys[prefix + label] = cell.name, uid
            self._poses[prefix + label] = key, place
            if changed(inst):
                self.marked.add(prefix + label)
            self._placed.append((prefix + label, key, place, place * self._masks[key][1]))
        for block in spec.get("blocks", []):
            uid = schematic._uid(block["name"], "block")
            if uid in bound:
                inst = bound[uid]
                self._visit(inst.cell, block["project"], prefix + block["name"] + "/", trans * inst.cplx_trans)
        for inst in unbound:
            if self._masks[self._copy(inst.cell)][0]:
                self._unbound += [(inst.cell_index, trans * t) for t in inst.cell_inst.each_cplx_trans()]

    def body(self, entry):
        _, key, place, _ = entry
        return {k: region.transformed(place) for k, region in self._masks[key][0].items()}

    def at_terminals(self, anchors, polygon):
        """The same island after a rigid move must still belong to every one of its original pins."""
        sites = []
        for pin in sorted(anchors, key=lambda a: (a.label, a.net)):
            name = pin.label.rpartition(".")[0]
            if name not in self._poses or name in self.marked:
                return None
            cell, pose = self._poses[name]
            if pose.mag != 1 or pose.angle % 90:
                return None
            # Extraction orders holes in layout coordinates. A quarter turn
            # can reverse that order, so sort the copy in device coordinates.
            local = polygon.transformed(pose.inverted())
            local.sort_holes()
            sites.append((pin.label, pin.net, self.keys[name], cell, local))
        return tuple(sites)

    def changed(self, layer, delta):
        """Labels of the unmarked devices that this difference on one layer changes."""
        box = delta.bbox()
        return [entry[0] for entry in self._placed
                if entry[0] not in self.marked and entry[3].touches(box) and self.process.changes_device(layer, delta, self.body(entry))]

    def edited(self, previous):
        """Labels whose own cell differs, e.g. after an edit inside the device."""
        old = {entry[0]: entry for entry in previous._placed}
        result, same = [], {}
        for label, key, *_ in self._placed:
            if label in self.marked or label not in old:
                continue
            pair = key, old[label][1]
            if pair not in same:
                a, b = self._masks[key][0], previous._masks[pair[1]][0]
                same[pair] = a.keys() == b.keys() and all((a[k] ^ b[k]).is_empty() for k in a)
            if not same[pair]:
                result.append(label)
        return result

    def region(self, layer):
        if layer not in self._sum:
            total = pya.Region()
            for entry in self._placed:
                _, key, place, _ = entry
                if layer in self._masks[key][0]:
                    total += self._masks[key][0][layer].transformed(place)
            self._sum[layer] = total.merged()
        return self._sum[layer]

    def protected(self, layer):
        """The same with every cell that is not bound. It may be an imported device of the schematic."""
        if layer not in self._kept:
            total = self.region(layer).dup()
            for key, place in self._unbound:
                if layer in self._masks[key][0]:
                    total += self._masks[key][0][layer].transformed(place)
            self._kept[layer] = total.merged()
        return self._kept[layer]


_NAMES = {"Diode": "ダイオード", "Diffusion resistor": "拡散抵抗", "Poly resistor": "ポリ抵抗", "Capacitor": "容量"}


def _fault(bodies, labels, layer, box):
    names = ", ".join(labels[:3]) + (" …" if len(labels) > 3 else "")
    return Violation("DEVICE", pick(f"回路図の素子 {names} が変わります。変えてよければ、同じ操作をもう一度してください",
                                    f"This edit changes {names}, a device of the schematic. "
                                    "Repeat it to change the device anyway"),
                     layer, box, devices=tuple(bodies.keys[label] for label in labels))


def _joined(bodies, changes, marked=()):
    """One fault for a whole edit, so that a single repetition confirms it."""
    labels, layer, box = [], "", pya.Box()
    for k, delta in changes:
        found = [label for label in bodies.changed(k, delta) if label not in marked]
        if found:
            layer = layer or k
            box += delta.bbox()
            labels += [label for label in found if label not in labels]
    return [_fault(bodies, labels, layer, box)] if labels else []


def faults(bodies, layer, delta):
    """Name the devices of the schematic that a drawing would change."""
    return [] if bodies is None or delta.is_empty() else _joined(bodies, [(layer, delta)])


def adding(work, layer, region):
    """Only new metal can change a bound device. Without one there is no area to compare."""
    if work.bodies is None:
        return []
    return faults(work.bodies, layer, region - work.layers[layer])


def since(previous, current, layers):
    """The same for a whole edit. Marks set together with it already count."""
    if previous.bodies is None:
        return []
    changes = ((k, current.layers[k] ^ previous.layers[k]) for k in layers)
    return _joined(previous.bodies, [(k, d) for k, d in changes if not d.is_empty()],
                   current.bodies.marked if current.bodies is not None else ())


def explain(top, project, previous, exc):
    """The changed devices, if a failed check of this layout comes from them."""
    found = _changes(top, project, previous)
    if not found:
        return None
    # Keep what the check found, e.g. the terminal that lost its contact.
    detail = getattr(exc, "fault", None)
    found = found._replace(message=f"{found.message} · {exc}")
    return found._replace(layer=detail.layer, box=detail.box, nets=detail.nets) if detail else found


def _changes(top, project, previous):
    if not project or previous.bodies is None:
        return None
    bodies = Bodies(top, project, previous.process)
    places = [[(label, str(place)) for label, _, place, _ in b._placed] for b in (previous.bodies, bodies)]
    if places[0] != places[1]:
        return None  # A bad position or a missing device is no change of its form.
    labels = bodies.edited(previous.bodies)
    if labels:
        entry = next(e for e in bodies._placed if e[0] == labels[0])
        return _fault(bodies, labels, "", entry[3])
    changes = []
    for layer in previous.process.device_layers:
        index = top.layout().find_layer(*previous.tech.layers[layer])
        now = pya.Region() if index is None else pya.Region(top.begin_shapes_rec(index))
        delta = now ^ previous.layers[layer]
        if not delta.is_empty():
            changes.append((layer, delta))
    return next(iter(_joined(previous.bodies, changes, bodies.marked)), None)


def confirmed(ed, fault):
    """Has the user already been warned about every device of this fault?"""
    return fault.rule == "DEVICE" and ed.warned.issuperset(fault.devices)


def unconfirmed(ed, found):
    return [f for f in found if not confirmed(ed, f)]


def warn(ed, fault):
    if fault is not None and fault.rule == "DEVICE":
        ed.warned.update(fault.devices)


def altered(physical):
    """List the devices that no longer follow the schematic for certain."""
    if physical.bodies is None:
        return []
    return [Violation("CHANGED", pick(f"回路図の素子 {label} は手で変えました。回路図と違う可能性があります。LVS で確認してください",
                                      f"{label} was changed by hand and may differ from the schematic. Check it with LVS"),
                      "", box)
            for label, _, _, box in physical.bodies._placed if label in physical.bodies.marked]


def extras(physical, r=None, near=None):
    """Devices drawn by hand that no schematic device stands for."""
    if physical.bodies is None:
        return []
    result = []
    for name, layer, region in physical.process.drawn_devices(r or physical.layers):
        if near is not None:
            region = region.interacting(near)
        if region.is_empty():
            continue
        for poly in region.not_interacting(physical.bodies.region(layer)).each_merged():
            result.append(Violation("EXTRA", pick(f"回路図にない素子 · {_NAMES.get(name, name)}。LVS で不一致になります",
                                                  f"Not in the schematic · {name}. LVS will report a mismatch"),
                                    layer, poly.bbox()))
    return result


def pending(work, layer, found):
    """Mark what another shape can still complete. It warns, but does not stop."""
    return [f._replace(later=True) if not f.blocking and work.process.awaits(f, {layer}, set()) else f
            for f in found]


def note(work, layer, region):
    """Announce a device that this drawing would add to the schematic's own."""
    if layer not in work.process.device_masks or work.bodies is None:
        return ""
    near = work.near(work.process.device_masks, region)
    near[layer] = (near[layer] + region).merged()
    found = extras(work, near, region)
    return " · " + found[0].message if found else ""


def check(work, layer, region, drc):
    """Judge a drawing on a device layer like the official deck."""
    if not region.strange_polygon_check().is_empty():
        return [Violation("INVALID", "Self-intersecting polygon", layer, region.bbox())], ""
    scope = work.process.scope_fault(layer, work.layers[layer] + region)
    found = ([scope] if scope else []) + adding(work, layer, region)
    found += work.device_shorts(layer, region)
    if drc:
        found += pending(work, layer, work.local_drc({layer: region}))
    return found, layer + note(work, layer, region)
