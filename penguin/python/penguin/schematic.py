# SPDX-License-Identifier: GPL-3.0-or-later
"""Xschem projects and file-based cross-probing.

Call apply() in the layout view's transaction. All geometry
is in DBU, device parameters in microns. Never use a display label as a binding.
"""
from functools import lru_cache
import hashlib
import json
import math
import os
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from importlib import import_module
from .tech import current
from .wording import say
from . import device_copy, programs, schematic_spice as spice, static_bind, static_ports, steady_export
from .terminal_swap import other_pin

TECH = current()
process = import_module(TECH.devices_module, __package__)

try:
    import pya
except ImportError:
    import klayout.db as pya


_ID = 122
_PREFIX = "pg1:"
_DIR = Path(os.environ.get("PENGUIN_XSCHEM_DIR", Path(__file__).resolve().parents[2] / "xschem"))
_M1 = TECH.layers[process.PORT_LAYER]
_PIN = TECH.labels[process.PORT_LAYER]
_PORTS = {"ipin", "opin", "iopin"}


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


_seen = {}  # path -> (state of the file, its hash)


def _known(path):
    """The hash of a file. An untouched file is not read again.

    Every change of the content sets the time of the last status change, which touch and cp -p do not turn back.
    """
    def state():
        s = os.stat(path)
        return s.st_ctime_ns, s.st_mtime_ns, s.st_size, s.st_ino, s.st_dev
    before = state()
    found = _seen.get(path)
    if found and found[0] == before:
        return found[1]
    digest = _hash(path)
    # A file that changed a moment ago could change again within the same tick of its clock.
    if state() == before and time.time_ns() - before[0] > 2_000_000_000:
        _seen[path] = before, digest
    else:
        _seen.pop(path, None)
    return digest


def stale(project, digest=_hash):
    try:
        symbols = project.get("symbols", {})
        header = project.get("header_symbol")
        return (project["revision"] != digest(project["source"])
                or ("symbols" in project and not header)
                or (header and header not in symbols and Path(header).exists())
                or any(digest(path) != expected for path, expected in symbols.items())
                or any(stale(child, digest) for child in children(project)))
    except OSError:
        return True


def missing(project):
    """The schematic of this design, if there is no such file any more. Update cannot read it then."""
    source = Path(project["source"])
    return None if source.exists() else source


def children(project):
    """Immediate schematic definitions, one per distinct layout cell."""
    return list({b["project"]["cell"]: b["project"] for b in project.get("blocks", [])}.values())


def child_project(project, cell_name):
    """Find the project associated with a layout cell, including deeper levels."""
    if project["cell"] == cell_name:
        return project
    for child in children(project):
        found = child_project(child, cell_name)
        if found is not None:
            return found
    return None


def _parent_net(block, net):
    if net in block["project"].get("globals", ()):
        return block.get("joined", {}).get(net, net)
    return block["pins"].get(net, block["name"] + "/" + net)


def _local_nets(project):
    values = {net for d in project["devices"] for net in d["pins"].values()}
    values.update(p["net"] for p in project["ports"])
    for block in project.get("blocks", []):
        values.update(block["pins"].values())
    return values


def mark_globals(project, names):
    """Record per cell the .GLOBAL nets that it uses without a port. Like the deck, its parent has the same net.

    Upper and lower case are the same to the deck. A block tells in "joined" where its parent writes it differently.
    """
    done, names = {}, {n.casefold() for n in names}

    def visit(spec):
        if id(spec) not in done:
            below = [(b, visit(b["project"])) for b in spec.get("blocks", [])]
            own = {n.casefold(): n for n in sorted(_local_nets(spec), reverse=True)}
            for net in sorted(set().union(*(found for _, found in below))):
                own.setdefault(net.casefold(), net)
            for block, found in below:
                block.pop("joined", None)
                if joined := {n: own[n.casefold()] for n in sorted(found) if own[n.casefold()] != n}:
                    block["joined"] = joined
            ports = {p["net"].casefold() for p in spec["ports"]}
            done[id(spec)] = hidden = {n for key, n in own.items() if key in names - ports}
            spec.pop("globals", None)
            if hidden:
                spec["globals"] = sorted(hidden)
        return done[id(spec)]

    visit(project)


def global_names(project):
    """All names that mark_globals has recorded."""
    return set(project.get("globals", ())).union(*(global_names(child) for child in children(project)))


def nets(project):
    values = _local_nets(project)
    for block in project.get("blocks", []):
        values.update(_parent_net(block, net) for net in nets(block["project"]))
    return sorted(values)


def _microns(text, tech=TECH):
    match = re.fullmatch(r"([+]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)([munp]?)", text.lower())
    if not match:
        raise ValueError("Expected a numeric SPICE dimension, got " + repr(text))
    factor = {"": tech.bare_dimension_um, "m": 1e3, "u": 1., "n": 1e-3, "p": 1e-6}
    return tech.device_dimension(float(match[1]) * factor[match[2]])


