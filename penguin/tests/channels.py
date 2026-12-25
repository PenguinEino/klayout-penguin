# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire test circuits: two-layer channels on a row of exposed device ports.

Not a feature of Penguin any more (#193). It gives the tests a clean layout.

Use prepare only for explicit re-placement. For a fixed placement plan
open nets directly, then apply the checked routes in one transaction.
"""
from collections import defaultdict
from typing import NamedTuple

from penguin import editor, placement, schematic
from penguin.tech import pya


class Step(NamedTuple):
    net: str
    additions: dict
    description: str


def _metals(tech):
    landing = [k for k, _ in tech.landings.get("Via", ()) if k in tech.routing]
    vertical = schematic.process.PORT_LAYER
    if len(landing) != 2 or vertical not in landing:
        raise ValueError(f"{tech.name}: channel routing requires two metals connected by a via")
    landing.remove(vertical)
    return vertical, landing[0]


def _on_grid(n, grid):
    return -(-n // grid) * grid


def _hidden(project, loose=()):
    """The (block, net) pairs of .GLOBAL nets, which have no pin to wire to. loose ones stay unwired.

    The net has the name that this cell uses.
    """
    return {(b["name"], schematic._parent_net(b, n)) for b in project.get("blocks", []) for n in b["project"].get("globals", ())} - set(loose)


def prepare(top, project):
    """Place each block definition once, route children, expose top terminals."""
    if project.get("pending") or schematic.stale(project):
        raise ValueError("Reload the schematic before channel placement")
    tech = schematic.TECH
    lo, hi = _metals(tech)
    # Check the untouched hierarchy and take the common DBU rules once.
    # Routing a child can enlarge it beyond the old parent placement. Both
    # occurrences must be repositioned before extracting that parent again.
    initial = editor.snapshot(top, project)
    grid = initial.grid
    gap = _on_grid(round(tech.channel_gap_um / initial.dbu), grid)
    h = initial.rules[hi]
    pitch = _on_grid(h.width + h.space + initial.rules[lo].space, grid)
    visited, placements = set(), []

    def inspect(cell, spec):
        if cell.cell_index() in visited:
            return
        visited.add(cell.cell_index())
        layout = cell.layout()
        instances = schematic._instances(cell, spec)
        labels = schematic._ports(cell, spec)
        pads = {}
        for li in layout.layer_indexes():
            for shape in cell.shapes(li).each():
                uid = shape.property(schematic._ID)
                if uid in labels and li == layout.find_layer(*tech.layers[lo]) and shape.is_box():
                    pads[uid] = shape
                elif uid not in labels or li != layout.find_layer(*tech.labels[lo]) or not shape.is_text():
                    raise ValueError(f"{cell.name} already contains geometry. Use a fresh placement")
        if len(list(cell.each_inst())) != len(instances) or set(pads) != set(labels):
            raise ValueError(f"{cell.name}: expected only generated instances and ports")
        for child in schematic.children(spec):
            inspect(layout.cell(child["cell"]), child)
        for uid, device, label in schematic._devices(spec):
            if schematic.is_plain(instances[uid], device):
                raise ValueError(f"{label} is a PCell of the PDK without a well, a tap and a gate contact. "
                                 "Draw them and the wires by hand")
        placements.append((cell, spec, labels, pads, instances))

    inspect(top, project)
    for cell, *_ in placements:
        if set(cell.each_parent_cell()) - visited:
            raise ValueError(f"{cell.name} is shared outside this design. Make a private copy first")

    for cell, spec, labels, pads, instances in placements:
        # Put the ports in their own columns. The next level can extend a
        # stem in either direction without entering a neighboring device.
        x = 0
        for uid, label in labels.items():
            delta = pya.Point(x, 0) - pads[uid].box.center()
            label.transform(pya.Trans(delta))
            pads[uid].transform(pya.Trans(delta))
            x += pitch
        for inst in instances.values():
            box = inst.bbox()
            delta = pya.Trans(_on_grid(x + gap - box.left, grid), -box.bottom)
            inst.trans = delta * inst.trans
            x = inst.bbox().right
        placed = editor.snapshot(cell, spec)
        if cell.cell_index() != top.cell_index():
            apply(cell, spec, plan(placed, hidden=_hidden(spec)))


def _route_terms(snapshot, hidden):
    """Only direct child ports participate in the parent's channel, and one terminal per hidden net."""
    hidden = set(hidden)
    for a in snapshot.anchors:
        if a.label == "wire" or a.label.startswith("label."):
            continue
        path = a.label.split("/")
        if len(path) == 1 or (len(path) == 2 and path[-1].startswith("port.")):
            yield a
        elif (path[0], a.net) in hidden and "." in path[-1]:
            hidden.discard((path[0], a.net))
            yield a


def _stem(point, x, y, width):
    half = width // 2
    result = pya.Region(pya.Box(x - half, point.y - half, x + half, y))
    if x != point.x:
        result += pya.Region(pya.Box(min(x, point.x) - half, point.y - half,
                                    max(x, point.x) + half, point.y + half))
    return result.merged()


def plan(snapshot, *, placed=False, hidden=()):
    """Compute each net's complete metal and cuts without changing the layout."""
    lo, hi = _metals(snapshot.tech)
    lower = snapshot.rules[lo]
    upper = snapshot.rules[hi]
    grid = snapshot.grid
    landed = snapshot.via(pya.Point(0, 0))
    landing = landed[lo].bbox().width()
    pitch = _on_grid(landed[hi].bbox().height() + upper.space, grid)
    if not snapshot.anchors:
        raise ValueError("Place the schematic terminals first")
    y0 = _on_grid(max(r.bbox().top for r in snapshot.layers.values()) + pitch + landing, grid)
    opens = set()
    for issue in snapshot.report(True):
        if issue.rule != "OPEN":
            raise ValueError(f"Fix before channel routing: {issue.message}")
        opens.update(issue.nets)
    by_net = defaultdict(list)
    for a in _route_terms(snapshot, hidden):
        if placed and a.net not in opens:
            continue
        if a.layer != lo:
            raise ValueError(f"{a.label} not exposed on {lo}")
        by_net[a.net].append(a)
    rows = {net: y0 + i*pitch for i, net in enumerate(n for n in by_net if len(by_net[n]) >= 2)}
    columns = defaultdict(list)
    wires = defaultdict(lambda: defaultdict(pya.Region))
    previous = None
    offsets = [0]
    for i in range(1, 2 * pitch // grid + 1):
        offsets.extend((i*grid, -i*grid))
    # Fixed ports may share X. Give the upper terminal the first column
    # so its horizontal escape need not cross a stem from below.
    terms = (a for n in rows for a in by_net[n])
    for a in sorted(terms, key=lambda a: (a.point.x, -a.point.y if placed else 0)):
        y = rows[a.net]
        # Keep a landing clear of the adjacent stem. On the same lane
        # allow for the full width of the neighboring landing.
        if previous is None:
            minimum = a.point.x - 2*pitch
        else:
            px, py = previous
            minimum = px + lower.space + (landing + (landing if y == py else lower.width)) // 2
        # Walk outward on the manufacturing grid. Test the complete escape
        # and landing against the real terminal metal and neighboring layers.
        for off in offsets:
            x = a.point.x + off
            if x < minimum:
                continue
            candidate = snapshot.via(pya.Point(x, y))
            candidate[lo] += _stem(a.point, x, y, lower.width)
            if not snapshot.check(a.net, candidate):
                break
        else:
            raise ValueError(f"No legal {lo} escape from {a.label} on {a.net}")
        previous = x, y
        columns[a.net].append(x)
        for layer, region in candidate.items():
            wires[a.net][layer] += region
    steps = []
    for net, y in rows.items():
        xs = columns[net]
        length = landed[hi].bbox().height() // 2
        wires[net][hi] += pya.Region(pya.Box(xs[0], y-length, xs[-1], y+length))
        additions = {k: v.merged() for k, v in wires[net].items()}
        failures = snapshot.check(net, additions)
        if failures:
            raise ValueError(f"{net}: {failures[0].message}")
        steps.append(Step(net, additions, f"{net} · {len(xs)} terminals"))
    return steps


def apply(top, project, steps, loose=()):
    """Insert only if each proposed route passes against the previous ones.

    Call within a transaction so a failure restores the original placement.
    """
    if project.get("pending") or schematic.stale(project):
        raise ValueError("Reload the schematic before channel routing")
    current = editor.snapshot(top, project)
    nets = set(schematic.nets(project))
    for step in steps:
        if step.net not in nets:
            raise ValueError(f"{step.net} is absent from the schematic")
        faults = current.check(step.net, step.additions)
        if faults:
            raise ValueError(f"{step.net}: {faults[0].message}")
        editor.put(top, step.net, step.additions)
        current = editor.snapshot(top, project)
    issues = current.report(True)
    if issues and not loose:
        raise ValueError(f"{top.name}: {issues[0].message}")


def place_and_route(dock, loose=()):
    """Place every unit in a row and wire the whole circuit in one edit, but for the loose hidden nets."""
    ed = dock.require()
    ed.fresh()
    if not ed.project or ed.project.get("pending"):
        raise ValueError("This command requires a fully linked schematic")
    dock.cancel()
    with ed.change("place and route"):
        prepare(ed.top, ed.project)
        apply(ed.top, ed.project, plan(editor.snapshot(ed.top, ed.project), hidden=_hidden(ed.project, loose)), loose)
        for _, inst in placement.staged_units(ed.top, ed.project):
            inst.delete_property(placement.STAGE)
    ed.view.zoom_fit()
    dock.refresh()


def route_placed(ed):
    """Wire the open nets of a placed top cell without moving anything."""
    ed.fresh()
    with ed.change("route placed"):
        apply(ed.top, ed.project, plan(editor.snapshot(ed.top, ed.project), placed=True))
    assert not ed.issues, ed.issues
