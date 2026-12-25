# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent SPICE interface checks for live verification and offline audit."""
from collections import Counter
from itertools import combinations, permutations, product

from . import schematic_spice as spice

# The TR-1um deck combines only these models in series (LWResistor*).
_RESISTORS = {"F_RS", "F_RR"}
# XMOS4Transistor of the deck keeps the source and drain equivalent of these.
_MOS = {"NMOS", "PMOS"}


def _combine_resistors(ports, rows, calls=()):
    """Reduce reference resistors like RESDeviceCombiner in 01_Combiner.lvs.

    Return (fields, either, values) triples. A chain wired in one direction keeps its terminal
    order. With mixed directions the deck keeps the order of whichever resistor
    it visits first, so either order of the combined resistor is legal.

    Like the deck, a net that also reaches pins of child cells (calls) is still
    combined away. The extraction then says nothing about that connection. Only
    verify._check_terminals on the submitted GDS proves it, port pads and device
    terminals inside the child included, so both callers of compare run it.
    """
    parts = []
    for row in rows:
        pos, args = spice.split(row)
        size = None
        if pos[-1].upper() in _RESISTORS:
            size = {k: spice.number(args.get(k, "0"), {}) * 1e6 for k in ("w", "l")}
            size["m"] = spice.number(args.get("m", "1"), {})
        parts.append(dict(pos=pos, args=args, size=size, either=False))

    def same(a, b, *keys):
        return all(abs(a["size"][k] - b["size"][k]) < 1e-9 for k in keys)

    def combine():
        # Bulk and model must agree in both cases.
        pairs = [(a, b) for a, b in combinations([p for p in parts if p["size"]], 2)
                 if a["pos"][3:] == b["pos"][3:]]
        for a, b in pairs:
            x, y = a["pos"][1:3], b["pos"][1:3]
            if sorted(x) == sorted(y) and same(a, b, "w", "l"):
                a["size"]["m"] += b["size"]["m"]
                a["either"] |= b["either"] or x != y
                parts.remove(b)
                return True
        uses = Counter(net for p in parts if p["pos"][-1] not in calls
                       for net in p["pos"][1:-1])
        for a, b in pairs:
            x, y = a["pos"][1:3], b["pos"][1:3]
            shared = set(x) & set(y)
            if len(shared) != 1 or not same(a, b, "w", "m"):
                continue
            net = shared.pop()
            # A port, or another device on the net, keeps the resistors apart.
            if net in ports or uses[net] != 2:
                continue
            i, j = x.index(net), y.index(net)
            a["pos"][1 + i] = y[1 - j]
            a["size"]["l"] += b["size"]["l"]
            a["either"] |= b["either"] or i == j
            parts.remove(b)
            return True
        return False

    while combine():
        pass
    return [(p["pos"], p["either"], p["size"] or p["args"]) for p in parts]


def _interfaces(defs, terminals, reviewed=None, free=(), only=None):
    """External pin assignments per device or subcircuit, independent of row order.

    Each entry holds the legal assignments, more than one only for a combined
    resistor and for the MOS in free, whose source and drain may trade places.
    Extraction (reviewed is None) is already combined by the deck.
    """
    result = {}
    for cell in [only] if only else defs:
        ports, _, rows = defs[cell]
        if len(set(ports)) != len(ports):
            raise ValueError(f"{cell}: duplicate external pin")
        uses = set()
        parts = ([(spice.split(row)[0], False, None) for row in rows] if reviewed is None
                 else _combine_resistors(ports, rows, defs))
        for pos, either, _ in parts:
            model = pos[-1]
            order = defs[model][0] if model in defs else terminals.get(model.upper())
            if reviewed and (cell, pos[0]) in reviewed:
                order = reviewed[cell, pos[0]]
            if not order or len(order) != len(pos) - 2:
                raise ValueError(f"{cell}/{pos[0]}: unknown model or incomplete terminal list")
            # Extraction can consolidate parallel fingers. Preserve the complete
            # pattern on each device, leaving quantities and values to the deck.
            nets = pos[1:-1]
            legal = [nets]
            if either:
                legal.append([nets[1], nets[0], *nets[2:]])
            elif (cell, pos[0]) in free:
                legal.append([nets[2], nets[1], nets[0], *nets[3:]])
            pins = frozenset(tuple(sorted((pin, net) for pin, net in zip(order, option) if net in ports))
                             for option in legal)
            if any(pins):
                uses.add((model.upper(), pins))
        result[cell] = uses
    return result


