# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind an imported layout to a schematic, as the dock of older versions did.

The dock no longer offers it (#193). Designs bound before still open and keep
their checks, and the tests of those checks need such designs.
"""
from uuid import uuid4

from penguin import device_copy, editor, schematic as sch, ui, verify
from penguin.static_bind import FIXED, assign, check, ports
from penguin.static_bind import _key, _layout, _leaf, _modified
from penguin.static_ports import LANDING, _landing, _stamp, label_layer


class ReviewMetal(ValueError):
    def __init__(self, project, modified, mapping, revision, extracted, instances):
        self.approval = revision, sorted(mapping.items()), modified
        changes = [f"{label} ({mapping[uid][0]})" for uid, _, label in sch._devices(project) if uid in modified]
        self.candidates = []
        for uid, device, label in sch._devices(project):
            if uid in extracted:
                inst = instances[uid]
                dbu = inst.cell.layout().dbu
                nf = device.get("nf", 1)
                detail = f"{device['model']} nf={nf} W/finger={device['w']/nf:g} L={device['l']:g} µm"
                pins = [f"{pin}={device['pins'][pin.split('[', 1)[0]]} @ {(inst.cplx_trans * pt).to_dtype(dbu)}"
                        for pin, pt in extracted[uid].items()]
                self.candidates.append(f"{project['cell']}/{inst.cell.name} {inst.trans.to_dtype(dbu)} → "
                                       f"{label} · {detail} · {sch.process.PORT_LAYER} (µm) " + "  ".join(pins))
        title = "Review extracted terminals and geometry" if extracted else f"Review modified {sch.process.PORT_LAYER}"
        super().__init__(title + " on " + ", ".join(changes) +
                         ". Confirm the changes and bind again. Run DRC + LVS after binding.")


def _prepare(top, fixed, ports):
    """Record the reviewed local metal, never the entire connected routing net."""
    records = {}
    for label, pad in ports.values():
        if pad is None:
            p = label.text.trans.disp
            records[label.text_string] = dict(layer=label_layer(top, label), dbu=top.layout().dbu,
                                              point=[p.x, p.y], footprint=str(_landing(top, label)))
    if records:
        fixed["fixed_ports"] = records


def _assign(fixed, ports):
    """Only called inside the same native transaction as device assignment."""
    for uid, (label, pad) in ports.items():
        label.set_property(sch._ID, uid)
        if pad is not None:
            pad.set_property(sch._ID, uid)
        else:
            net = label.text_string
            label.set_property(LANDING, _stamp(net, fixed["fixed_ports"][net]))


def inspect(ed, project):
    if ed.view.is_transacting():
        raise ValueError("Finish the current edit before binding devices")
    ed.sync_project()
    top = ed.top
    if ed.project or ed.parent or (top.property(editor.REVISION) is not None
                                   and not str(ed.revision).startswith(editor.PREFIX + "released:")):
        raise ValueError("Bind devices requires an unlinked layout with no schematic revision")
    _layout(top, project)
    if sch.stale(project) or project.get("pending"):
        raise ValueError("Schematic changed. Reload the saved schematic before binding.")
    instances = {}
    for inst in top.each_inst():
        _leaf(inst)
        if any(inst.property(k) is not None for k in (sch._ID, FIXED, device_copy.ORIGIN)):
            raise ValueError(f"{inst.cell.name}: existing instance properties conflict with binding")
        if _key(inst) in instances:
            raise ValueError(f"{inst.cell.name}: ambiguous coincident instances")
        instances[_key(inst)] = inst
    expected = sum(1 for _ in sch._devices(project))
    if len(instances) != expected:
        raise ValueError(f"Expected {expected} device instances, found {len(instances)}. "
                         "Every device and occurrence must be paired exactly once.")
    return instances, ports(top, project)


def apply(ed, project, mapping, revision, *, metal_approval=None, confirm_ports=False, reverse=()):
    instances, ports = inspect(ed, project)
    if verify.revision(ed.top) != revision:
        raise ValueError("Layout changed. Reload the device list and review the pairings.")
    if set(mapping) != {uid for uid, _, _ in sch._devices(project)}:
        raise ValueError("Pair every schematic device before applying")
    if len(set(mapping.values())) != len(mapping) or set(mapping.values()) != set(instances):
        raise ValueError("Pair each layout occurrence exactly once")
    fixed = dict(project, fixed_masters={uid: key[0] for uid, key in mapping.items()})
    paired = {uid: instances[key] for uid, key in mapping.items()}
    modified, extracted = _modified(project, paired, reverse)
    if set(reverse) - extracted.keys():
        raise ValueError("Reverse source/drain only for extracted devices")
    if extracted:
        fixed["fixed_terminals"] = {uid: uid in reverse for uid in extracted}
    if modified:
        review = ReviewMetal(project, modified, mapping, revision, extracted, paired)
        if metal_approval != review.approval:
            raise review
        fixed["fixed_metal"] = modified
    if any(pad is None for _, pad in ports.values()) and confirm_ports is not True:
        raise ValueError("Confirm the listed nonstandard port landings before binding.")
    _prepare(ed.top, fixed, ports)
    sch._validate(fixed)
    ed.refresh()
    key = editor.PREFIX + "fixed:" + uuid4().hex
    try:
        with ed.change("bind existing devices"):
            for uid, occurrence in mapping.items():
                assign(instances[occurrence], uid)
            _assign(fixed, ports)
            # Enforce geometry, contact and electrical ownership even when the
            # user has disabled native edit protection. Opens remain routable.
            after = editor.snapshot(ed.top, fixed)
            for fault in after.report():
                if fault.rule != "OPEN":
                    raise ValueError(fault.message)
            if sch.stale(fixed):
                raise ValueError("Schematic changed during binding. Reload and try again.")
            ed.projects[key] = fixed
            ed.top.set_property(editor.REVISION, key)
    finally:
        # A later native guard may have vetoed publication during commit.
        if ed.top.property(editor.REVISION) != key:
            ed.projects.pop(key, None)


def release(ed, revision):
    """Remove only the tags assigned by Bind. Keep routes and unrelated properties."""
    ed.sync_project()
    if (not ed.project or "fixed_masters" not in ed.project or ed.parent
            or ed.view.is_transacting() or verify.revision(ed.top) != revision):
        raise ValueError("Finish editing and reopen Bind devices to review the fixed layout")
    instances = sch._instances(ed.top, ed.project)
    check(ed.top, ed.project, instances)
    labels = ports(ed.top, ed.project)
    # GDS drops cell properties. In that case None already identifies the
    # loaded project in native history, so use a distinct detached revision.
    key = None if ed.projects.get(None) is None else editor.PREFIX + "released:" + uuid4().hex
    with ed.change("release fixed devices"):
        for inst in instances.values():
            inst.delete_property(FIXED)
            inst.delete_property(sch._ID)
        for label, pad in labels.values():
            label.delete_property(sch._ID)
            if pad is None:
                label.delete_property(LANDING)
            else:
                pad.delete_property(sch._ID)
        ed.projects[key] = None
        if key is None:
            ed.top.delete_property(editor.REVISION)
        else:
            ed.top.set_property(editor.REVISION, key)


class Review:
    """Pair the devices of a schematic with the instances of an attached layout."""

    def __init__(self, ed, source):
        self.ed, self.project = ed, sch.read(source)
        instances, self.ports = inspect(ed, self.project)
        self.revision = verify.revision(ed.top)
        self.keys, self.rows = sorted(instances), list(sch._devices(self.project))
        self.mapping, self.reversed, self.approval, self.candidates = {}, set(), None, []

    def pair(self, poses, reverse=False, swap=False):
        """``poses`` gives the placement of each device. ``swap`` exchanges two of them."""
        found = {uid: next(key for key in self.keys if key[1] == poses[uid]) for uid, _, _ in self.rows}
        if swap:
            a, b = found
            found[a], found[b] = found[b], found[a]
        self.mapping, self.reversed = found, set(found) if reverse else set()

    def bind(self, metal=False, ports=False):
        """Return the reason of a refusal. ``metal`` approves exactly what the last one listed."""
        try:
            apply(self.ed, self.project, self.mapping, self.revision, confirm_ports=ports, reverse=self.reversed,
                  metal_approval=self.approval if metal else None)
        except ReviewMetal as review:
            self.approval, self.candidates = review.approval, review.candidates
            return str(review)
        except ValueError as exc:
            return str(exc)
        ui.panel.bind(self.ed)
        return ""
