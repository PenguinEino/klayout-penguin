# SPDX-License-Identifier: GPL-3.0-or-later
"""Evaluate Xschem's numeric SPICE subset for geometry and the LVS reference.

No Tcl, Python eval, external includes or simulator execution. Specializing the
child definitions matters because one schematic may be used with different W/L.
"""
import ast
import hashlib
import json
import math
import operator
import re

from .wording import say


_SCALES = {"t": 12, "g": 9, "meg": 6, "k": 3, "m": -3, "u": -6, "n": -9, "p": -12, "f": -15}
_NUMBER = re.compile(r"(?<!\w)(\d+\.?\d*|\.\d+)(?:e([+-]?\d+))?(meg|[tgkmunpf])(?!\w)", re.I)
_ASSIGN = re.compile(r"(?<!\S)([a-z_]\w*)\s*=\s*", re.I)
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "min": min, "max": max, "expr_eng": lambda x: x}


def _scale(m):
    return m[1] + "e" + str(int(m[2] or "0") + _SCALES[m[3].lower()])


def split(line):
    """Separate positional fields from name=value pairs, including quoted spaces."""
    matches = list(_ASSIGN.finditer(line))
    pos = line[:matches[0].start()] if matches else line
    args = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
        key = m[1].lower()
        if key in args:
            raise ValueError(f"Duplicate parameter {key}")
        args[key] = line[m.end():end].strip().rstrip(",")
    return pos.split(), args


def number(text, params, stack=()):
    """Parse arithmetic, names and SI suffixes without running schematic code."""
    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.Name):
            name = node.id.lower()
            if name not in params or name in stack:
                raise ValueError(f"Unknown or recursive parameter {name}")
            return number(params[name], params, stack + (name,))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return (-1 if isinstance(node.op, ast.USub) else 1) * visit(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](visit(node.left), visit(node.right))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _FUNCS and not node.keywords):
            return _FUNCS[node.func.id](*(visit(arg) for arg in node.args))
        raise ValueError(f"Unsupported SPICE expression {text!r}")

    expr = str(text).strip().lower()
    if len(expr) > 2048 or len(stack) > 64:
        raise ValueError("Excessive SPICE expression depth")
    if expr.startswith(("'", '"')) and expr.endswith(expr[0]):
        expr = expr[1:-1]
    expr = expr.replace("{", "(").replace("}", ")").replace("^", "**")
    try:
        value = visit(ast.parse(_NUMBER.sub(_scale, expr), mode="eval").body)
        if not math.isfinite(value):
            raise ValueError(f"Non-finite SPICE value {text!r}")
        return value
    except (ArithmeticError, SyntaxError, TypeError, RecursionError) as exc:
        raise ValueError(f"Invalid numeric SPICE value {text!r}") from exc


def cell_name(stem, overrides):
    if not overrides:
        return stem
    digest = hashlib.sha256(json.dumps(overrides, sort_keys=True).encode()).hexdigest()
    return stem[:20] + "_p" + digest[:10]


def parse(spice):
    """(circuits, other lines). Nothing is dropped but comments, .end and what the caller ignores."""
    result, outside = {}, []
    rows = None
    for raw in re.sub(r"\n\s*\+\s*", " ", spice).splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        word = line.split()[0].lower()
        if word == ".subckt":
            if rows is not None:
                raise ValueError("Nested .subckt")
            header, defaults = split(line)
            name = header[1]
            if name in result:
                raise ValueError(f"Duplicate subcircuit {name}")
            rows = []
            result[name] = (header[2:], defaults, rows)
        elif word == ".ends":
            rows = None
        elif rows is not None:
            rows.append(line)
        elif word != ".end":
            outside.append(line)
    if rows is not None:
        raise ValueError("Missing .ends")
    return result, outside


def _circuits(spice):
    return parse(spice)[0]


def is_global(line):
    return line.split()[0].lower() == ".global"


def sources(text):
    """The sheets and symbols that Xschem names in a netlist."""
    return re.findall(r"(?m)^\*\* s(?:ch|ym)_path: (.+)$", text)


