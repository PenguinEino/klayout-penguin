# SPDX-License-Identifier: GPL-3.0-or-later
"""A net rename may change identities, never topology or conductor ownership."""
from collections import Counter, defaultdict

from . import eco, editor, manual, open_edits, schematic, taps


def _connections(project, pairs=None):
    pairs = pairs or {}
    uses = defaultdict(set)
    for key in ("devices", "blocks", "ports"):
        for item in project.get(key, ()):
            pins = {"": item["net"]} if key == "ports" else item["pins"]
            name = pairs.get((key, item["name"]), item["name"])
            for pin, net in pins.items():
                uses[net].add((key, name, pin))
    return uses


def _project_aliases(project, local):
    """Expand one definition's private names into each *actual* parent scope."""
    result = {}
    affected = set()

    def visit(spec):
        cell = spec["cell"]
        if cell in result:
            return result[cell]
        names = dict(local.get(cell, {}))
        for block in spec.get("blocks", ()):
            child = block["project"]
            projected = visit(child)
            if child["cell"] in affected:
                affected.add(cell)
            for old, new in projected.items():
                # A formal rename stops at the interface. Still check every
                # ancestor for changes to transformed terminal identities.
                if old in block["pins"]:
                    continue
                if new in block["pins"]:
                    raise ValueError(f"{cell}: review changed child ports separately")
                if old in child.get("globals", ()):
                    raise ValueError(f"{cell}: review the changed .GLOBAL net {old} separately")
                source = schematic._parent_net(block, old)
                if source in names:
                    raise ValueError(f"{cell}: ambiguous net {source}")
                names[source] = schematic._parent_net(block, new)
        if len(set(names.values())) != len(names):
            raise ValueError(f"{cell}: conflicting rename targets")
        if names:
            affected.add(cell)
        result[cell] = names
        return names

    visit(project)
    return {cell: names for cell, names in result.items() if cell in affected}


def _check_scope(top, specs, aliases):
    # Retagging one shared master changes every occurrence, including those
    # outside the current root. Only declared placements have a known mapping.
    layout = top.layout()
    for cell, names in aliases.items():
        master = layout.cell(cell)
        for index in master.each_parent_cell():
            parent = layout.cell(index)
            if parent.name not in aliases:
                raise ValueError(f"{cell}: shared outside this design. Make a private copy first")
            allowed = {schematic._uid(b["name"], "block") for b in specs[parent.name].get("blocks", ())
                       if b["project"]["cell"] == cell}
            for inst in parent.each_inst():
                if inst.cell_index == master.cell_index() and inst.property(schematic._ID) not in allowed:
                    raise ValueError(f"{cell}: unlinked use in {parent.name}. Review before renaming")
        ports = {schematic._uid(p["name"], "port"): p["net"] for p in specs[cell]["ports"]}
        for layer, shapes in editor.layers(master, editor.LABELS):
            for label in shapes.each(editor.pya.Shapes.STexts):
                port = ports.get(label.property(schematic._ID))
                if port and layer == schematic.process.PORT_LAYER and schematic.spice.same_name(port, label.text_string):
                    continue
                if label.text_string in names.values():
                    raise ValueError(f"{label.text_string}: net name already in use in {cell}")
                if label.text_string not in names:
                    continue
                if not manual.is_manual(label) or len(label.properties()) != 1:
                    raise ValueError(f"{label.text_string}: review the existing external label before renaming")


