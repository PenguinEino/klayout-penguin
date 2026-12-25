# SPDX-License-Identifier: GPL-3.0-or-later
"""TR-1um Xschem model contract, PCell construction and initial placement.

Dimensions are in micrometres. An adapter supplies validate_device, wrapper,
wrapper_name, points and plan. The schematic layer owns IDs and orientation.
"""
import math
import re
from typing import NamedTuple

try:
    import pya
except ImportError:
    import klayout.db as pya


from . import explain_tr1um as wording
from .tech import Violation
from .tr1um import TR1UM, active_roles as device_roles

_M1, _GC, _WN = (TR1UM.layers[k] for k in ("M1", "GC", "WN"))
PORT_LAYER = "M1"
SUBSTRATE = "PTAP"
PAD_HALF_UM = 1.5
BLOCK_GAP_UM = 20
STAGE_GAP_UM = 12


def terminal_region_count(device, points):
    # The capacitor ring has two halves joined by the well.
    return len(points) + int(device["model"] == "F_CSIO")



MOS = {"NMOS", "PMOS"}
# TR-1um symbol kind, PCell, terminal names, width and length ranges (µm).
# W/L stand for X/Y on the two-dimensional capacitor and diode PCells.
MODELS = {
    "NMOS": ("nmos", "fet_n", {"D", "G", "S", "BG"}, (3.4, 60), (1, 30)),
    "PMOS": ("pmos", "fet_p", {"D", "G", "S", "BG"}, (3.4, 60), (1, 30)),
    "DN": ("diode", "diode_n", {"PLUS", "MINUS"}, (3.6, 45), (3.6, 45)),
    "DP": ("diode", "diode_p", {"PLUS", "MINUS"}, (3.6, 45), (3.6, 45)),
    "F_RS": ("poly_resistor", "res_poly", {"PLUS", "MINUS"}, (4, 20), (20, 100)),
    "F_RR": ("poly_resistor", "res_diff", {"PLUS", "MINUS", "SUB"}, (2.8, 20), (13, 100)),
    "F_CSIO": ("polarized_capacitor", "moscap", {"1", "2", "3"}, (28.5, 120), (28.5, 120)),
}


# Ordered @pinlist in the TR-1um LVS symbol formats.
SPICE_TERMINALS = {
    "NMOS": ("D", "G", "S", "BG"), "PMOS": ("D", "G", "S", "BG"),
    "DN": ("PLUS", "MINUS"), "DP": ("PLUS", "MINUS"),
    "F_RS": ("PLUS", "MINUS"), "F_RR": ("PLUS", "MINUS", "SUB"),
    "F_CSIO": ("1", "2", "3"),
}


def reversed_static_order(device):
    # extract_static assigns D to the left diffusion when explicitly reversed.
    # For nf=1..3, TR-1um's XMOS4Transistor extracts the leftmost diffusion as S
    # and merges later fingers into finger 0 (01_Combiner, 02_Device and
    # 04_Custom.lvs), still writing (S, G, D, BG). Do not infer any reversal
    # from model suffixes or relax non-MOS, parallel or >=4-finger devices.
    nf = device.get("nf", 1)
    m = device.get("m", 1)
    if (device.get("model") not in ("NMOS", "PMOS")
            or type(nf) is not int or nf not in (1, 2, 3)
            or type(m) is not int or m != 1):
        raise ValueError("Unsupported reversed static terminal assignment")
    return ("S", "G", "D", "BG")


def validate_device(item):
    name = item["name"]
    pins = item.get("pins")
    if not isinstance(item.get("model"), str) or item["model"] not in MODELS:
        raise ValueError(f"{name}: unsupported device model")
    kind, _, terminals, width, length = MODELS[item["model"]]
    if (item.get("kind") != kind or not isinstance(pins, dict) or set(pins) != terminals
            or not all(isinstance(n, str) and n for n in pins.values())):
        raise ValueError(f"{name}: invalid model or pin map")
    if type(item.get("m")) is not int or item["m"] < 1:
        raise ValueError(f"{name}: invalid multiplicity")
    nf = item.get("nf", 1)
    if type(nf) is not int or nf < 1 or (nf != 1 and item["model"] not in MOS):
        raise ValueError(f"{name}: invalid number of fingers")
    for dim, (lo, hi) in (("w", width), ("l", length)):
        value = item.get(dim)
        if type(value) not in (int, float) or round(value, 1) != value:
            raise ValueError(f"{name}: invalid {dim}")
        if dim == "w":
            if round(value * 10) % nf:
                raise ValueError(f"{name}: finger width off grid")
            value = round(value / nf, 1)
        if not lo <= value <= hi:
            raise ValueError(f"{name}: invalid {dim} = {value:g} µm, the range is {lo:g} – {hi:g} µm")
    if kind == "poly_resistor" and item["w"] not in (2.8, 4, 6, 12, 20):
        raise ValueError(f"{name}: unsupported resistor width")