def _records(data, symbols=None, params=None):
    rows = data.splitlines()
    if not rows or rows.pop() != "DONE":
        raise ValueError("Incomplete Xschem export")
    seen = set()
    for row in rows:
        values = [bytes.fromhex(f).decode("utf-8") for f in row.split("\t")]
        raw, symbol, kind, path, ids, rot, flip, model, w, l, m, x, y, nf, *pairs = values
        if not raw or raw in seen:
            raise ValueError(f"Duplicate or missing instance ID {raw!r}")
        seen.add(raw)
        if kind in ("label", "lab_pin", "noconn", "launcher", "graph", "title", "netlist_commands"):
            continue
        if symbols is not None and path not in symbols:
            symbols[path] = _hash(path)
        if not pairs or len(pairs) % 2 or not all(pairs):
            raise ValueError(f"{raw}: missing or unconnected pins")
        names = ids.split(",")
        if kind in _PORTS and len(pairs) == 2:
            bits = pairs[1].split(",")
            if len(names) == 1 and len(bits) > 1:
                names = [f"{raw}[{i}]" for i in range(len(bits))]
            if len(bits) != len(names):
                raise ValueError(f"{raw}: bus width differs from port array")
            for name, net in zip(names, bits):
                yield {"name": name, "kind": kind, "net": net}
            continue
        # Xschem expands repeated instances in declaration order. A scalar
        # connection is broadcast, while a vector binds one slice per unit.
        maps = [{} for _ in names]
        for pin, net in zip(pairs[::2], pairs[1::2]):
            formals, actuals = pin.split(","), net.split(",")
            width = len(formals)
            if len(actuals) == 1:
                actuals *= width
            if len(actuals) == width:
                actuals *= len(names)
            if len(actuals) != width * len(names):
                raise ValueError(f"{raw}.{pin}: ambiguous array mapping for {net}")
            for i, pins in enumerate(maps):
                if set(formals).intersection(pins) or len(set(formals)) != width:
                    raise ValueError(f"{raw}: repeated formal terminal {pin}")
                pins.update(zip(formals, actuals[i*width:(i+1)*width]))
        for name, pins in zip(names, maps):
            item = {"name": name, "kind": kind, "pins": pins, "rotation": int(rot), "mirror": bool(int(flip))}
            if raw != name:
                item["array"] = raw
            if kind == "subcircuit":
                item["source"] = str(Path(path).with_suffix(".sch"))
            else:
                model = model.upper()
                if model not in process.MODELS:
                    raise ValueError(f"{name}: unsupported {symbol} ({kind} {model})")
                if model == "F_CSIO":
                    w, l = x, y
                width, length = [spice.number(v, params or {}) for v in (w, l)]
                item.update(model=model, w=_microns(str(width)), l=_microns(str(length)))
                for field, value in (("m", m), ("nf", nf)):
                    count = spice.number(value or 1, params or {})
                    if count < 1 or int(count) != count:
                        raise ValueError(f"{name}: {field} must be a positive integer")
                    item[field] = int(count)
            yield item


def validate_reference(project):
    spice.validate_reference(project, process.SPICE_TERMINALS)


def read(path):
    """Netlist the saved hierarchy using the PDK shell's Xschem and Tcl API."""
    return programs.finish(reading(path))


def reading(path):
    """The same export, yielding at each invocation of Xschem, including those for child sheets."""
    project = yield from _read(Path(path).expanduser().resolve(strict=True), {}, set(), {})
    outside = spice.parse(project["spice"])[1]
    mark_globals(project, {n for line in outside if spice.is_global(line) for n in line.split()[1:]})
    _validate(project)
    return project


def _contents(project):
    """(file, hash) of everything below a schematic."""
    yield project["source"], project["revision"]
    yield from project["symbols"].items()
    for child in children(project):
        yield from _contents(child)


# What KLayout reads as the name of a circuit in SPICE. GDS and OASIS lose other scripts as well.
_CELL = re.compile(r"[A-Za-z0-9_.:!+$&\\#\[\]|<>]+")


def _export(source):
    with tempfile.TemporaryDirectory(prefix="penguin-sch-") as wd:
        output = Path(wd) / "instances.tsv"
        env = programs.xschem_environment(PENGUIN_EXPORT=str(output), PENGUIN_TCL=str(_DIR / "export.tcl"))
        command = programs.xschem(source.parent, "-x", "-q", "-n", "-s", "-o", wd,
                                  "--tcl", "set lvs_netlist 1", "--command", "source $::env(PENGUIN_TCL)", str(source))
        result = yield command, dict(cwd=source.parent, env=env, timeout=45)
        spice_file = Path(wd) / (source.stem + ".spice")
        if result.returncode or not output.is_file() or not spice_file.is_file():
            raise ValueError(f"Xschem failed ({result.returncode}) on {source.name}. "
                             f"Check symbols and ERC. {(result.stderr + result.stdout)[-600:]}")
        header = Path(str(output) + ".header").read_text()
        sample = Path(str(output) + ".symbol")
        text, data = spice_file.read_text(), output.read_text()
        symbols = {header: _hash(sample)} if sample.is_file() else {}
    used = {bytes.fromhex(row.split("\t")[3]).decode("utf-8") for row in data.splitlines() if "\t" in row}
    return (text, data, header, symbols), {header, *used, *spice.sources(text)}


def _read(source, cache, stack, overrides):
    if source in stack:
        raise ValueError(f"Recursive schematic {source.name}")
    key = (source, tuple(sorted(overrides.items())))
    if key in cache:
        return cache[key]
    if any(p.stem == source.stem and p != source for p in {k[0] for k in cache} | stack):
        raise ValueError(f"Ambiguous schematic cell name {source.stem}")
    if source.suffix.lower() != ".sch" or os.environ.get("PDK") != TECH.name:
        raise ValueError("Open a .sch from the active PDK environment")
    if not _CELL.fullmatch(source.stem):
        raise ValueError(say(f"{source.name}: この名前だと LVS で比べられません。英数字と _ だけの名前に変えてください",
                             f"{source.name}: LVS cannot read this circuit name. Rename the file, with letters, digits and _"))
    (text, data, header, symbols), contents = yield from steady_export.run(source, lambda: _export(source))
    revision = contents[str(source)]
    reference = spice.Reference(text, source.stem, overrides)
    records = list(_records(data, symbols, reference.params))
    ports = {r["net"] for r in records if "net" in r}
    if names := spice.same_nets(source.stem, ports, ports.union(*(r["pins"].values() for r in records if "pins" in r))):
        reference.rename(names)
        for r in records:
            if "pins" in r:
                r["pins"] = {pin: names.get(net, net) for pin, net in r["pins"].items()}
    blocks = [r for r in records if r["kind"] == "subcircuit"]
    for block in blocks:
        child = Path(block.pop("source")).resolve(strict=True)
        params = reference.parameters(block["name"])
        block["project"] = yield from _read(child, cache, stack | {source}, params)
    project = {"version": 1, "source": str(source), "cell": reference.cell, "revision": revision,
               "pdk": TECH.name, "spice": reference.render(blocks), "warnings": [], "parameters": overrides,
               "symbols": symbols, "header_symbol": header, "blocks": blocks,
               "devices": [r for r in records if "model" in r],
               "ports": [r for r in records if "net" in r]}
    # The files of a child belong to this export too, and to its own later one.
    if stale(project) or any(contents.get(str(Path(f).resolve()), sha) != sha for f, sha in _contents(project)):
        raise ValueError("Schematic changed during export. Reload it.")
    _validate(project)
    validate_reference(project)
    cache[key] = project
    return project