def port_groups(current, incoming, changes):
    """Dependencies by stable port ID, including each direct caller definition."""
    specs, latest = eco._cells(current), eco._cells(incoming)
    for row in changes:
        if row.kind != "port" or row.cell == current["cell"]:
            continue
        cell = row.cell
        old = eco._items(specs[cell], "ports")[row.old_name or row.name]["net"]
        new = eco._items(latest[cell], "ports")[row.name]["net"]
        pairs = {(c.group, c.old_name): c.name for c in changes
                 if c.cell == cell and c.kind == "rename"}
        before = _connections(specs[cell], pairs)
        after = _connections(latest[cell])
        pins = {c.id for c in changes if c.cell == cell and c.kind in ("pin", "port")
                and (c.group, c.name, c.pin) in before[old]}
        valid = (old not in after and new not in before and before[old] == after[new]
                 and len(pins) == len(before[old]) and not row.old_name)
        callers = set()
        for parent, spec in specs.items():
            for block in spec.get("blocks", ()):
                if block["project"]["cell"] != cell:
                    continue
                name = block["name"]
                target = eco._items(latest.get(parent, {}), "blocks").get(name)
                rows = [c for c in changes if c.cell == parent and c.name == name
                        and c.kind == "formal" and c.pin == old and c.fields == (new,)]
                valid = (valid and len(rows) == 1 and target is not None
                         and target["project"]["cell"] == cell
                         and target["pins"].get(new) == block["pins"][old])
                callers.update(c.id for c in rows)
        yield cell, old, new, pins | callers, valid and bool(callers)


def plan(ed, incoming, selected_ids, renames):
    """Match complete terminal sets per definition before examining physical owners."""
    current = ed.project
    changes = eco.diff(current, incoming, renames)
    selected = {c.id for c in changes if c.id in selected_ids}
    managed = {a.net for a in ed.base.anchors if a.label == "wire" or a.label.startswith("label.")}
    managed.update(a.net for a in ed.base.witnesses)
    occupied = set(schematic.nets(current)) | {a.net for a in ed.base.anchors} | managed
    # The label of a port may differ from it in case. It does not occupy that name.
    ports = {schematic._uid(p["name"], "port") for p in current["ports"]}
    occupied.update(s.text_string for _, shapes in editor.layers(ed.top, editor.LABELS)
                    for s in shapes.each(editor.pya.Shapes.STexts) if s.property(schematic._ID) not in ports)
    specs, latest = eco._cells(current), eco._cells(incoming)
    # diff validates one-to-one pairs and reports pin rows under the new
    # name, even when the user defers the instance rename itself.
    devices = [c for c in changes if c.kind == "rename" and c.group == "devices"]
    groups = {c.id for c in devices if c.id in selected}
    local = defaultdict(dict)
    for cell, old, new, ids, valid in port_groups(current, incoming, changes):
        if not ids & selected:
            continue
        if not valid:
            raise ValueError(f"{cell}/{old}: conflicting port identity or rewire. Review all callers")
        if ids - selected:
            raise ValueError(f"{cell}/{old}: select all related port and pin changes together")
        groups.update(ids)
        local[cell][old] = new
    if any(c.kind == "formal" and c.id in selected and c.id not in groups for c in changes):
        raise ValueError("Review all callers before changing child ports")
    for cell in sorted(specs.keys() & latest.keys()):
        old_spec, new_spec = specs[cell], latest[cell]
        pairs = {(c.group, c.old_name): c.name for c in devices if c.cell == cell}
        before, after = _connections(old_spec, pairs), _connections(new_spec)
        targets = {frozenset(after[name]): name for name in after.keys() - before.keys()}
        for old in sorted(before.keys() - after.keys()):
            new = targets.get(frozenset(before[old]))
            if not new or (cell != current["cell"] and any(k == "ports" for k, _, _ in before[old])):
                continue
            group = {c.id for c in changes if c.cell == cell and c.kind in ("pin", "port")
                     and (c.group, c.name, c.pin) in before[old]}
            if not group & selected:
                continue
            if group - selected or len(group) != len(before[old]):
                if cell == current["cell"] and new in occupied:
                    raise ValueError(f"{new}: net name already in use. Review the existing assignment first")
                if cell != current["cell"] or {old, new} & managed:
                    raise ValueError(f"{old} → {new}: select all related port and pin changes together")
                continue
            groups.update(group)
            local[cell][old] = new
    if not local:
        return {}
    aliases = _project_aliases(current, local)
    for new in aliases[current["cell"]].values():
        if new in occupied:
            raise ValueError(f"{new}: net name already in use. Review the existing assignment first")
    if selected != groups:
        if len(aliases) > 1 or managed.intersection(aliases[current["cell"]]):
            raise ValueError("Apply the routed net's port and pin changes separately before other edits")
        return {}
    _check_scope(ed.top, specs, aliases)
    return aliases