def _reviewed_orders(project, bindings):
    """Translate reviewed reference occurrences into the deck's terminal order."""
    if not project.get("fixed_terminals"):
        return {}
    from . import schematic

    # The submitted GDS must independently reproduce this binding and wiring
    # in verify._check_terminals, both live and during offline audit.
    schematic._validate(project)
    reviewed = {}
    for key, device in bindings.items():
        # A single SPICE row cannot identify individual parallel occurrences.
        if key[0] != project["cell"] or device["m"] != 1:
            continue
        uid = schematic._uid(device["name"], 0)
        if project["fixed_terminals"].get(uid) is True:
            reviewed[key] = schematic.process.reversed_static_order(device)
    return reviewed


def _swappable(project, bindings):
    """The MOS whose source and drain the deck may write in either order.

    A shared diffusion alone can turn them round (#410). A hand-drawn device keeps the
    order that its reviewed binding states, so a wrong statement still shows (#160).
    """
    free = {key for key, device in bindings.items() if device["model"] in _MOS}
    hand = project.get("fixed_terminals")
    if hand:
        from . import schematic

        free = {key for key in free if key[0] != project["cell"] or not any(
            schematic._uid(bindings[key]["name"], i) in hand for i in range(bindings[key]["m"]))}
    return free


def _parts(defs, cell, terminals):
    """Devices and calls as (kind, sizes, ((role, net), ...)), combined like the deck does.

    Terminals that the deck takes for the same share one role.
    """
    ports, _, rows = defs[cell]
    found = Counter()
    for pos, _, given in _combine_resistors(ports, rows, defs):
        model, nets = pos[-1], pos[1:-1]
        if model in defs:
            found[model, (), tuple(sorted(zip(defs[model][0], nets)))] += 1
            continue
        kind, order = model.upper(), terminals[model.upper()]

        def value(key, default="0"):
            return spice.number(given.get(key, default), {})

        same, count = (), value("m", "1")
        if kind in _MOS:
            same, sizes = ("D", "S"), (value("l") * 1e6,)
            count *= value("w") * 1e6  # The deck adds up the widths of parallel devices.
        elif kind in _RESISTORS:
            same, sizes = ("PLUS", "MINUS"), (value("w"), value("l"))
        elif kind == "F_CSIO":
            x, y = value("x") * 1e6, value("y") * 1e6
            sizes = x * y, x + y
        else:
            sizes = value("area", "1"), value("pj", "1")
        pins = tuple(sorted((same[0] if pin in same else pin, net) for pin, net in zip(order, nets)))
        # The deck's own tolerance for combining is 1e-9.
        found[kind, tuple(round(v, 6) for v in sizes), pins] += count
    return [(kind, (*sizes, count), pins) for (kind, sizes, pins), count in found.items()]


def _same_circuit(cell, ref, layout, terminals):
    """Whether both circuits are one and the same with every external pin on its own net.

    The deck proves the circuit, but may trade the names of two pins to do so. Once the
    source and drain have no order, the neighbours of a pin alone cannot always tell
    these apart, for example two MOS of different width. Refine the nets step by
    step by what they connect to, starting from the names of the pins.
    """
    sides = [_parts(defs, cell, terminals) for defs in (ref, layout)]
    values = sorted({v for parts in sides for _, sizes, _ in parts for v in sizes})
    rank = {}
    for before, v in zip([None, *values], values):
        close = before is not None and abs(v - before) <= 1e-5 * abs(v)
        rank[v] = rank[before] if close else len(rank)
    sides = [[(kind, tuple(rank[v] for v in sizes), pins) for kind, sizes, pins in parts] for parts in sides]
    ports = set(ref[cell][0])
    colors = [{net: ("pin", net) if net in ports else ("inner", "") for _, _, pins in parts for _, net in pins}
              for parts in sides]
    classes = 0
    while True:
        # Both sides share the numbers, so equal numbers mean equal surroundings.
        numbers = {}
        refined = []
        for parts, color in zip(sides, colors):
            around = {net: [] for net in color}
            for kind, sizes, pins in parts:
                part = kind, sizes, tuple(sorted((role, color[net]) for role, net in pins))
                for role, net in pins:
                    around[net].append((part, role))
            refined.append({net: (color[net], tuple(sorted(found))) for net, found in around.items()})
        for color in refined:
            for key in color.values():
                numbers.setdefault(key, len(numbers))
        colors = [{net: ("", numbers[key]) for net, key in color.items()} for color in refined]
        if Counter(colors[0].values()) != Counter(colors[1].values()):
            return False
        if len(numbers) == classes:
            return True
        classes = len(numbers)