def _write(path, content):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def _validate(project, definitions=None, stack=()):
    """Reject incomplete sidecars before deriving ownership or changing geometry."""
    if not isinstance(project, dict) or project.get("version") != 1 or project.get("pdk") != TECH.name:
        raise ValueError("Incompatible schematic project")
    for key in ("source", "cell", "spice", "revision"):
        if not isinstance(project.get(key), str) or not project[key].strip():
            raise ValueError(f"Missing schematic {key}")
    parameters = project.get("parameters", {})
    if not isinstance(parameters, dict) or not all(type(n) in (float, int) and math.isfinite(n)
                                                   for n in parameters.values()):
        raise ValueError("Invalid schematic parameters")
    if (spice.cell_name(Path(project["source"]).stem, parameters) != project["cell"]
            or not re.fullmatch("[a-f0-9]{64}", project["revision"])):
        raise ValueError("Invalid schematic identity")
    if not isinstance(project.get("symbols", {}), dict) or not isinstance(project.get("header_symbol", ""), str):
        raise ValueError("Malformed symbol dependencies")
    if definitions is None:
        definitions = {}
    cell = project["cell"]
    if cell in stack or definitions.setdefault(cell, project) != project:
        raise ValueError(f"Recursive or ambiguous schematic {cell}")
    names = set()
    port_nets = set()
    for key in ("devices", "ports", "blocks"):
        if key == "blocks" and key not in project:
            continue
        if not isinstance(project.get(key), list):
            raise ValueError(f"Missing schematic {key}")
        for item in project[key]:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise ValueError(f"Malformed schematic {key}")
            name = item["name"]
            if not name or name in names:
                raise ValueError(f"Invalid or duplicate instance {name!r}")
            if "/" in name or (key == "blocks" and "." in name):
                raise ValueError(f"{cell}: instance {name!r} contains a hierarchy separator")
            names.add(name)
            if key == "ports":
                if not isinstance(item.get("kind"), str) or item["kind"] not in _PORTS:
                    raise ValueError(f"{name}: invalid port kind")
                if not isinstance(item.get("net"), str) or not item["net"]:
                    raise ValueError(f"{name}: invalid port")
                if item["net"] in port_nets:
                    raise ValueError(f"{cell}: duplicate port label port.{item['net']}")
                port_nets.add(item["net"])
                continue
            pins = item.get("pins")
            if (type(item.get("rotation", 0)) is not int or item.get("rotation", 0) not in range(4)
                    or type(item.get("mirror", False)) is not bool):
                raise ValueError(f"{name}: invalid orientation")
            if key == "blocks":
                child = item.get("project")
                _validate(child, definitions, stack + (cell,))
                joined = item.get("joined", {})
                if (not isinstance(joined, dict) or not joined.keys() <= set(child.get("globals", ()))
                        or not all(isinstance(n, str) and spice.same_name(old, n) for old, n in joined.items())):
                    raise ValueError(f"{name}: inconsistent .GLOBAL nets")
                formals = {p["net"] for p in child["ports"]}
                if (item.get("kind") != "subcircuit" or not isinstance(pins, dict)
                        or set(pins) != formals or not all(isinstance(n, str) and n for n in pins.values())):
                    raise ValueError(f"{name}: symbol and child port map do not agree")
                continue
            process.validate_device(item)
    exposed = project.get("globals", [])
    below = {_parent_net(b, n) for b in project.get("blocks", []) for n in b["project"].get("globals", ())}
    if (not isinstance(exposed, list) or port_nets.intersection(exposed) or below - port_nets - set(exposed)
            or set(exposed) - below - _local_nets(project)):
        raise ValueError(f"{cell}: inconsistent .GLOBAL nets")
    if not names:
        raise ValueError(say(f"{Path(project['source']).name} に、素子もポートも見つかりません",
                             f"No supported devices or ports found in {Path(project['source']).name}"))
    if "fixed_masters" in project:
        static_bind.validate_project(project)
    elif "fixed_terminals" in project:
        raise ValueError("Missing fixed masters for extracted terminals")
    if "fixed_ports" in project:
        static_ports.validate_project(project)
    # Physical extraction identifies a private net by its full occurrence
    # path. A literal parent label must never grant access to that conductor.
    for net in _local_nets(project):
        block_name, slash, child_net = net.partition("/")
        if slash:
            for block in project.get("blocks", []):
                if (block["name"] == block_name and child_net not in block["pins"]
                        and child_net in nets(block["project"])):
                    raise ValueError(f"{cell}: ambiguous hierarchical net {net!r}. Rename the local net.")
    # Device IDs and physical unit labels are separate. For example, an
    # Xschem device M1[0] shadows the first unit of M1 with m=2.
    for _, device, label in _devices(project):
        if label != device["name"] and label in names:
            raise ValueError(f"{cell}: ambiguous parallel unit {label} also names an instance")
        if label == "port" and port_nets.intersection(process.points(device, TECH.grid_um)):
            raise ValueError(f"{cell}: ambiguous device and port terminal labels")