def wrapper_name(d):
    # Keep the TR-1um LVS deck's fet_n*/fet_p* flattening convention.
    fingers = f"_f{d['nf']}" if d.get("nf", 1) > 1 else ""
    return f"{MODELS[d['model']][1]}_pg1_{round(d['w'] * 10)}_{round(d['l'] * 10)}{fingers}"


def _terminals(device):
    model = device["model"]
    w, l = device["w"], device["l"]
    if model in ("DN", "DP"):
        active, tap = ("PLUS", "MINUS") if model == "DP" else ("MINUS", "PLUS")
        return [(active, 0, 0), (tap, -w / 2 - 7, 0)]
    if model == "F_CSIO":
        return [("1", 0, 0), ("2", -w / 2 - 4.6, 0), ("3", -w / 2 - 23, 0)]
    if model in ("F_RR", "F_RS"):
        pts = [("PLUS", -(l + 1) / 2, 0), ("MINUS", (l + 1) / 2, 0)]
        if model == "F_RR":
            pts.append(("SUB", 0, w / 2 + 12))
        return pts
    # The Xschem model gives total W. Shared source/drain regions alternate
    # across the PDK's contacted gate array and each region needs a landing.
    nf = device.get("nf", 1)
    pitch = l + 3
    left = -nf * pitch / 2
    gy = (w / nf / 2 + 4) * (1 if model == "NMOS" else -1)
    pts = []
    for i in range(nf + 1):
        suffix = f"[{i // 2}]" if i > 1 else ""
        pts.append(("SD"[i % 2] + suffix, left + i * pitch, 0))
    return pts + [("G", left - 5, gy), ("BG", left - 8, 0)]


def points(device, dbu):
    return {name: pya.DPoint(x, y).to_itype(dbu) for name, x, y in _terminals(device)}


def _pcell_parameters(d):
    nf = d.get("nf", 1)
    return dict(w=round(d["w"] / nf, 1), l=d["l"], n=nf)


def _variant(ly, lib, kind, parameters):
    """The PCell with exactly these values. It would draw other ones silently where they are out of its range."""
    index = lib.layout().pcell_id(kind)
    decl = lib.layout().pcell_declaration(index)
    names = [p.name for p in decl.get_parameters()]
    wanted = [parameters.get(p.name, p.default) for p in decl.get_parameters()]
    drawn = decl.coerce_parameters(lib.layout(), list(wanted))
    for name, value, result in zip(names, wanted, drawn):
        if name in parameters and abs(value - result) > 1e-9:
            raise ValueError(f"{kind}: {name} = {value:.12g} is not possible, the PCell would draw {result:.12g}")
    cell = ly.cell(ly.add_pcell_variant(lib, index, parameters))
    if cell.bbox().empty():
        raise ValueError(f"Empty TR-1um PCell {kind}")
    return cell


def plain_cell(ly, lib, d):
    """The PCell of the PDK itself, or None if this model still needs its wrapper."""
    if d["model"] not in MOS:
        return None
    return _variant(ly, lib, MODELS[d["model"]][1], _pcell_parameters(d))


def may_be_plain(cell, d):
    """By name only. A GDS file read without the library keeps no parameters."""
    return d["model"] in MOS and re.fullmatch(MODELS[d["model"]][1] + r"(\$\d+)?", cell.name) is not None


def measured(masks, d, dbu):
    """This MOS with the size that its cell really has, or None without an even row of gates."""
    if d["model"] not in MOS or "GC" not in masks:
        return None
    active = "AN" if d["model"] == "NMOS" else "AP"
    if active not in masks:
        return None
    gates = [p for p in (masks["GC"] & masks[active]).each_merged()]
    boxes = {(p.bbox().width(), p.bbox().height()) for p in gates}
    if len(boxes) != 1 or not all(p.is_box() for p in gates):
        return None
    (length, width), = boxes
    size = dict(d, w=round(width * dbu * len(gates), 6), l=round(length * dbu, 6))
    size.pop("nf", None)
    return dict(size, nf=len(gates)) if len(gates) > 1 or "nf" in d else size