def _agree(expected, actual):
    seen = {(model, pins) for model, legal in actual for pins in legal}
    legal = {(model, pins) for model, options in expected for pins in options}
    return not seen - legal and not any(seen.isdisjoint((model, pins) for pins in options)
                                        for model, options in expected)


def _name_hidden(top, ref, fits, layout, hidden):
    """Name the pins of extracted blocks that carry a .GLOBAL net.

    The layout has no label for them, so the deck writes $3 or the like. A name is only
    taken when every device and child of the block then has its expected connections.
    verify._check_terminals proves on the submitted GDS that the wires reach the net.
    """
    done = set()

    def visit(cell):
        if cell in done:
            return
        done.add(cell)
        ports, defaults, rows = layout[cell]
        for row in rows:
            model = spice.split(row)[0][-1]
            if model in layout:
                visit(model)
        lost = [n for n in hidden.get(cell, ()) if n not in ports]
        unnamed = [p for p in ports if p not in ref[cell][0]]
        if cell == top or not lost or len(lost) != len(unnamed) or len(lost) > 5:
            return
        for loose, order in product((False, True), permutations(lost)):
            names = dict(zip(unnamed, order))

            def rename(row):
                pos, _ = spice.split(row)
                return " ".join([pos[0], *(names.get(n, n) for n in pos[1:-1]), pos[-1]])

            layout[cell] = [names.get(p, p) for p in ports], defaults, [rename(row) for row in rows]
            if fits(cell, loose):
                return
        layout[cell] = ports, defaults, rows

    visit(top)


def _spell(ref, layout):
    """Write the extracted ports like the schematic. A label may differ in case, as for the deck."""
    result = {}
    for cell, (ports, defaults, rows) in layout.items():
        known = {}
        for name in {*ports, *(n for row in rows for n in spice.split(row)[0][1:-1])}:
            known.setdefault(name.casefold(), []).append(name)
        names = {}
        for port in ref[cell][0]:
            found = known.get(port.casefold(), ())
            # Two extracted nets of one name are for the comparison to refuse.
            if len(found) == 1 and found[0] in ports and sum(spice.same_name(port, p) for p in ref[cell][0]) == 1:
                names[found[0]] = port
        result[cell] = [names.get(p, p) for p in ports], defaults, [spice.renamed(row, names) for row in rows]
    return result


def compare(project, terminals, reference, extracted):
    """Return omitted unused top pins requiring additional proof from the actual GDS.

    Internal nets are only compared where the source and drain of a MOS trade places.
    A match needs verify._check_terminals too.
    """
    bindings = spice.validate_reference(project, terminals)
    if reference != project["spice"]:
        raise ValueError("Submitted SPICE differs from Xschem")
    ref, outside = spice.parse(reference)
    layout = spice._circuits(extracted)
    ref, hidden = spice.expose_globals(ref, outside)
    if ref.keys() != layout.keys():
        raise ValueError("Extracted subcircuits differ from the schematic")
    layout = _spell(ref, layout)
    reviewed = _reviewed_orders(project, bindings)
    expected = _interfaces(ref, terminals, reviewed)
    either = _interfaces(ref, terminals, reviewed, _swappable(project, bindings))

    def fits(cell, loose):
        actual = _interfaces(layout, terminals, only=cell)[cell]
        if not loose:
            return _agree(expected[cell], actual)
        # Without the order of source and drain, the rest of the circuit has to agree as well.
        return _agree(either[cell], actual) and _same_circuit(cell, ref, layout, terminals)

    _name_hidden(project["cell"], ref, fits, layout, hidden)
    omitted = []
    for cell in ref:
        required = {net for _, legal in expected[cell] for pins in legal for _, net in pins}
        ports, found = set(ref[cell][0]), set(layout[cell][0])
        missing = ports - found
        if found - ports or missing & required or (missing and cell != project["cell"]):
            raise ValueError(f"{cell}: expected ports {sorted(ports)}, extracted {sorted(found)}")
        if not fits(cell, False) and not fits(cell, True):
            raise ValueError(f"{cell}: external pin connections differ from the schematic")
        omitted.extend(sorted(missing))
    return omitted


def summary(report):
    if report.get("port_error"):
        return "blocked · pin check failed"
    if report["lvs_match"] is None:
        return "not run"
    if not report["lvs_match"]:
        return "mismatch"
    if report.get("omitted_ports"):
        return "match · unused pins omitted from extraction: " + ", ".join(report["omitted_ports"])
    return "match"