def expose_globals(defs, outside):
    """(circuits, {cell: names}). Like the deck, give a .GLOBAL net a pin wherever it has none, up to the top.

    A cell then writes that net in one way, its pin's. Upper and lower case are the same to the deck.
    """
    names = {n.casefold(): n for line in outside if is_global(line) for n in line.split()[1:]}
    hidden = {}

    def visit(cell):
        if cell not in hidden:
            ports, _, rows = defs[cell]
            used = set()
            for row in rows:
                pos = split(row)[0]
                used.update(n.casefold() for n in pos[1:-1])
                if pos[-1] in defs:
                    used.update(n.casefold() for n in visit(pos[-1]))
            hidden[cell] = sorted(names[n] for n in used & names.keys() - {p.casefold() for p in ports})
        return hidden[cell]

    result = {}
    for cell, (ports, defaults, rows) in defs.items():
        own = {n.casefold(): n for n in [*visit(cell), *ports] if n.casefold() in names}
        called = []
        for row in rows:
            pos, _ = split(row)
            row = renamed(row, {n: own[n.casefold()] for n in pos[1:-1] if own.get(n.casefold(), n) != n})
            if extra := [own[n.casefold()] for n in visit(pos[-1])] if pos[-1] in defs else ():
                pos, _ = split(row)
                row = " ".join([*pos[:-1], *extra, pos[-1]])
            called.append(row)
        result[cell] = [*ports, *visit(cell)], defaults, called
    return result, {cell: found for cell, found in hidden.items() if found}


def global_nets(defs, outside):
    """The .GLOBAL nets that some subcircuit uses without a pin. The deck joins those by name."""
    names = {n.casefold(): n for line in outside if is_global(line) for n in line.split()[1:]}
    found = set()
    for ports, _, rows in defs.values():
        nets = {n.casefold() for row in rows for n in split(row)[0][1:-1]}
        found |= nets & names.keys() - {p.casefold() for p in ports}
    return sorted(names[n] for n in found)


def node(name):
    """Xschem spells auto-numbered internal nodes #net1 in Tcl and net1 in SPICE."""
    return name[1:] if re.fullmatch(r"#net[0-9]+", name) else name


def same_name(one, other):
    """SPICE and the deck do not tell upper from lower case."""
    return one.casefold() == other.casefold()


def renamed(row, names):
    """A row with other net names. Its instance, model and parameters stay."""
    pos, found = split(row)[0], _ASSIGN.search(row)
    if not pos[0].startswith("."):
        pos = [pos[0], *(names.get(n, n) for n in pos[1:-1]), pos[-1]]
    return " ".join(pos) + (" " + row[found.start():] if found else "")


def same_nets(cell, ports, nets):
    """{name: the one to use} for nets that differ only in case. Xschem keeps them apart, SPICE and the deck do not."""
    if len({node(n) for n in nets}) != len(nets):
        return {}  # validate_reference refuses these.
    groups = {}
    for name in sorted(nets):
        groups.setdefault(node(name).casefold(), []).append(name)
    result = {}
    for names in groups.values():
        outside = [n for n in names if n in ports]
        if len(outside) > 1:
            listed = ", ".join(outside)
            raise ValueError(say(f"{cell}: ポート {listed} は大文字と小文字だけが違います。LVS では同じ名前になるので、別の名前に変えてください",
                                 f"{cell}: ports {listed} differ only in case. LVS reads them as one name. Rename one"))
        chosen = (outside or [n for n in names if node(n) == n] or names)[0]
        result.update((n, chosen) for n in names if n != chosen)
    return result