def plain_points(d, dbu):
    """Terminals of the bare PCell as {name: (layer, point)}.

    Each finger has its own gate. The body is the well around the channel, or
    the substrate, which every P+ tap reaches. Nothing of it is in the cell.
    """
    nf, model = d.get("nf", 1), d["model"]
    result = {name: ("M1", point) for name, point in points(d, dbu).items() if name not in ("G", "BG")}
    # On the end of the gate, half way over its 1.2 µm extension.
    y = (d["w"] / nf / 2 + .6) * (1 if model == "NMOS" else -1)
    for i in range(nf):
        x = (i - (nf - 1) / 2) * (d["l"] + 3)
        result["G" + (f"[{i}]" if i else "")] = "GC", pya.DPoint(x, y).to_itype(dbu)
    result["BG"] = "PTAP" if model == "NMOS" else "WN", pya.Point()
    return result


def body_tie(region):
    """A point on a substrate tap, given the drawn masks. All of them share one substrate."""
    # Diffusion under a gate belongs to a PMOS, whether or not its well is drawn.
    taps = (region("AP") - region("WN")).not_interacting(region("GC"))
    return min((p.point_hull(0) for p in taps.each_merged()), default=None)


def pcell_landings(cell):
    """Only show terminals actually contacted in the bare TR-1um variant.

    In particular the MOS gate and body contacts belong to the wrapper.
    Never infer them from the device origin or create schematic bindings.
    """
    lib = cell.library()
    if lib is None or lib.name() != TR1UM.name:
        return {}
    model = next((m for m, spec in MODELS.items() if spec[1] == cell.pcell_name()), None)
    if model is None:
        return {}
    params = cell.pcell_parameters_by_name()
    if params.get("y0", "c") != "c":
        return {}
    nf = int(params.get("n", 1)) if model in MOS else 1
    dims = ("x", "y") if model in ("DN", "DP", "F_CSIO") else ("w", "l")
    if not all(k in params for k in dims):
        return {}
    device = dict(model=model, w=nf * params[dims[0]], l=params[dims[1]], nf=nf)
    layout = cell.layout()
    index = layout.find_layer(*_M1)
    if index is None:
        return {}
    metal = pya.Region(cell.begin_shapes_rec(index))
    return {name: point for name, point in points(device, layout.dbu).items()
            if any(poly.inside(point) for poly in metal.each())}


def role_guidance(role):
    if role == "PTAP":
        return "Keep the whole P+ substrate tap (PTAP) outside WN"
    if role == "NTAP":
        return "Keep the whole N+ well tap (NTAP) inside WN"
    where = "inside" if role == "AP" else "outside"
    return f"Keep the whole {role} diffusion {where} WN and clear of other gates"


def check_device_contacts(device, geometry):
    """Local contact contract for the generated TR-1um terminal structures."""
    model = device["model"]
    if geometry.reviewed_points is None and may_be_plain(geometry.cell, device):
        active = "AN" if model == "NMOS" else "AP"
        for name, (layer, point) in plain_points(device, geometry.dbu).items():
            if layer == "M1":
                geometry.require(name, point, "M1", "CO", active, subtract="GC")
        geometry.exclusive("G", "GC", geometry.layer("GC") & geometry.layer(active))
        return
    pads = geometry.reviewed_points or points(device, geometry.dbu)
    if model in MOS:
        active, tap = ("AN", "AP") if model == "NMOS" else ("AP", "AN")
        for name, point in pads.items():
            if name == "G":
                gate = geometry.require(name, point, "M1", "CO", "GC")
                channels = (gate & geometry.layer(active)).merged()
                if channels.count() != device.get("nf", 1):
                    geometry.fail(name, "gate contact does not reach every finger")
                # Diffusion, taps and gate straps may be shared. The area
                # that contributes W/L must be present once per finger.
                geometry.exclusive(name, "GC", channels)
            elif name == "BG":
                geometry.require(name, point, "M1", "CO", tap,
                                 role="PTAP" if model == "NMOS" else "NTAP")
            else:
                geometry.require(name, point, "M1", "CO", active, subtract="GC", role=active)
        return
    layers = {
        "DN": {"PLUS": "AP", "MINUS": "AN"},
        "DP": {"PLUS": "AP", "MINUS": "AN"},
        "F_RS": {"PLUS": "GR", "MINUS": "GR"},
        "F_RR": {"PLUS": "AR", "MINUS": "AR", "SUB": "AN"},
        "F_CSIO": {"1": "GC", "2": "AN", "3": "AP"},
    }
    for name, bottom in layers[model].items():
        geometry.require(name, pads[name], "M1", "CO", bottom)
    if model == "F_RR":
        # The substrate landing also straps the resistor's gate ring.
        ring = pya.DPoint(0, device["w"] / 2 + 6).to_itype(geometry.dbu)
        geometry.require("SUB", pads["SUB"], "M1", "CO", "GC", landing=ring)


