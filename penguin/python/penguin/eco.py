# SPDX-License-Identifier: GPL-3.0-or-later
"""Review and apply selected Xschem changes in a caller-owned editor transaction."""
from copy import deepcopy
from dataclasses import dataclass
import json

from . import device_copy, schematic as sch, staging, static_bind


_GROUPS = ("devices", "ports", "blocks")


@dataclass(frozen=True)
class Change:
    kind: str
    cell: str
    name: str
    detail: str
    old_name: str = ""
    group: str = ""
    fields: tuple = ()
    pin: str = ""

    @property
    def id(self):
        return json.dumps([self.cell, self.group, self.kind, self.old_name, self.name, self.pin, self.detail],
                          ensure_ascii=False, separators=(",", ":"))


def _cells(root):
    cells = {}
    def visit(project):
        name = project["cell"]
        if name not in cells:
            cells[name] = project
            for child in sch.children(project):
                visit(child)
    visit(root)
    return cells


def _items(project, group):
    return {item["name"]: item for item in project.get(group, ())}


def _matched(current, incoming):
    if current["cell"] != incoming["cell"] or current["pdk"] != incoming["pdk"]:
        raise ValueError("Select the same process and top cell to review changes")
    sch._validate(current)
    sch._validate(incoming)
    old, new = _cells(current), _cells(incoming)
    for name in sorted(old.keys() & new.keys()):
        yield name, old[name], new[name]


def rename_candidates(current, incoming):
    """Suggest possible matches. No candidate is applied without an explicit pair."""
    candidates = {}
    for cell, before, after in _matched(current, incoming):
        for group in _GROUPS:
            old, new = _items(before, group), _items(after, group)
            for name in sorted(old.keys() - new.keys()):
                item = old[name]
                choices = [n for n in new.keys() - old.keys() if item["kind"] == new[n]["kind"]]
                if choices:
                    signature = item.get("pins", item.get("net"))
                    candidates[cell, name] = sorted(choices, key=lambda n: (
                        new[n].get("pins", new[n].get("net")) != signature, n))
    return candidates


def _differences(cell, group, name, new_name, old, new):
    def edit(kind, detail, fields=(), pin=""):
        return Change(kind, cell, new_name, detail, name if new_name != name else "", group, fields, pin)
    if name != new_name:
        yield edit("rename", f"{name} → {new_name}", ("name",))
    if old["kind"] != new["kind"] or old.get("model") != new.get("model"):
        yield edit("replace", f"{old.get('model', old['kind'])} → {new.get('model', new['kind'])}")
        return
    if group == "blocks" and old["project"]["cell"] != new["project"]["cell"]:
        yield edit("replace", f"{old['project']['cell']} → {new['project']['cell']}")
        return
    if group == "ports" and old["net"] != new["net"]:
        yield edit("port", f"{old['net']} → {new['net']}", ("net",))
    left, right = old.get("pins", {}), new.get("pins", {})
    if group == "blocks" and left.keys() != right.keys():
        # A stable child port ID distinguishes a formal rename from pin
        # removal/addition. Keep independent formals independently selectable.
        ports = _items(new["project"], "ports")
        left, right = dict(left), dict(right)
        for uid, port in _items(old["project"], "ports").items():
            if uid not in ports or ports[uid]["kind"] != port["kind"]:
                continue
            source, target = port["net"], ports[uid]["net"]
            if source not in right and target not in left:
                actual, latest = left.pop(source), right.pop(target)
                yield edit("formal", f"{source} → {target}  ({actual} → {latest})", (target,), source)
    if left.keys() != right.keys():
        yield edit("pins", f"{sorted(left)} → {sorted(right)}", ("pins",))
    else:
        for pin in sorted(left):
            if left[pin] != right[pin]:
                yield edit("pin", f"{pin}  {left[pin]} → {right[pin]}", pin=pin)
    for kind, defaults in (("parameters", {"w": None, "l": None, "nf": 1, "m": 1}),
                           ("orientation", {"rotation": 0, "mirror": False}), ("array", {"array": None})):
        fields = tuple(k for k, default in defaults.items() if old.get(k, default) != new.get(k, default))
        if fields:
            detail = ", ".join(f"{k} {old.get(k, defaults[k])} → {new.get(k, defaults[k])}" for k in fields)
            yield edit(kind, detail, fields)


def diff(current, incoming, renames=None):
    """List changes once per cell. renames maps (cell, old_name) to new_name."""
    aliases = dict(renames or {})
    changes = []
    for cell, before, after in _matched(current, incoming):
        for group in _GROUPS:
            old, new = _items(before, group), _items(after, group)
            paired = set()
            for name, item in old.items():
                target = aliases.pop((cell, name), name)
                if target != name and (name in new or target in old or target not in new or target in paired):
                    raise ValueError(f"{cell}/{name}: ambiguous or invalid rename to {target}")
                if target not in new:
                    changes.append(Change("remove", cell, name, item["kind"], group=group))
                else:
                    paired.add(target)
                    changes.extend(_differences(cell, group, name, target, item, new[target]))
            for name, item in new.items():
                if name not in paired:
                    changes.append(Change("add", cell, name, item["kind"], group=group))
    if aliases:
        raise ValueError("Unknown rename source")
    return changes