def check_fixed(before, after, project):
    """A changed schematic pin can rebind its own landing, never a retained wire."""
    # Both snapshots verified instance/port IDs via schematic.anchors. The ECO
    # generator never edits free shapes. Each connected piece has a single
    # physical owner set, including when covered by the reassigned pad.
    def describe(owners):
        return ", ".join(sorted(owners)) or "unassigned"

    def visit(cell, trans, spec):
        pieces, children = before._wires.cells[cell]
        _, current = after._wires.cells[cell]
        devices = {uid for uid, _, _ in schematic._devices(spec)} if spec else set()
        ports = {schematic._uid(p["name"], "port") for p in spec.get("ports", ())}
        blocks = {schematic._uid(b["name"], "block"): b["project"] for b in spec.get("blocks", ())}
        for layer, shapes in pieces.items():
            for _, poly, tag in shapes:
                if layer == schematic.process.PORT_LAYER and tag in ports:
                    continue
                point = trans * poly.point_hull(0)
                old = before.probe(layer, point)
                new = after.probe(layer, point)
                if (old == new or (len(new) == 1 and new < old)
                        or before.choices(layer, point) == after.choices(layer, point)):
                    continue  # unchanged, or repaired an existing short
                if len(new) > 1:
                    raise ValueError(f"Short: {describe(new)} on retained {layer} in {cell}")
                raise ValueError(f"Retained {layer} in {cell}: {describe(old)} → {describe(new)}. "
                                 "Review the wire before changing this pin")
        # A paired ID rename keeps its original master and transform.
        active = {(child, array) for child, array, _ in current}
        for child, array, uid in children:
            if uid not in devices and (child, array) in active:
                for step in array.each_cplx_trans():
                    visit(child, trans * step, blocks.get(uid, {}))

    visit(before._wires.root, editor.pya.ICplxTrans(), project)


def check_remaining(ed, updated, after):
    """An ordinary pin change cannot authorize adoption of a detached wire."""
    old, new = set(schematic.nets(ed.project)), set(schematic.nets(updated))
    for a in after.anchors:
        if a.net in old and a.net not in new:
            raise ValueError(f"{a.net}: review retained metal before removing or renaming this net")
    for a in ed.base.anchors:
        if a.net in new and a.net not in old:
            raise ValueError(f"{a.net}: review the existing assignment before adding this net")


def _renamed(anchor, aliases):
    return anchor._replace(net=aliases.get(anchor.net, anchor.net), other=aliases.get(anchor.other, anchor.other))


def _device_labels(spec, renamed, prefix=""):
    """Expand selected device pairs at every occurrence, including parallel units."""
    for _, device, label in schematic._devices(spec):
        name = device["name"]
        target = renamed.get((spec["cell"], name))
        if target:
            yield prefix + label, prefix + target + label[len(name):]
    for block in spec.get("blocks", ()):
        yield from _device_labels(block["project"], renamed, prefix + block["name"] + "/")


def _port_labels(spec, aliases, prefix=""):
    names = aliases.get(spec["cell"], {})
    for port in spec["ports"]:
        old = port["net"]
        if old in names:
            yield prefix + "port." + old, prefix + "port." + names[old]
    for block in spec.get("blocks", ()):
        yield from _port_labels(block["project"], aliases, prefix + block["name"] + "/")


def _check(before, after, aliases, labels, devices, ports):
    expected = Counter()
    for anchor in before.given:
        updated = _renamed(anchor, aliases)
        if anchor.label in ports:
            updated = updated._replace(label=ports[anchor.label])
        device, sep, terminal = anchor.label.rpartition(".")
        if sep and device in devices:
            updated = updated._replace(label=devices[device] + sep + terminal)
        expected[updated] += 1
    # An equal child-local label remains unchanged even when the corresponding
    # formal maps to the renamed parent net. Rewrite only attested manual labels.
    for anchor, text in labels:
        expected[anchor] -= 1
        expected[anchor._replace(label="label." + text)] += 1
    if (expected != Counter(after.given)
            or Counter(_renamed(a, aliases) for a in before.witnesses) != Counter(after.witnesses)
            or any(not (r ^ after.layers[k]).is_empty() for k, r in before.layers.items())):
        raise ValueError("Unexpected geometry, terminal or tap change during net rename")
    for old in before._groups:
        new = aliases.get(old, old)
        for layer in before.tech.routing:
            if not (before.region(old, layer) ^ after.region(new, layer)).is_empty():
                raise ValueError(f"Retained {layer} ownership changed on {old}")