class Reference:
    def __init__(self, spice, stem, overrides):
        self.defs, self.outside = parse(spice)
        if stem not in self.defs:
            raise ValueError(f"Missing Xschem .subckt {stem}")
        self.ports, defaults, self.rows = self.defs[stem]
        self.params = dict(defaults)
        self.calls = {}
        self.cell = cell_name(stem, overrides)
        for row in self.rows:
            pos, args = split(row)
            if pos[0].lower() == ".param":
                self.params.update(args)
            elif pos[-1] in self.defs:
                self.calls[pos[0]] = (pos, args)
        self.params.update(overrides)

    def rename(self, names):
        """Use one spelling of each net."""
        names = {node(old): node(new) for old, new in names.items()}
        self.rows = [renamed(row, names) for row in self.rows]
        self.calls = {name: (split(renamed(" ".join(pos), names))[0], args) for name, (pos, args) in self.calls.items()}

    def parameters(self, name):
        call = self.calls.get(name) or self.calls.get("X" + name)
        if call is None:
            raise ValueError(f"{name}: missing Xschem subcircuit call")
        pos, args = call
        defaults = self.defs[pos[-1]][1]
        return {key: number(value, self.params) for key, value in {**defaults, **args}.items()}

    def render(self, blocks):
        """Preserve Xschem terminal order and specialize each distinct child once."""
        lines = [" ".join([".subckt", self.cell, *self.ports])]
        children = {}
        by_name = {b["name"]: b for b in blocks}
        for row in self.rows:
            pos, args = split(row)
            if pos[0].lower() == ".param":
                continue
            if pos[0] in self.calls:
                block = by_name.get(pos[0]) or by_name.get(pos[0][1:])
                if block is None:
                    raise ValueError(f"Unmapped Xschem instance {pos[0]}")
                child = block["project"]
                formals = self.defs[pos[-1]][0]
                if set(formals) != set(block["pins"]) or len(formals) != len(pos[1:-1]):
                    raise ValueError(f"{pos[0]}: inconsistent symbol pin order")
                # The standalone child header may use another port order.
                for name, (pins, _, rows) in _circuits(child["spice"]).items():
                    if name == child["cell"]:
                        pins = formals
                    children[name] = [" ".join([".subckt", name, *pins]), *rows, ".ends"]
                pos[-1] = child["cell"]
                args = {}
            elif pos[0].startswith("."):
                raise ValueError(f"Unsupported schematic directive {pos[0]}")
            values = [f"{k}={number(v, self.params):.14g}" for k, v in args.items()]
            lines.append(" ".join(pos + values))
        lines.append(".ends")
        for body in children.values():
            lines.extend(body)
        # A .GLOBAL net with a pin wherever it is used changes nothing. The rest is for the deck or verify.
        used = global_nets(_circuits("\n".join(lines)), self.outside)
        lines.extend(".GLOBAL " + n for n in used)
        lines.extend(line for line in self.outside if not is_global(line))
        return "\n".join(lines) + "\n"


def validate_reference(project, terminals):
    """Check Xschem's nodemap and return primitive bindings by cell and SPICE name."""
    if project.get("pending"):
        raise ValueError("Apply all schematic updates before checking the SPICE reference")
    defs = _circuits(project["spice"])
    bindings = {}
    visited = set()

    def check(spec):
        cell = spec["cell"]
        if cell in visited:
            return
        visited.add(cell)
        if cell not in defs:
            raise ValueError(f"Missing Xschem .subckt {cell}")
        ports, _, rows = defs[cell]
        expected = [p["net"] for p in spec["ports"]]
        if sorted(ports) != sorted(expected):
            raise ValueError(f"{cell}: .subckt ports {ports} disagree with schematic ports {expected}. "
                             "Check the Xschem symbol and its library search path")
        devices = {d["name"]: d for d in spec["devices"]}
        blocks = {b["name"]: b for b in spec.get("blocks", ())}
        nets = set(expected)
        for item in (*devices.values(), *blocks.values()):
            nets.update(item["pins"].values())

        if len({node(n) for n in nets}) != len(nets):
            raise ValueError(f"{cell}: ambiguous SPICE net names")
        for row in rows:
            pos, _ = split(row)
            name, model = pos[0], pos[-1]
            group = blocks if model in defs else devices
            # Primitive names normally carry a model prefix. Array expansion
            # can drop that prefix for subsequent members.
            candidates = [n for n in (name, name[1:]) if n in group]
            if len(candidates) != 1:
                raise ValueError(f"{cell}: unmapped or ambiguous SPICE instance {name}")
            part = group.pop(candidates[0])
            if group is blocks:
                child = part["project"]
                if child["cell"] != model:
                    raise ValueError(f"{cell}/{name}: wrong SPICE subcircuit {model}")
                check(child)
                order = defs[model][0]
            else:
                if part["model"] != model.upper() or model.upper() not in terminals:
                    raise ValueError(f"{cell}/{name}: wrong SPICE model {model}")
                order = terminals[model.upper()]
                bindings[cell, name] = part
            pins = part["pins"]
            if set(order) != set(pins) or [node(pins[p]) for p in order] != pos[1:-1]:
                raise ValueError(f"{cell}/{name}: SPICE terminal order or connections disagree with Xschem")
        if devices or blocks:
            raise ValueError(f"{cell}: missing SPICE instances {sorted(devices.keys() | blocks.keys())}")

    check(project)
    if defs.keys() != visited:
        raise ValueError("Unexpected SPICE subcircuit definitions")
    return bindings
