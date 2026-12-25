# SPDX-License-Identifier: GPL-3.0-or-later
"""Give two LVS reports of the same layout the same order and the same numbers.

KLayout lists nets, devices and subcircuits in the order in which it extracts them. That order, and the number in
the name of a net without a label ($11), follow the places of the layers in memory. Ruby frees the layers that
the deck no longer needs every 0.5 s, so a busy machine changes them for the same GDS (#429, #472).

Here a net gets its place from its label, its shapes and its uses, and a device or a subcircuit from its position
and all else that is recorded of it. Every reference follows. This only renames, one to one: nothing is dropped,
joined or guessed, so two reports become equal only if one is the other with its records in another order.
An unknown record is an error. Objects that nothing tells apart keep their order, and then a report may fail.
"""
import re

_NET = re.compile(rb"(  N\()(\d+)( I\()(.*?)(\)\)?)")
_UNNAMED = re.compile(rb"\$(I?\d+)")
_CELL = re.compile(rb" X\(('(?:[^'\\]|\\.)*'|[^' ]\S*)( .*)?")
_OBJECT = re.compile(rb"(  [DX]\()(\d+)( .*)")
# What refers to a net: a pin, a terminal of a device and a pin of a subcircuit, each also in the form that it
# has without a net. A subcircuit with one pin is one line.
_USES = [(kind, re.compile(use), re.compile(none)) for kind, use, none in (
    (b"  P(", rb"(  P\()(\d+)((?: I\(.*\))?\))", rb"  P\((?:I\(.*\))?\)"),
    (b"   T(", rb"(   T\(\S+ )(\d+)(\))", rb"   T\(\S+\)"),
    (b"   P(", rb"(   P\(\d+ )(\d+)(\))", rb"(?!)"),
    (b"  X(", rb"(  X\(.* P\(\d+ )(\d+)(\)\))", rb"(?:(?! P\().)*"))]
# The correspondence with the schematic.
_PAIR = re.compile(rb"(   ([NDX])\()(\d+|\(\))( .*\))")
_NUMBER = re.compile(r"(?<!\S)\\\$(I?\d+)(?!\S)")
_INSTANCE = re.compile(r"\* (device|cell) instance \$(\d+) ")
_POINT = re.compile(rb"\((-?\d+) (-?\d+)\)")


def shapes(lines):
    # The compact writer resets its delta origin per terminal or net. A
    # different layer traversal changes both order and the first delta of
    # each shape. Decode before sorting, retaining layer and multiplicity.
    x = y = 0

    def absolute(point):
        nonlocal x, y
        x += int(point[1])
        y += int(point[2])
        return b"(%d %d)" % (x, y)

    return sorted(_POINT.sub(absolute, line) for line in lines)


def _records(lines, indent):
    """The records at this depth, each with the lines in it."""
    inside, close = b" " * (indent + 1), b" " * indent + b")"
    i = 0
    while i < len(lines):
        end = i + 1
        while end < len(lines) and lines[end].startswith(inside):
            end += 1
        if end < len(lines) and lines[end] == close:
            end += 1
        elif end > i + 1:
            raise ValueError("Unknown record in the LVS database")
        yield lines[i:end]
        i = end


def _use(line):
    """(before, net, after) of a line that refers to a net."""
    for kind, use, none in _USES:
        if line.startswith(kind):
            if found := use.fullmatch(line):
                return found.groups()
            if not none.fullmatch(line):
                raise ValueError("Unknown reference to a net in the LVS database")
    return None


def _match(pattern, line):
    found = pattern.fullmatch(line)
    if not found:
        raise ValueError("Unknown record in the LVS database")
    return found


def _places(objects, key):
    """The objects in order, and {number: place}."""
    objects = sorted(objects, key=key)
    places = {number: str(i).encode() for i, (number, *_) in enumerate(objects, 1)}
    if len(places) != len(objects):
        raise ValueError("Duplicate number in the LVS database")
    return objects, places


def _circuit(body):
    """The records of a circuit in order, {kind: {number: place}} and {number of an unnamed net: place}."""
    nets, objects, pins, rest, uses = [], {b"D": [], b"X": []}, [], [], {}
    for record in _records(body, 2):
        head = record[0]
        if head.startswith(b"  N("):
            found = _match(_NET, head)
            nets.append((found[2], found, record[1:]))
            continue
        if head.startswith((b"  D(", b"  X(")):
            before, number, after = _match(_OBJECT, head).groups()
            record = [before + b"0" + after, *record[1:]]
            objects[head[2:3]].append((number, record))
        else:
            (pins if head.startswith(b"  P(") else rest).append(record)
        found = [_use(line) for line in record]
        blank = [use[0] + use[2] if use else line for line, use in zip(record, found)]
        for i, use in enumerate(found):
            if use:
                uses.setdefault(use[1], []).append((blank, i))

    def own(net):
        number, found, lines = net
        shaped = [line for line in lines if line.startswith((b"   R(", b"   Q(", b"   J("))]
        return b"" if _UNNAMED.fullmatch(found[4]) else found[4], shapes(shaped), sorted(uses.get(number, ()))

    nets, known = _places(nets, own)
    places, numbers, settled = {b"N": known}, {}, []
    for number, found, lines in nets:
        _, _, middle, name, after = found.groups()
        if unnamed := _UNNAMED.fullmatch(name):
            if unnamed[1].decode("ascii") in numbers:
                raise ValueError("Duplicate net number")
            numbers[unnamed[1].decode("ascii")] = known[number].decode("ascii")
            name = b"$" + known[number]
        settled += [b"  N(" + known[number] + middle + name + after, *lines]

    def follow(record):
        return [use[0] + known[use[1]] + use[2] if use else line for line in record for use in [_use(line)]]

    # The outline comes before the nets, and the pins after them.
    out = [line for record in rest for line in record] + settled
    out += [line for record in pins for line in follow(record)]
    for kind, found in objects.items():
        found, places[kind] = _places([(number, follow(record)) for number, record in found], lambda item: item[1])
        for number, record in found:
            before, _, after = _match(_OBJECT, record[0]).groups()
            out += [before + places[kind][number] + after, *record[1:]]
    return out, places, numbers