def _retag(top, aliases):
    for layer, shapes in editor.layers(top, {k: editor.LAYERS[k] for k in editor.ROUTING}):
        for shape in list(shapes.each()):
            old = editor.tag(shape, editor.NET)
            if old not in aliases:
                continue
            new = aliases[old]
            props = shape.properties()
            props[editor.NET] = editor.PREFIX + new
            shape.set_properties(props)
    labels = []
    for layer, shapes in editor.layers(top, editor.LABELS):
        for label in list(shapes.each(editor.pya.Shapes.STexts)):
            old = label.text_string
            if old not in aliases:
                continue
            # sch.apply has updated the generated port labels, except for a change of case.
            if label.property(schematic._ID) is not None and schematic.spice.same_name(old, aliases[old]):
                label.text_string = aliases[old]
                continue
            if not manual.is_manual(label) or len(label.properties()) != 1:
                raise ValueError(f"{old}: review the existing external label before renaming")
            labels.append((editor.Anchor(aliases[old], layer, label.text.trans.disp.to_p(), "label." + old), aliases[old]))
            label.text_string = aliases[old]
            label.set_property(manual.MANUAL, manual.PREFIX + aliases[old])
    for inst in list(top.each_inst()):
        tap = taps.identity(inst)
        if tap and tap[1] in aliases:
            inst.set_property(taps.PROPERTY, taps._encoded(tap[0], aliases[tap[1]]))
    return labels


def _snapshots(ed, project, aliases, base=None):
    specs = eco._cells(project)
    read = open_edits.survey if ed.free else editor.snapshot
    return {name: (base if base is not None and name == project["cell"]
                   else read(ed.top.layout().cell(name), specs[name])) for name in aliases}


def apply(ed, incoming, selected_ids, renames, aliases):
    before = _snapshots(ed, ed.project, aliases, ed.base)
    for name, state in before.items():
        targets = set(aliases[name].values())
        if any(a.net in targets for a in (*state.anchors, *state.witnesses, *state.unknown_labels)):
            raise ValueError(f"{name}: net name already in use")
        for a in state.anchors:
            if a.net in aliases[name] and state.probe(a.layer, a.point) != {a.net}:
                raise ValueError(f"{a.net}: resolve missing or conflicting ownership before renaming")
    # Only selected pairs may change physical terminal labels. Pending pairs
    # participate in matching, but their layout identities must stay intact.
    renamed = {}
    if renames:
        renamed = {(c.cell, c.old_name): c.name for c in eco.diff(ed.project, incoming, renames)
                   if c.id in selected_ids and c.kind == "rename" and c.group == "devices"}
    specs_before = eco._cells(ed.project)
    updated = eco.apply(ed.top, ed.project, incoming, selected_ids, renames)
    specs = eco._cells(updated)
    labels = {}
    # _project_aliases visits children first. Label strings are local even
    # though the net seen by a parent is qualified by its instance path.
    for name, names in aliases.items():
        cell = ed.top.layout().cell(name)
        local = _retag(cell, names)
        instances = schematic._instances(cell, specs[name])
        for block in specs[name].get("blocks", ()):
            child = labels.get(block["project"]["cell"], ())
            trans = instances[schematic._uid(block["name"], "block")].cplx_trans
            for anchor, text in child:
                local.append((anchor._replace(point=trans * anchor.point,
                                              net=schematic._parent_net(block, anchor.net)), text))
        labels[name] = local
    after = _snapshots(ed, updated, aliases)
    for name, names in aliases.items():
        devices = dict(_device_labels(specs_before[name], renamed)) if renamed else {}
        ports = dict(_port_labels(specs_before[name], aliases))
        _check(before[name], after[name], names, labels[name], devices, ports)
    return updated, after[updated["cell"]]