def _merge(current, incoming, changes, selected):
    old, new = _cells(current), _cells(incoming)
    merged = {cell: dict(spec) for cell, spec in new.items()}
    for cell, spec in merged.items():
        if cell not in old:
            continue
        for group in _GROUPS:
            items = deepcopy(_items(old[cell], group))
            latest = _items(new[cell], group)
            for change in changes:
                if change.cell != cell or change.group != group or change.id not in selected:
                    continue
                name = change.old_name or change.name
                if change.kind == "remove":
                    del items[name]
                elif change.kind == "add":
                    items[name] = deepcopy(latest[name])
                elif change.kind == "replace":
                    kept = items[name]["name"]
                    items[name] = dict(deepcopy(latest[change.name]), name=kept)
                elif change.kind == "formal":
                    pins = items[name]["pins"]
                    pins[change.fields[0]] = pins.pop(change.pin)
                elif change.pin:
                    items[name]["pins"][change.pin] = latest[change.name]["pins"][change.pin]
                else:
                    target = latest[change.name]
                    for key in change.fields:
                        if key in target:
                            items[name][key] = deepcopy(target[key])
                        else:
                            items[name].pop(key, None)
            spec[group] = list(items.values())
    # Relink repeated definitions, including one child used by several parents.
    for spec in merged.values():
        spec["blocks"] = [dict(b, project=merged.get(b["project"]["cell"], b["project"]))
                          for b in spec.get("blocks", [])]
    result = merged[incoming["cell"]]
    result["pending"] = [change.id for change in changes if change.id not in selected]
    sch.mark_globals(result, sch.global_names(current) | sch.global_names(incoming))
    sch._validate(result)
    return result


def _units(spec):
    for uid, d, _ in sch._devices(spec):
        yield uid, d, uid.rsplit(":", 1)[-1]
    for b in spec.get("blocks", []):
        yield sch._uid(b["name"], "block"), b, "block"


def _rebind(cell, old, updated, renames, orientations):
    def new_id(name, index):
        return sch._uid(renames.get((cell.name, name), name), index)
    new = {uid: d for uid, d, _ in _units(updated)}
    retained = set()
    existing = sch._instances(cell, old)
    for uid, item, index in _units(old):
        inst = existing[uid]
        target = new_id(item["name"], index)
        if target not in new:
            if index != "block" and device_copy.is_copy(inst):
                raise ValueError(f"{item['name']}: removal would discard the editable copy. "
                                 "Keep this device or regenerate in a separate layout.")
            inst.delete()
            continue
        if target in retained:
            raise ValueError(f"{cell.name}: duplicate placement for {target}")
        retained.add(target)
        if (cell.name, item["name"]) in orientations:
            inst.trans = sch.pya.Trans(inst.trans.disp) * sch._orientation(new[target])
        if target != uid:
            if index == "block":
                inst.set_property(sch._ID, target)
            elif "fixed_masters" in old:
                static_bind.assign(inst, target)
            else:
                device_copy.rebind(inst, target)

    ports = {sch._uid(p["name"], "port"): new_id(p["name"], "port") for p in old["ports"]}
    expected = {sch._uid(p["name"], "port") for p in updated["ports"]}
    for layer in (*sch.TECH.labels.values(), sch._M1):
        index = cell.layout().find_layer(*layer)
        if index is None:
            continue
        for shape in list(cell.shapes(index).each()):
            uid = shape.property(sch._ID)
            if uid in ports:
                if ports[uid] not in expected:
                    shape.delete()
                elif ports[uid] != uid:
                    shape.set_property(sch._ID, ports[uid])
    return new.keys() - retained


def apply(top, current, incoming, selected_ids, renames=None):
    """Apply approved edits, keeping unaffected placements and hand routing.

    Use within a transaction and cancel it on exception or physical rejection.
    The caller must not sign off a project carrying any pending change IDs.
    """
    if sch.stale(incoming) or incoming.get("pending"):
        raise ValueError("Read the latest complete schematic before applying changes")
    changes = diff(current, incoming, renames)
    selected = set(selected_ids)
    ids = {change.id for change in changes}
    if selected - ids:
        raise ValueError("Selection is out of date. Review the changes again")
    updated = deepcopy(incoming) if ids == selected else _merge(current, incoming, changes, selected)
    sch.anchors(top, current)
    accepted = [c for c in changes if c.id in selected]
    renamed = {(c.cell, c.old_name): c.name for c in accepted if c.kind == "rename"}
    orientations = {(c.cell, c.old_name or c.name) for c in accepted if c.kind == "orientation"}
    if "fixed_masters" in current:
        static_bind.carry_forward(current, updated, accepted, renamed)
    # Only additions in existing definitions need placement. A brand new
    # block is staged as a unit with its generated internals already placed.
    additions = []
    for name, old, new in _matched(current, updated):
        cell = top if name == current["cell"] else top.layout().cell(name)
        added = _rebind(cell, old, new, renamed, orientations)
        if added:
            additions.append((cell, new, added))
    sch.apply(top, updated)
    for cell, spec, added in additions:
        staging.stage(cell, spec, added)
    return updated