def _abstracts(records):
    """{name: name} for the shapes of the devices, which are D$NMOS and then D$NMOS$1 in the order found."""
    found = {}
    for record in records:
        name, kind = _match(re.compile(rb" D\((\S+) (\S+)"), record[0]).groups()
        body = []
        for terminal in _records(record[1:-1], 2):
            inner = terminal[1:-1] if len(terminal) > 1 else []
            body.append((terminal[0], shapes(inner)))
        if name in found:
            raise ValueError("Duplicate device shapes in the LVS database")
        found[name] = kind, body
    counts, names = {}, {}
    for name in sorted(found, key=found.get):
        kind = found[name][0]
        counts[kind] = counts.get(kind, 0) + 1
        names[name] = b"D$%s$%d" % (kind.strip(b"'"), counts[kind])
    return names


def database(raw, source):
    """The bytes, and {circuit: ({number of a net: place}, {kind: {number: place}})} for the extracted SPICE."""
    # A label or a cell can look like such a number. Then the reports must agree as they are.
    if any(c.name.startswith("$") or any(s.is_text() and s.text_string.startswith("$")
           for i in source.layer_indexes() for s in c.shapes(i).each()) for c in source.each_cell()):
        return raw, {}
    lines = raw.split(b"\n")
    layout, pairs = lines.index(b"H("), lines.index(b"Z(")
    records = list(_records(lines[2:layout - 1], 1))
    names = _abstracts([r for r in records if r[0].startswith(b" D(")])
    shaped = sorted((names[r[0][3:].split()[0]], r) for r in records if r[0].startswith(b" D("))
    out, circuits, spice, done = lines[:2], {}, {}, False
    for record in records:
        head = record[0]
        if head.startswith(b" D("):
            if not done:
                for name, (first, *rest) in shaped:
                    out += [b" D(" + name + b" " + first.split()[-1], *rest]
            done = True
            continue
        if not head.startswith(b" X("):
            out += record
            continue
        # A device names its shapes in the first line, and those that were combined with it below.
        body = [re.sub(rb"^(  D\(\d+ |   D\()([^\s)]+)", lambda m: m[1] + names.get(m[2], m[2]), line)
                for line in record[1:-1]]
        cell = _match(_CELL, head)[1]
        if cell in circuits:
            raise ValueError("Duplicate circuit in the LVS database")
        body, circuits[cell], numbers = _circuit(body)
        spice[cell.strip(b"'").decode("utf-8")] = numbers, circuits[cell]
        out += [head, *body, record[-1]]
    out += lines[layout - 1:pairs]  # The schematic has names and an order of its own.
    known, group = {}, []
    for line in lines[pairs:]:
        if found := _PAIR.fullmatch(line):
            before, kind, number, after = found.groups()
            group.append(before + (number if number == b"()" else known[kind][number]) + after)
            continue
        if line.startswith((b"   N(", b"   D(", b"   X(")):
            raise ValueError("Unknown pair in the LVS database")
        out += sorted(group)
        group = []
        if line.startswith(b" X("):
            known = circuits.get(_match(_CELL, line)[1], {})
        out.append(line)
    return b"\n".join(out + sorted(group)), spice


def extracted(text, circuits):
    """The same for the extracted SPICE. A net that only this file has is called by its first use."""
    if not circuits:
        return text
    out, numbers, objects, extra, records = [], {}, {}, {}, None

    def net(found):
        return "\\$" + (numbers.get(found[1]) or extra.setdefault(found[1], f"only-in-spice-{len(extra)}"))

    def finish():
        for _, record in sorted(records, key=lambda item: item[0]):
            for line in record:
                out.append(line if line.startswith("*") else _NUMBER.sub(net, line))

    for line in text.split("\n"):
        if line.startswith(".SUBCKT "):
            numbers, objects = circuits.get(line.split()[1], ({}, {}))
            extra, records = {}, []
            out.append(_NUMBER.sub(net, line))
        elif line.startswith(".ENDS") and records is not None:
            finish()
            records = None
            out.append(line)
        elif objects and records is not None and (found := _INSTANCE.match(line)):
            kind = b"D" if found[1] == "device" else b"X"
            number, place = found[2], objects[kind][found[2].encode()].decode("ascii")
            records.append(((kind, int(place)), [line.replace("$" + number, "$" + place, 1)]))
        elif records:
            record = records[-1][1]
            if len(record) == 1:  # XM$3 and its nets.
                name, *rest = line.split(" ", 1)
                if not name.endswith("$" + number):
                    raise ValueError("Unknown device in the extracted SPICE")
                line = " ".join([name[:-len(number)] + place, *rest])
            record.append(line)
        else:
            out.append(line if line.startswith("*") else _NUMBER.sub(net, line))
    return "\n".join(out)
