# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate native report contents against the verified inputs."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby, zip_longest
import os
import re
from pathlib import Path
import subprocess
import tempfile

from . import lvs_order, system, verify
from .tech import current, pya


def _pairs(db):
    """Keep both ends, including missing peers for legitimately unused pins."""
    def key(item):
        if item is None:
            return None
        return item.id() if isinstance(item, pya.Pin) else item.expanded_name()

    xref = db.xref()
    pairs = []
    for cp in xref.each_circuit_pair():
        if cp.status() != pya.NetlistCrossReference.Status.Match:
            raise ValueError("LVS database circuit mismatch")
        names = cp.first().name, cp.second().name
        pairs.append((names, "circuit"))
        for each in (xref.each_net_pair, xref.each_pin_pair, xref.each_device_pair, xref.each_subcircuit_pair):
            for pair in each(cp):
                if pair.status() != pya.NetlistCrossReference.Status.Match:
                    raise ValueError("LVS database correspondence mismatch")
                pairs.append((names, each.__name__, key(pair.first()), key(pair.second())))
    if not pairs:
        raise ValueError("Missing LVS database correspondence")
    return Counter(pairs)


_BOUNDARY = re.compile(rb"  R\(\(-?\d+ -?\d+\) \(\d+ \d+\)\)")


def _normalize_boundaries(lines, layout):
    """Only collapse a complete set of independently derived circuit rectangles."""
    derive = getattr(current().rules_type, "lvs_boundaries", None)
    if derive is None:
        return
    cells = {b" X(" + c.name.encode(): c for c in layout.each_cell()}
    positions = {}
    for i, line in enumerate(lines):
        if line == b"H(":
            break
        if _BOUNDARY.fullmatch(line):
            cell = cells.get(lines[i - 1])
            if cell is None or cell.name in positions:
                return  # Unrecognized formats must match the fresh report exactly.
            positions[cell.name] = i
    if not positions:
        return

    def rectangle(box):
        return b"  R((%d %d) (%d %d))" % (box.left, box.bottom, box.width(), box.height())

    for bounds in derive(layout, [layout.cell(name) for name in positions]):
        if all(lines[i] == rectangle(bounds[name]) for name, i in positions.items()):
            for i in positions.values():
                lines[i] = b"validated boundary"
            return


def _compact(lines):
    """Retain records the native netlist API drops, including device abstracts."""
    def group(line):
        if line.startswith((b" L(", b" C(", b" G(")):
            return "layers"
        if line.startswith((b"   R(", b"   Q(", b"   J(")):
            return "shapes"
        return None

    for kind, records in groupby(lines, group):
        if kind == "layers":
            # Keep the physical descriptor with its logical layer. In a
            # connectivity row only the neighbors are unordered.
            layers = []
            for line in records:
                if line.startswith(b" C(") and line.endswith(b")"):
                    layer, *neighbors = line[3:-1].split()
                    line = b" C(" + b" ".join([layer, *sorted(neighbors)]) + b")"
                layers.append(line)
            yield sorted(layers)
        elif kind == "shapes":
            yield lvs_order.shapes(records)
        else:
            yield from records


def _extraction(run, cell, source):
    """All that LVS read from the layout and compared, for a second run of the same deck."""
    contents, places = _read(run / "lvs.lvsdb", cell, source)
    return contents, lvs_order.extracted((run / "layout.extracted").read_bytes().decode("utf-8"), places)


def _contents(path, cell, source):
    return _read(path, cell, source)[0]