def wrapper(ly, lib, d):
    name = wrapper_name(d)
    cell = ly.cell(name)
    if cell is not None:
        return cell
    cell = ly.create_cell(name)
    model = d["model"]
    contacts = points(d, ly.dbu)

    def place(kind, point, **parameters):
        variant = _variant(ly, lib, kind, parameters)
        cell.insert(pya.CellInstArray(variant.cell_index(), pya.Trans(point.x, point.y)))

    def well(enclosure):
        box = cell.bbox().enlarged(round(enclosure / ly.dbu))
        cell.shapes(ly.layer(*_WN)).insert(box)

    pcell = MODELS[model][1]
    if model in ("DN", "DP", "F_CSIO"):
        place(pcell, pya.Point(0, 0), x=d["w"], y=d["l"])
        if model == "DP":
            place("cont_n", contacts["MINUS"])
            well(7)
        else:
            place("cont_p", contacts["PLUS" if model == "DN" else "3"])
        return cell
    if model in ("F_RR", "F_RS"):
        place(pcell, pya.Point(0, 0), w=d["w"], l=d["l"])
        if model == "F_RR":
            # RR needs an N-well tie to its GC ring outside the device marker.
            y = d["w"] / 2
            gate = pya.DPoint(0, y + 6).to_itype(ly.dbu)
            place("cont_g", gate)
            place("cont_n", contacts["SUB"])
            cell.shapes(ly.layer(*_GC)).insert(pya.DBox(-1, y + 2, 1, y + 6))
            cell.shapes(ly.layer(*_M1)).insert(pya.DBox(-1, y + 6, 1, y + 12))
            well(10)
        return cell
    nm = model == "NMOS"
    nf = d.get("nf", 1)
    place(pcell, pya.Point(0, 0), **_pcell_parameters(d))
    place("cont_g", contacts["G"])
    place("cont_p" if nm else "cont_n", contacts["BG"])
    # Bring the gate to an M1 contact clear of the drain-side routing channel.
    gate = contacts["G"]
    half = round(0.5 / ly.dbu)
    poly = cell.shapes(ly.layer(*_GC))
    for i in range(nf):
        x = round((i - (nf - 1) / 2) * (d["l"] + 3) / ly.dbu)
        poly.insert(pya.Box(x - half, 0, x + half, gate.y))
    poly.insert(pya.Box(gate.x, gate.y - half, x + half, gate.y + half))
    if not nm:
        well(7)
    return cell


def plan(project, units, ports):
    max_w = max((d["w"] / d.get("nf", 1) for d in project["devices"]), default=0)
    max_l = max(((d["l"] + 3) * d.get("nf", 1) - 3 for d in project["devices"]), default=0)
    height = max(40, math.ceil(max_w) + 25)
    pitch = max(60, math.ceil(max_l) + 50, math.ceil(max_w) + 60)
    counts = {"NMOS": 0, "PMOS": 0, "other": 0}
    for uid, device, _ in units:
        model = device["model"]
        row = model if model in MOS else "other"
        y = {"NMOS": 0, "PMOS": height, "other": -pitch - 20}[row]
        yield uid, counts[row] * pitch, y
        counts[row] += 1
    supply = {d["pins"]["BG"]: (height if d["model"] == "PMOS" else 0)
              for d in project["devices"] if d["model"] in MOS}
    occupied = set()
    for uid, port in ports:
        x = (max(1, *counts.values()) - 1) * pitch + 12 + max_l if port["kind"] == "opin" else -22 - max_l
        y = supply.get(port["net"], height / 2)
        while (x, y) in occupied:
            x += 8 if port["kind"] == "opin" else -8
        occupied.add((x, y))
        yield uid, x, y