def _binding_digest(top, project, *, tap=False):
    # Canonicalized anchor positions survive cell reordering and GDS/OASIS
    # encoding. A swap between equal-size PCells must still change this digest.
    # The substrate taps are plain drawing, free to move like a wire. Only
    # sidecars of older versions include the place of one (tap).
    found = anchors(top, project) if tap else _anchors(top, project, None)
    rows = sorted((label, net, layer, point.x, point.y) for net, layer, point, label, _ in found)
    # A generated device and its editable copy deliberately have identical pins.
    rows.extend(sorted(device_copy.bindings(top)))
    rows.extend(sorted(project.get("fixed_masters", {}).items()))
    rows.extend(sorted(project.get("fixed_metal", {}).items()))
    for net, landing in sorted(project.get("fixed_ports", {}).items()):
        rows.append(("fixed_port", net, json.dumps(landing, sort_keys=True)))
    data = json.dumps([top.name, top.layout().dbu, rows], ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def is_bound(top, project, digest):
    """Whether this layout has the bindings of a sidecar, also of one from an older version."""
    return bool(digest) and any(digest == _binding_digest(top, project, tap=tap) for tap in (False, True))


def authenticate(top, project):
    """Validate a reopened schematic before its nets can authorize protected edits."""
    if top.name != project["cell"]:
        raise ValueError(f"Attach the schematic to its top cell {project['cell']}")
    anchors(top, project)
    if project.get("pending") or stale(project):
        # Keep this visible for Update. Mark stale imports pending even if the
        # original file reappears later, until a fresh update replaces the map.
        project.setdefault("pending", [])
        if not project["pending"]:
            project["pending"].append("Reload schematic source")
        return
    authenticate_source(project)


def authenticate_source(project):
    """Compare an attached project's data with a fresh Xschem export."""
    latest = read(project["source"])
    for key in ("cell", "revision", "pdk", "symbols", "header_symbol", "parameters", "devices", "ports", "blocks", "globals", "spice"):
        if latest.get(key) != project.get(key):
            raise ValueError(f"Stored {key} disagree with the saved Xschem hierarchy. Check layout and sidecar.")


def save(path, project, top=None, places=None, digest=None):
    _validate(project)
    if top is not None:
        project = dict(project, binding_sha256=digest or _binding_digest(top, project))
        if places:
            project["places"] = places
    _write(path, json.dumps(project, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def split(saved):
    """Take the layout part out of a sidecar and leave the schematic project."""
    return saved.pop("binding_sha256", None), saved.pop("places", None)


_KIT_FILE = re.compile(r"(.*?)/(libs\.(?:tech|ref)/.+)")


def _in_kit(path):
    """The present place of a file of the process kit.

    A saved design holds full paths. With Nix every version of the kit has a folder of its own, and the old
    folder goes away. Whether the content is still the same is for stale() to say.
    """
    found = _KIT_FILE.fullmatch(path)
    if not found or os.path.exists(path) and not path.startswith("/nix/store/"):
        return path
    kit = os.path.join(os.environ.get("PDK_ROOT", ""), TECH.name)
    # PDK_ROOT can hold a link to the kit. read() names some files before and some after it.
    if not found[1].endswith("/" + TECH.name):
        kit = os.path.realpath(kit)
    here = f"{kit}/{found[2]}"
    return here if os.path.exists(here) else path


def _follow_kit(project):
    project["source"] = _in_kit(project["source"])
    if "symbols" in project:
        project["symbols"] = {_in_kit(path): sha for path, sha in project["symbols"].items()}
    if "header_symbol" in project:
        project["header_symbol"] = _in_kit(project["header_symbol"])
    for block in project.get("blocks", []):
        _follow_kit(block["project"])


def load(path, top=None):
    project = json.loads(Path(path).read_text(encoding="utf-8"))
    _validate(project)
    digest, _ = split(project)
    if top is not None:
        if current(top).name != project["pdk"]:
            raise ValueError(f"Layout technology differs from schematic PDK {project['pdk']}")
        if not is_bound(top, project, digest):
            raise ValueError("Layout bindings differ from the sidecar. Open the matching layout and project.")
    _follow_kit(project)
    if top is not None:
        authenticate(top, project)
    return project


def terminal_map(project, prefix=""):
    """Physical anchor labels to logical Xschem pins, including parallel fingers."""
    result = {}
    for uid, d, label in _devices(project):
        reverse = project.get("fixed_terminals", {}).get(uid)
        pins = process.points(d, TECH.grid_um) if reverse is None else process.static_pin_names(d, reverse)
        plain = process.plain_points(d, TECH.grid_um) if reverse is None and d["model"] in process.MOS else ()
        # A wired MOS can be the other way round, see terminal_swap.
        turned = map(other_pin, pins) if reverse is None and d["model"] in process.MOS else ()
        for pin in dict.fromkeys((*pins, *plain, *turned)):
            result[prefix + label + "." + pin] = prefix + d["name"] + "." + pin.split("[", 1)[0]
    for port in project["ports"]:
        result[prefix + "port." + port["net"]] = prefix + port["name"] + ".p"
    for b in project.get("blocks", []):
        result.update(terminal_map(b["project"], prefix + b["name"] + "/"))
    return result


def count_terminals(names, anchors):
    """How many of the anchors are terminals. They come before labels and tagged wires.

    The map can name more, e.g. the second gate finger that only a bare PCell has.
    """
    seen = set()
    for a in anchors:
        if a.label not in names or a.label in seen:
            break
        seen.add(a.label)
    return len(seen)


class Bridge:
    """Private one-way mailboxes. Closing detaches without terminating Xschem."""
    def __init__(self, project):
        self._folder = tempfile.TemporaryDirectory(prefix="penguin-probe-")
        self._dir = Path(self._folder.name)
        self._child = None
        self.reindex(project)

    def reindex(self, project):
        """Refresh cross-probe identities without closing a user's Xschem window."""
        self.project = project
        for name in ("to-xschem", "to-klayout"):
            (self._dir / name).unlink(missing_ok=True)
        self._last = {}
        self._targets = {}
        self._terminals = terminal_map(project)
        self._pins = set(self._terminals.values())
        self._block_pins = {}
        self._devices = set()
        self.scopes = {}
        self._aliases = {}
        self._index(project, "", {})

    def _index(self, project, prefix, ports):
        self.scopes[prefix.rstrip("/")] = project["cell"]
        # A top-level label x1/A and a port A in x1 can denote distinct
        # conductors. Escape only the local net segment on the Tcl wire.
        for net in _local_nets(project):
            target = prefix + net.replace("%", "%25").replace("/", "%2F")
            owner = ports.get(net, prefix + net)
            self._aliases[target] = owner
            self._targets.setdefault(owner, target)
        for item in project["devices"] + project.get("blocks", []):
            self._devices.add(prefix + item["name"])
            if "array" in item:
                self._devices.add(prefix + item["array"])
            if "project" in item:
                connections = {pin: ports.get(n, prefix + n) for pin, n in item["pins"].items()}
                hidden = {n: ports.get(_parent_net(item, n), prefix + _parent_net(item, n))
                          for n in item["project"].get("globals", ())}
                for pin in connections:
                    name = prefix + item["name"]
                    self._block_pins[name + "." + pin] = name + "/port." + pin
                self._index(item["project"], prefix + item["name"] + "/", {**connections, **hidden})

    def launch(self):
        if self.disconnected:
            raise ValueError(say("Xschem が閉じられました。Update を押して、回路図との違いを確かめてください",
                                 "Xschem disconnected · press Update to check the saved schematic"))
        if self._child is not None:
            _write(self._dir / "raise", "1")
            return
        source = Path(self.project["source"])
        source.stat()  # Xschem would open an empty sheet under the name of a missing file.
        env = programs.xschem_environment(PENGUIN_BRIDGE=str(self._dir), PENGUIN_TCL=str(_DIR / "bridge.tcl"))
        self._child = subprocess.Popen(programs.xschem(source.parent, "--command", "source $::env(PENGUIN_TCL)", str(source)),
                                       cwd=source.parent, env=env)

    @property
    def disconnected(self):
        # The last Tcl tick may precede a discard, save or abrupt exit.
        # A mailbox without a managed child is also used for offline probes.
        return self._child is not None and self._child.poll() is not None

    @property
    def modified(self):
        if self.disconnected:
            return False
        try:
            return (self._dir / "modified").read_text().strip() == "1"
        except FileNotFoundError:
            return False

    def _current(self):
        return not (self.project.get("pending") or self.modified or self.disconnected or stale(self.project))

    def _send(self, message):
        path = self._dir / "to-xschem"
        if self._current():
            _write(path, message)
        else:
            path.unlink(missing_ok=True)

    def highlight(self, net, prefix=""):
        if prefix:
            target = prefix + net.replace("%", "%25").replace("/", "%2F")
            if not net or target in self._aliases:
                self._send("N" + target)
        elif not net or net in self._targets:
            self._send("N" + self._targets.get(net, ""))

    def highlight_instance(self, name):
        if name in self._devices:
            self._send("I" + name)

    def _valid_group(self, names):
        return (len(names) >= 2 and len(set(names)) == len(names)
                and all(name in self._devices for name in names)
                and len({name.rpartition("/")[0] for name in names}) == 1)

    def highlight_instances(self, names):
        names = tuple(dict.fromkeys(names))
        if len(names) == 1:
            self.highlight_instance(names[0])
        elif self._valid_group(names):
            self._send("M" + "\n".join(names))

    def highlight_terminal(self, label):
        target = self._terminals.get(label, label)
        if target in self._pins:
            self._send("T" + target)

    def cancel_highlight(self):
        """A new selection may have no target. Retire the preceding one."""
        (self._dir / "to-xschem").unlink(missing_ok=True)

    def discard_probes(self):
        """Drop both a pending delivery and any already decoded command."""
        self._last.clear()
        self._receive()

    def has_pending_probe(self):
        return bool(self._last) or (self._dir / "to-klayout").exists()

    def _receive(self):
        path = self._dir / "to-klayout"
        try:
            return path.rename(self._dir / "reading")
        except FileNotFoundError:
            return None

    def _poll(self, command):
        received = self._receive()
        if received:
            self._last.clear()
            data = received.read_text(encoding="utf-8")
            if data.startswith("N") and data[1:] in self._aliases:
                self._last["N"] = data[1:]
            elif data.startswith("B"):
                bits = data[1:].split("\n")
                if len(bits) > 1 and all(bit in self._aliases for bit in bits):
                    self._last["T"] = tuple(bits)
            elif data.startswith("I") and data[1:] in self._devices:
                self._last["I"] = data[1:]
            elif data.startswith("M"):
                names = tuple(data[1:].split("\n"))
                self._last["M"] = names if self._valid_group(names) else ()
            elif data == "C":
                self._last["M"] = ()
            elif data.startswith("T") and data[1:] in self._pins:
                self._last["T"] = data[1:]
            elif data.startswith("T") and data[1:] in self._block_pins:
                self._last["T"] = self._block_pins[data[1:]]
        # Validate only when a message arrives. An idle dock polls several
        # times per tick and must not hash the hierarchy for every poll.
        if self._last and not self._current():
            self._last.clear()
        return self._last.pop(command, None)

    def poll(self, prefix=""):
        return self._net(self._poll("N"), prefix)

    def _net(self, target, prefix):
        if target is None or prefix is None:
            return None
        if not prefix:
            return self._aliases[target]
        if target.startswith(prefix):
            local = target[len(prefix):]
            if "/" not in local:
                return local.replace("%2F", "/").replace("%25", "%")
        return None

    def _relative(self, command, prefix):
        target = self._poll(command)
        if isinstance(target, tuple):
            # Resolve each bus bit in the active occurrence, before port aliases
            # can collapse two sibling selections onto the same parent nets.
            bits = tuple(self._net(bit, prefix) for bit in target)
            return bits if all(bits) else None
        if target and prefix is not None and target.startswith(prefix):
            return target[len(prefix):]
        return None

    def poll_instance(self, prefix=""):
        return self._relative("I", prefix)

    def poll_instances(self):
        return self._poll("M")

    def poll_terminal(self, prefix=""):
        return self._relative("T", prefix)

    def close(self):
        self._folder.cleanup()


def _uid(name, index):
    return f"{_PREFIX}{name}:{index}"


def _bound_id(inst):
    uid = inst.property(_ID)
    return uid if isinstance(uid, str) and uid.startswith(_PREFIX) else None


def instance_name(inst):
    uid = _bound_id(inst)
    return uid[len(_PREFIX):].rsplit(":", 1)[0] if uid is not None else None


def _devices(project):
    for device in project["devices"]:
        for index in range(device["m"]):
            name = device["name"]
            label = name if device["m"] == 1 else f"{name}[{index}]"
            yield _uid(name, index), device, label


def _active_instance_ids(project):
    active = {uid for uid, _, _ in _devices(project)}
    active.update(_uid(b["name"], "block") for b in project.get("blocks", []))
    return active


def _instances(top, project, *, unbound=None):
    active = _active_instance_ids(project)
    found = {}
    for inst in top.each_inst():
        uid = _bound_id(inst)
        if uid is None:
            if unbound is not None:
                unbound.append(inst)
            continue
        if uid not in active:
            raise ValueError(f"{uid}: removed from schematic. Review and remove or rebind the old instance first.")
        if uid in found or inst.is_regular_array():
            raise ValueError(f"{uid}: duplicated or arrayed binding. Resolve before routing.")
        found[uid] = inst
    return found


def _ports(top, project):
    if "fixed_masters" in project:
        return {uid: label for uid, (label, _) in static_bind.ports(top, project).items()}
    expected = {_uid(port["name"], "port") for port in project["ports"]}
    result = []
    for layer in (_PIN, _M1):
        items = {}
        index = top.layout().find_layer(*layer)
        if index is not None:
            for shape in top.shapes(index).each():
                uid = shape.property(_ID)
                if not isinstance(uid, str) or not uid.startswith(_PREFIX):
                    continue
                if uid not in expected or uid in items:
                    raise ValueError(f"{uid}: removed or duplicated port")
                items[uid] = shape
        result.append(items)
    labels, pads = result
    if set(labels) != set(pads):
        raise ValueError("A port is missing its corresponding M1 pad or label")
    for uid, label in labels.items():
        # Native Combine writes a polygon even when a trim leaves an exact rectangle.
        pad = pads[uid]
        rectangle = pad.is_box() or (pad.is_polygon() and pad.polygon.is_box())
        if not label.is_text() or not rectangle or not pad.bbox().contains(label.text.trans.disp.to_p()):
            raise ValueError(f"{uid}: move the port pad and label together")
    return labels


def _port_anchors(labels, project):
    result = []
    for port in project["ports"]:
        text = labels.get(_uid(port["name"], "port"))
        if text is None or not spice.same_name(text.text_string, port["net"]):
            raise ValueError(f"{port['net']}: missing or mismatched port label")
        # _ports has checked the reviewed layer against the physical label.
        layer = project.get("fixed_ports", {}).get(port["net"], {}).get("layer", process.PORT_LAYER)
        result.append((port["net"], layer, text.text.trans.disp.to_p(), "port." + port["net"], ""))
    return result


def check_probe_ports(top, project):
    """Check bindings in each shared definition without extracting routes."""
    pending = [(top, project)]
    seen = set()
    while pending:
        cell, scope = pending.pop()
        if cell is None:
            raise ValueError(f"{scope['cell']}: missing block")
        if cell.cell_index() in seen:
            continue
        seen.add(cell.cell_index())
        _port_anchors(_ports(cell, scope), scope)
        for child in children(scope):
            pending.append((top.layout().cell(child["cell"]), child))


def _plan(project):
    ports = ((_uid(p["name"], "port"), p) for p in project["ports"])
    yield from process.plan(project, _devices(project), ports)


def plain_by_default():
    """New MOS are bare PCells. PENGUIN_DEVICES=wrapped is for tests of the older form."""
    return os.environ.get("PENGUIN_DEVICES") != "wrapped"


def is_plain(inst, d):
    """This device is the PCell of the PDK, without a well, a tap or a gate contact."""
    return process.may_be_plain(inst.cell, d)


def uses_plain(cell, project):
    """What a further device should be. A layout of an older version keeps its wrappers."""
    bound = _instances(cell, project)
    kinds = [is_plain(bound[uid], d) for uid, d, _ in _devices(project) if uid in bound and d["model"] in process.MOS]
    return any(kinds) if kinds else None


def rebuilds_plain(cell, project, d):
    """The form of a device that is gone, even if it was the only one."""
    plain = uses_plain(cell, project)
    if plain is None:
        # An older layout still has the cell of the wrapper.
        plain = plain_by_default() and cell.layout().cell(process.wrapper_name(d)) is None
    return plain and d["model"] in process.MOS


def device_cell(layout, library, d, plain):
    return plain and process.plain_cell(layout, library, d) or process.wrapper(layout, library, d)


@lru_cache(maxsize=256)
def _plain_reference(library, dbu, parameters):
    # Detached polygons only. A cell of the open layout can change or go away.
    layout = pya.Layout()
    layout.dbu = dbu
    return _masks(process.plain_cell(layout, library, dict(parameters)))


def _masks(cell):
    layout, found = cell.layout(), {}
    for name, pair in TECH.layers.items():
        index = layout.find_layer(*pair)
        region = pya.Region() if index is None else pya.Region(cell.begin_shapes_rec(index)).merged()
        if not region.is_empty():
            found[name] = region
    return found


def _size(d):
    return tuple((k, d[k]) for k in ("model", "w", "l", "nf") if k in d)


def _plain_masks(layout, d):
    return _plain_reference(_library(), layout.dbu, _size(d))


def plain_box(layout, d):
    box = pya.Box()
    for region in _plain_masks(layout, d).values():
        box += region.bbox()
    return box


def matches_plain(cell, d):
    """Compare the shapes. A file read without the library has no parameters."""
    wanted, found = _plain_masks(cell.layout(), d), _masks(cell)
    return wanted.keys() == found.keys() and all((found[k] ^ r).is_empty() for k, r in wanted.items())


def other_size(inst, d):
    """What this device would be in the schematic, if only its size differs. None if that is not certain.

    The size is read from the gates and then has to give exactly this cell again.
    """
    found = process.measured(_masks(inst.cell), d, inst.cell.layout().dbu)
    if found is None:
        return None
    try:
        same = matches_plain(inst.cell, found) if is_plain(inst, d) else inst.cell.name == process.wrapper_name(found)
    except (ValueError, RuntimeError):
        return None  # The PDK does not offer such a size.
    return found if same else None


def apply(top, project, *, plain=None):
    """Insert new units, update existing units in place, leave free geometry intact.

    With plain, a new MOS is the PCell of the PDK itself. Its well, taps and
    gate contacts are left to the user. By default the devices that are there decide,
    and a new layout gets the PCells.
    """
    ly = top.layout()
    if current(top) is not TECH or project["pdk"] != TECH.name or stale(project):
        raise ValueError(f"Reload the {TECH.name} schematic first")
    TECH.grid(ly.dbu)
    _validate(project)
    if "fixed_masters" in project:
        anchors(top, project)
        return
    _apply(top, project, _library(), {}, plain)


def _library():
    lib = pya.Library.library_by_name(TECH.name, TECH.name) or pya.Library.library_by_name(TECH.name)
    if lib is None:
        raise ValueError(f"Missing {TECH.name} PCell library. Start KLayout in the {TECH.name} Nix shell.")
    return lib


def _orientation(item):
    # Xschem's Y goes down. Its flip reflects X before a clockwise rotation.
    mirror = item.get("mirror", False)
    return pya.Trans((2 * mirror - item.get("rotation", 0)) % 4, mirror, 0, 0)


def _apply(top, project, lib, applied, plain):
    from . import device_edit
    ly = top.layout()
    existing = _instances(top, project)
    labels = _ports(top, project)
    for child in children(project):
        name = child["cell"]
        if name in applied:
            continue
        cell = ly.cell(name)
        if cell is None:
            cell = ly.create_cell(name)
        elif not cell.bbox().empty() and not (_instances(cell, child) or _ports(cell, child)):
            raise ValueError(f"{name}: unrelated layout cell already exists")
        _apply(cell, child, lib, applied, plain)
        applied[name] = cell
    # Stage added parts beyond the existing wires, including the leftmost
    # port and the full extent of long resistors and capacitor tap structures.
    positions = {uid: pya.Trans(round(x / ly.dbu), round(y / ly.dbu)) for uid, x, y in _plan(project)}
    wrappers = {}
    if plain is None:
        plain = uses_plain(top, project)
    if plain is None:
        plain = plain_by_default()
    for uid, d, _ in _devices(project):
        if uid in existing and static_bind.marked(existing[uid]):
            raise ValueError("Cannot regenerate a fixed master. Attach the matching sidecar.")
        if uid in existing and device_copy.is_copy(existing[uid]):
            device_copy.require_match(existing[uid], d)
            wrappers[uid] = existing[uid].cell
        else:
            wrappers[uid] = device_cell(ly, lib, d, is_plain(existing[uid], d) if uid in existing else plain)
        positions[uid] *= _orientation(d)
    half = round(process.PAD_HALF_UM / ly.dbu)
    gap = round(process.BLOCK_GAP_UM / ly.dbu)
    right = max(((positions[uid] * cell.bbox()).right for uid, cell in wrappers.items()), default=0)
    right = max(right, max((pos.disp.x + half for pos in positions.values()), default=0))
    for block in project.get("blocks", []):
        uid = _uid(block["name"], "block")
        wrappers[uid] = applied[block["project"]["cell"]]
        orient = _orientation(block)
        box = orient * wrappers[uid].bbox()
        positions[uid] = pya.Trans(right + gap - box.left, -box.bottom) * orient
        right += gap + box.width()
    staged = pya.Box()
    for uid, trans in positions.items():
        if uid not in existing and uid not in labels:
            box = wrappers[uid].bbox() if uid in wrappers else pya.Box(-half, -half, half, half)
            staged += trans * box
    if not top.bbox().empty() and not staged.empty():
        grid = TECH.grid(ly.dbu)
        offset = math.ceil((top.bbox().right - staged.left + process.STAGE_GAP_UM / ly.dbu) / grid) * grid
        positions = {uid: pya.Trans(offset, 0) * trans for uid, trans in positions.items()}
    for uid, wrapper in wrappers.items():
        if uid in existing:
            inst = existing[uid]
            if inst.cell_index != wrapper.cell_index():
                inst.cell_index = wrapper.cell_index()
                inst.delete_property(device_edit.CHANGED)
        else:
            inst = top.insert(pya.CellInstArray(wrapper.cell_index(), positions[uid]))
            inst.set_property(_ID, uid)
    for port in project["ports"]:
        uid = _uid(port["name"], "port")
        if uid in labels:
            if not spice.same_name(labels[uid].text_string, port["net"]):
                labels[uid].text_string = port["net"]
            continue
        trans = positions[uid]
        pad = top.shapes(ly.layer(*_M1)).insert(trans * pya.Box(-half, -half, half, half))
        pad.set_property(_ID, uid)
        label = top.shapes(ly.layer(*_PIN)).insert(pya.Text(port["net"], trans))
        label.set_property(_ID, uid)
    anchors(top, project)


def anchors(top, project, *, fixed_labels=None):
    """Get current terminal locations. Safe across placement and GDS round trips.

    Each is (net, layer, point, label, other net), see physical.Anchor.
    """
    return tied(top, _anchors(top, project, fixed_labels))


def tied(top, found):
    """Move the body terminal of each plain NMOS to a tap, if there is one."""
    if not any(layer == process.SUBSTRATE for _, layer, *_ in found):
        return found
    # The substrate is one conductor for the whole design. Any tap reaches it,
    # also one that is drawn in a parent or a child of the device's cell.
    def drawn(name):
        index = top.layout().find_layer(*TECH.layers[name])
        return pya.Region() if index is None else pya.Region(top.begin_shapes_rec(index)).merged()

    tie = process.body_tie(drawn)
    if tie is None:
        return found
    return [(net, layer, tie if layer == process.SUBSTRATE else point, *rest) for net, layer, point, *rest in found]


def _other_net(d, formal):
    """The net of this terminal if the MOS is the other way round. Only its source and drain are alike."""
    if d["model"] not in process.MOS or formal not in ("S", "D"):
        return ""
    other = d["pins"]["D" if formal == "S" else "S"]
    return "" if other == d["pins"][formal] else other


def _anchors(top, project, fixed_labels):
    from . import device_edit
    instances = _instances(top, project)
    fixed = "fixed_masters" in project
    extracted = static_bind.check(top, project, instances) if fixed else {}
    labels = _ports(top, project)
    result = []
    ly = top.layout()
    index = ly.find_layer(*_M1)
    local, plain, checked = {}, {}, set()
    for uid, d, label in _devices(project):
        inst = instances.get(uid)
        if inst is None or index is None:
            raise ValueError(f"{label}: missing or mismatched layout binding")
        trans = inst.cplx_trans
        marked = not fixed and device_edit.changed(inst)
        if not fixed:
            if static_bind.marked(inst):
                raise ValueError(f"{label}: missing fixed master correspondence")
            if device_copy.is_copy(inst):
                device_copy.require_match(inst, d, changed=marked)
            elif is_plain(inst, d):
                key = inst.cell_index, _size(d)  # Many devices share one cell. Compare it once.
                if not marked and key not in checked:
                    if not matches_plain(inst.cell, d):
                        raise ValueError(f"{label}: missing or mismatched layout binding")
                    checked.add(key)
                # Only the nominal terminal locations are shared. A marked
                # instance still needs its own check of the remaining metal.
                if key not in plain:
                    plain[key] = process.plain_points(d, ly.dbu)
                metal = _masks(inst.cell) if marked else None
                for terminal, (layer, point) in plain[key].items():
                    if marked and terminal != "BG":
                        if layer not in metal or not any(poly.inside(point) for poly in metal[layer].each()):
                            continue  # The user changed this device. Wires keep the terminals left.
                    formal = terminal.split("[", 1)[0]
                    result.append((d["pins"][formal], layer, trans * point, label + "." + terminal,
                                   _other_net(d, formal)))
                continue
            elif inst.cell.name != process.wrapper_name(d):
                raise ValueError(f"{label}: missing or mismatched layout binding")
        key = inst.cell_index, marked
        if uid not in extracted and key not in local:
            points = process.points(d, ly.dbu)
            metal = pya.Region(inst.cell.begin_shapes_rec(index)).merged()
            if marked:
                # The user changed this device. Wires keep the terminals left.
                points = {name: p for name, p in points.items() if any(poly.inside(p) for poly in metal.each())}
            elif (metal.count() != process.terminal_region_count(d, points)
                  or any(not any(poly.inside(p) for poly in metal.each()) for p in points.values())):
                raise ValueError(f"{label}: terminal geometry changed. Review generated cell.")
            local[key] = points
        terminals = extracted.get(uid) or local[key]
        if fixed and fixed_labels is not None:
            fixed_labels[uid] = static_bind.terminal_labels(inst.cell, terminals, d["pins"])
        for terminal, point in terminals.items():
            formal = terminal.split("[", 1)[0]
            # A person has confirmed which side of a drawn device is which.
            result.append((d["pins"][formal], process.PORT_LAYER, trans * point, label + "." + terminal,
                           "" if uid in extracted else _other_net(d, formal)))
    child_terms = {}
    for block in project.get("blocks", []):
        child = block["project"]
        name = block["name"]
        inst = instances.get(_uid(name, "block"))
        if inst is None or inst.cell.name != child["cell"]:
            raise ValueError(f"{name}: missing or mismatched block binding")
        if inst.cell_index not in child_terms:
            child_terms[inst.cell_index] = _anchors(inst.cell, child, None)
        trans = inst.cplx_trans
        for net, layer, point, label, other in child_terms[inst.cell_index]:
            net, other = _parent_net(block, net), other and _parent_net(block, other)
            result.append((net, layer, trans * point, name + "/" + label, "" if other == net else other))
    result.extend(_port_anchors(labels, project))
    return result