def _read(path, cell, source):
    # The native reader can silently ignore trailing bytes. Require exactly
    # the three complete sections emitted by this verifier's compact writer.
    raw = path.read_bytes()
    sections = [line for line in raw.splitlines() if not line.startswith(b" ")]
    if not raw.endswith(b"\n)\n") or sections != [b"#%lvsdb-klayout", b"J(", b")", b"H(", b")", b"Z(", b")"]:
        raise ValueError("Malformed LVS database sections")
    raw, places = lvs_order.database(raw, source)
    db = pya.LayoutVsSchematic()
    with tempfile.TemporaryDirectory() as tmp:
        settled = Path(tmp) / "settled.lvsdb"
        settled.write_bytes(raw)
        db.read(str(settled))
    layout, reference = db.netlist(), db.reference
    if (db.internal_layout().top_cell().name != cell or
            [c.name for c in layout.top_circuits()] != [cell] or
            [c.name for c in reference.top_circuits()] != [cell.upper()]):
        raise ValueError("Wrong LVS database top cell")
    # Layer declaration order and cell bounding boxes can vary between
    # identical deck runs. Compare actual local geometry in database units.
    layers = {name: db.layer_by_name(name) for name in db.layer_names()}
    placements = {}
    geometry = {}
    for circuit in layout.each_circuit():
        for each in (circuit.each_device, circuit.each_subcircuit):
            for instance in each():
                placements[circuit.name, each.__name__, instance.expanded_name()] = instance.trans.to_s()
        for net in circuit.each_net():
            for name, layer in layers.items():
                shapes = db.shapes_of_net(net, layer, False)
                geometry[circuit.name, net.expanded_name(), name] = sorted(p.to_s() for p in shapes.each())
    lines = raw.split(b"\n")
    _normalize_boundaries(lines, source)
    return (layout.to_s(), reference.to_s(), _pairs(db), db.internal_layout().dbu, placements, geometry,
            list(_compact(lines))), places


_PARTS = ("circuit", "reference", "correspondence", "unit", "placement", "geometry", "record")


def _difference(saved, fresh):
    """Where two extractions differ first, for the message."""
    for part, a, b in zip((*_PARTS, "extracted SPICE"), (*saved[0], saved[1]), (*fresh[0], fresh[1])):
        if a == b:
            continue
        if isinstance(a, dict):
            a, b = (sorted(map(repr, x.items())) for x in (a, b))
        elif isinstance(a, str):
            a, b = a.split("\n"), b.split("\n")
        elif not isinstance(a, list):
            a, b = [a], [b]
        first = next(((x, y) for x, y in zip_longest(a, b) if x != y), None)
        return f"{part}: saved {str(first and first[0])[:200]}, now {str(first and first[1])[:200]}"


def check(run, project, expected):
    tech = current()
    pdk = Path(os.environ["PDK_ROOT"]) / tech.name
    cell = project["cell"]
    drc = pya.ReportDatabase("")
    drc.load(str(run / "drc.lyrdb"))
    if (drc.top_cell_name != cell or drc.num_items() or not list(drc.each_category())
            or drc.generator != f"drc: script='{pdk / tech.drc_deck}'"):
        raise ValueError("Invalid DRC database")
    # A manifest can be rehashed along with an unrelated, self-consistent
    # report. Generate the comparison independently of every saved command,
    # path and executable, using only the checked GDS and project SPICE.
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        gds = work / "layout.gds"
        gds.write_bytes((run / "layout.gds").read_bytes())
        if verify.digest(gds) != expected:
            raise ValueError("Layout changed during report audit")
        source = pya.Layout()
        source.read(str(gds))
        try:
            saved = _extraction(run, cell, source)
        except Exception as exc:
            raise ValueError(f"Invalid LVS database: {exc}") from exc
        spice = work / "reference.spice"
        spice.write_text(project["spice"], encoding="utf-8", newline="\n")
        extracted, report = work / "layout.extracted", work / "lvs.lvsdb"
        executable = verify.verifier_identity()["executable"]

        def execute(deck, **params):
            cmd = [executable, "-b", "-r", str(pdk / deck)]
            for name, value in dict(input=gds, top_cell=cell, **params).items():
                cmd.extend(("-rd", f"{name}={value}"))
            return system.run(cmd, cwd=work, env=verify.verifier_env(), timeout=300,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")

        # The clean native XML is deterministic, including category definitions,
        # references, cell variants and empty items. Check the entire document.
        fresh = work / "drc.lyrdb"
        # Both decks only read the checked copies, so they can run at the same time.
        with ThreadPoolExecutor(2) as pool:
            drc_run = pool.submit(execute, tech.drc_deck, report=fresh)
            lvs_run = pool.submit(execute, tech.lvs_deck, circuit=spice, extracted=extracted, report=report,
                                  **dict(tech.lvs_options))
        result = drc_run.result()
        if (result.returncode or "WARNING rules disabled" in result.stdout
                or fresh.read_bytes() != (run / "drc.lyrdb").read_bytes()):
            raise ValueError("DRC database differs from verified layout")
        result = lvs_run.result()
        problem = "LVS database differs from verified layout or reference"
        if result.returncode or not tech.compare_lvs(result.stdout.splitlines()):
            raise ValueError(problem)
        now = _extraction(work, cell, source)
        if now != saved:
            raise ValueError(f"{problem} · {_difference(saved, now)}")