class Tap(NamedTuple):
    name: str
    active: str
    role: str
    width: float = 2.6


TAPS = {"cont_p": Tap("P+ substrate", "AP", "PTAP"),
        "cont_n": Tap("N+ well", "AN", "NTAP")}


def tap_shapes(kind, center, dbu):
    spec = TAPS[kind]
    pad = pya.Box(center, center).enlarged(round(spec.width / (2 * dbu)))
    cut = pya.Box(center, center).enlarged(round(.5 / dbu))
    return {spec.active: pya.Region(pad), "M1": pya.Region(pad), "CO": pya.Region(cut)}


def check_tap_cell(cell, kind):
    layout = cell.layout()
    expected = tap_shapes(kind, pya.Point(), layout.dbu)
    if cell.child_instances() or cell.properties():
        raise ValueError(f"{kind}: unexpected tap hierarchy or attributes")
    layers = {layout.find_layer(*TR1UM.layers[key]): region for key, region in expected.items()}
    if {i for i in layout.layer_indexes() if not cell.shapes(i).is_empty()} != layers.keys():
        raise ValueError(f"{kind}: unexpected layers in tap master")
    for i, wanted in layers.items():
        records = list(cell.shapes(i).each())
        if (len(records) != 1 or records[0].properties()
                or not (records[0].is_box() or records[0].is_polygon())
                or not (pya.Region(records[0].polygon) ^ wanted).is_empty()):
            raise ValueError(f"{kind}: unexpected geometry in tap master")


def _tap_location(state, kind, net, center, active):
    spec = TAPS[kind]
    layers = state.layers
    b = active.bbox()
    wn = layers["WN"]
    if center.x % state.grid or center.y % state.grid:
        return Violation("ERR01", "Snap tap center to the manufacturing grid", spec.active, b)
    if state.process._die is not None and not (active - state.process._die).is_empty():
        return Violation("INVALID", "Keep the tap inside the die", "SCRB", b)
    if kind == "cont_n":
        if not (active - wn).is_empty():
            return Violation("INVALID", "N+ well tap must be wholly inside WN", "WN", b)
        for pair in active.enclosed_check(wn, round(5 / state.dbu)).each():
            return state.process._gauge("AN.WN", "AN", "enclosure", pair, 5)
        if not wn.interacting(active).interacting(layers["AR"] + layers["AC"]).is_empty():
            return Violation("UNSUPPORTED", "Choose an ordinary N-well, outside resistor/capacitor wells", "WN", b)
        owners = state.probe("WN", center)
        if owners != {net}:
            names = tuple(sorted(owners | {net}))
            return Violation("SHORT" if owners else "UNKNOWN",
                             "WN belongs to " + (", ".join(sorted(owners)) or "an unassigned well")
                             + f", requested {net}", "WN", b, names)
    else:
        if not active.interacting(wn).is_empty():
            return Violation("INVALID", "P+ substrate tap must be outside WN", "WN", b)
        for pair in active.separation_check(wn, round(5 / state.dbu)).each():
            return state.process._gauge("WN.AP", "AP", "space", pair, 5)
    for key in ("GC", "GR", "AR", "AC", "PTECT", "ESD"):
        if not active.interacting(layers[key]).is_empty():
            return Violation("INVALID", f"Tap would touch existing {key}", key, b)


def tap_integrity(state, a, top):
    spec = TAPS[a.label]
    shapes = tap_shapes(a.label, a.point, state.dbu)
    body = shapes[spec.active]
    problem = _tap_location(state, a.label, a.net, a.point, body)
    if problem:
        return problem
    mask = top.layout().find_layer(63, 0)
    if mask is not None and not body.interacting(pya.Region(top.begin_shapes_rec(mask))).is_empty():
        return Violation("INVALID", "Move the tap outside MASK", spec.active, body.bbox())
    for layer in ("AN", "AP", "CO"):
        wanted = shapes.get(layer, pya.Region())
        if not (state.layers[layer].interacting(body) ^ wanted).is_empty():
            return Violation("INVALID", f"{a.net}: tap touches unexpected {layer}", layer, body.bbox())
    contacts = (spec.role, "M1", "CO")
    if (not (body - state._conductors[spec.role]).is_empty()
            or any(state.probe(k, a.point) != {a.net} for k in contacts)):
        return Violation("INVALID", f"{a.net}: {spec.name} tap lost its body or contact", "M1", body.bbox())


def static_pin_names(device, reverse):
    """Keep indexed anchor names consistent with the selected S/D order."""
    order = "DS" if reverse else "SD"
    for i in range(device.get("nf", 1) + 1):
        yield order[i % 2] + (f"[{i // 2}]" if i > 1 else "")
    yield "G"
    yield "BG"


def _finger_bases(device, geometry, gate, diff):
    """Prove a chain of channels separated by continuous shared diffusion."""
    nf = device.get("nf", 1)
    channels = sorted((gate & diff).each_merged(), key=lambda p: p.bbox().left)
    # Point contacts do not prove a shared diffusion conductor.
    sides = sorted((diff - gate).merged(True, 1).each(), key=lambda p: p.bbox().left)
    if len(channels) != nf or len(sides) != nf + 1:
        geometry.fail("G", f"expected {nf} channels and {nf + 1} diffusion islands")
    length = round(device["l"] / geometry.dbu)
    width = round(device["w"] / nf / geometry.dbu)
    bases = [pya.Region(side) for side in sides]
    for index, channel in enumerate(channels):
        box = channel.bbox()
        if not channel.is_box() or box.width() != length or box.height() != width:
            geometry.fail("G", f"finger {index + 1} has wrong W/L or nonrectangular channel")
        # Bounding boxes alone would accept notches, a detached neighbor
        # or two devices touching only at a corner. Check full opposing edges.
        left = pya.Box(box.left - 1, box.bottom, box.left, box.top)
        right = pya.Box(box.right, box.bottom, box.right + 1, box.top)
        if (sides[index].bbox().right != box.left or sides[index + 1].bbox().left != box.right
                or not (pya.Region(left) - bases[index]).is_empty()
                or not (pya.Region(right) - bases[index + 1]).is_empty()):
            geometry.fail("D", f"ambiguous shared diffusion at finger {index + 1}")
    return bases


def extract_static(device, geometry, reverse=False):
    """Recognize vertical fingers on a common gate with a separate body tie.

    Source and drain are electrically symmetric. Their proposed order is
    displayed in top coordinates for approval, never inferred from net names.
    """
    if device["model"] not in MOS or device.get("nf", 1) not in (1, 2, 3):
        geometry.fail("G", "static MOS extraction requires one to three fingers")
    layer = geometry.layer
    nm = device["model"] == "NMOS"
    active, tap = ("AN", "AP") if nm else ("AP", "AN")
    for name in TR1UM.layers.keys() - {active, tap, "GC", "CO", "M1", "WN"}:
        if not layer(name).is_empty():
            geometry.fail("G", f"unsupported device layer {name}")
    gate, diff, body, well = map(layer, ("GC", active, tap, "WN"))
    wrong_well = not well.is_empty() if nm else well.count() != 1 or not ((diff | body) - well).is_empty()
    if (any(region.count() != 1 or region.merged(True, 1).count() != 1 for region in (gate, diff, body))
            or not gate.interacting(body).is_empty() or not diff.interacting(body).is_empty()
            or wrong_well):
        geometry.fail("G", "ambiguous gate, diffusion, model or well")
    sides = _finger_bases(device, geometry, gate, diff)
    bases = dict(zip(static_pin_names(device, reverse), [*sides, gate, body], strict=True))
    count = len(bases)
    cuts, metal = layer("CO"), layer("M1")
    if cuts.count() != count or metal.count() != count or metal.merged(True, 1).count() != count:
        geometry.fail("G", "expected one isolated contact and metal island per terminal")
    if not cuts.interacting(gate).interacting(diff).is_empty():
        geometry.fail("G", "gate contact touches active diffusion")
    result = {}
    for pin, base in bases.items():
        cut = cuts.interacting(base)
        pad = metal.interacting(cut)
        if (cut.count() != 1 or pad.count() != 1 or cuts.interacting(pad).count() != 1
                or not (cut - base).is_empty() or not (cut - pad).is_empty()
                or not (cut ^ pya.Region(cut.bbox())).is_empty()
                or cut.bbox().width() != round(1 / geometry.dbu)
                or cut.bbox().height() != round(1 / geometry.dbu)):
            geometry.fail(pin, "ambiguous or missing M1/CO landing")
        result[pin] = cut.bbox().center()
    if len({str(point) for point in result.values()}) != len(bases):
        geometry.fail("G", "shared terminal contact")
    return result
