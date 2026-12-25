# SPDX-License-Identifier: GPL-3.0-or-later
"""Reviewed top-level ports on fixed layouts, independent of shape tessellation."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import json

from . import schematic as sch
from .tech import pya

# Only labels over noncanonical landings carry this property. Port IDs remain
# on property 122 so an approved Xschem instance rename can keep the same net.
LANDING = 127
_PREFIX = "penguin:landing:"


def _stamp(net, record):
    payload = json.dumps([net, record], ensure_ascii=False, sort_keys=True)
    return _PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _window(point, dbu):
    half = round(sch.process.PAD_HALF_UM / dbu)
    return pya.Box(point, point).enlarged(half)


def _covers_point(metal, point):
    # Polygon.inside includes boundary hits. Require metal on every side,
    # accepting the seam between adjacent shapes after merging.
    probe = pya.Region(pya.Box(point, point).enlarged(1))
    return (probe - metal).is_empty()


def label_layer(top, label):
    for name, pair in sch.TECH.labels.items():
        if top.layout().find_layer(*pair) == label.layer:
            return name
    raise ValueError("Unsupported port label layer")


def _landing(top, label):
    """Direct metal only. A pin on an underlying instance cannot serve as a pad."""

    point = label.text.trans.disp.to_p()
    dbu = top.layout().dbu
    window = _window(point, dbu)
    layer = label_layer(top, label)
    index = top.layout().find_layer(*sch.TECH.layers[layer])
    metal = pya.Region()
    if index is not None:
        for shape in top.shapes(index).each_touching(window):
            if shape.is_box() or shape.is_polygon() or shape.is_path():
                metal.insert(shape.polygon)
    local = (metal & pya.Region(window)).merged()
    for polygon in local.each():
        if polygon.inside(point) and _covers_point(pya.Region(polygon), point):
            # Region yields PolygonWithProperties, including when no properties
            # are present. Only the contours (including holes) belong on disk.
            plain = pya.Polygon(list(polygon.each_point_hull()))
            for index in range(polygon.holes()):
                plain.insert_hole(list(polygon.each_point_hole(index)))
            return plain
    raise ValueError(f"Port {label.text_string}: place the label inside direct top-level "
                     f"{layer} metal, away from edges and holes")


def _decode(net, record):
    bad = ValueError(f"Port {net}: invalid fixed landing")
    if (not isinstance(record, dict) or set(record) != {"layer", "dbu", "point", "footprint"}
            or record["layer"] not in tuple(sch.TECH.labels) or type(record["dbu"]) is not float
            or not 0 < record["dbu"] <= sch.TECH.grid_um
            or not isinstance(record["point"], list) or len(record["point"]) != 2
            or any(type(x) is not int for x in record["point"])
            or not isinstance(record["footprint"], str)):
        raise bad
    try:
        point = pya.Point(*record["point"])
        polygon = pya.Polygon.from_s(record["footprint"])
        metal = pya.Region(polygon)
        if (str(polygon) != record["footprint"] or not _covers_point(metal, point)
                or not metal.strange_polygon_check().is_empty()
                or not (metal - pya.Region(_window(point, record["dbu"]))).is_empty()):
            raise bad
    except (RuntimeError, TypeError, OverflowError) as exc:
        raise bad from exc
    return point, metal


def validate_project(project):
    records = project["fixed_ports"]
    if ("fixed_masters" not in project or not isinstance(records, dict) or not records
            or not records.keys() <= {p["net"] for p in project["ports"]}):
        raise ValueError("Missing or incompatible fixed port correspondence")
    for net, record in records.items():
        _decode(net, record)


def carry_forward(current, updated):
    if "fixed_ports" in current:
        updated["fixed_ports"] = deepcopy(current["fixed_ports"])
        validate_project(updated)


def _check_landing(top, label, net, record):
    point, footprint = _decode(net, record)
    if label_layer(top, label) != record["layer"]:
        raise ValueError(f"Port {net}: invalid fixed landing layer")
    if label.property(LANDING) != _stamp(net, record):
        raise ValueError(f"Port {net}: fixed landing identity differs from the reviewed label")
    if point != label.text.trans.disp.to_p() or record["dbu"] != top.layout().dbu:
        raise ValueError(f"Port {net}: keep the reviewed label at its fixed landing")
    # Permit routing additions and equivalent polygon splits/merges. A small
    # crossing wire left under the label cannot replace the reviewed landing.
    if not (footprint - pya.Region(_landing(top, label))).is_empty():
        raise ValueError(f"Port {net}: reviewed landing lost metal")


def ports(top, project):
    """Return each label and its canonical pad, or None for a reviewed landing."""
    from . import manual

    bound = "fixed_masters" in project
    records = project.get("fixed_ports", {})
    expected = {sch._uid(p["name"], "port"): p["net"] for p in project["ports"]}

    def shapes(pair):
        index = top.layout().find_layer(*pair)
        if index is None:
            return
        tagged = set()
        for shape in top.shapes(index).each():
            uid = shape.property(sch._ID)
            if uid is not None:
                if not bound:
                    raise ValueError("Layout already contains port or shape IDs. Attach its matching sidecar.")
                if (uid in tagged or uid not in expected
                        or (pair in sch.TECH.labels.values() and (not shape.is_text() or not sch.spice.same_name(shape.text_string, expected[uid])))
                        or (pair == sch._M1 and expected[uid] in records)):
                    raise ValueError(f"{uid}: unknown or duplicate port binding")
                tagged.add(uid)
            if pair in sch.TECH.labels.values() and str(shape.property(LANDING)).startswith(_PREFIX):
                if (not bound or not shape.is_text() or expected.get(uid) not in records
                        or not sch.spice.same_name(expected[uid], shape.text_string)):
                    raise ValueError("Unexpected fixed port marker. Attach the matching sidecar.")
            yield shape

    labels, pads = defaultdict(list), defaultdict(list)
    for pair in sch.TECH.labels.values():
        for shape in shapes(pair):
            if str(shape.property(manual.MANUAL)).startswith(manual.PREFIX):
                if (not manual.is_manual(shape) or shape.property(sch._ID) is not None
                        or shape.property(LANDING) is not None):
                    raise ValueError("Conflicting manual label and port properties")
                continue
            if shape.is_text():
                labels[shape.text_string].append(shape)
    half = round(sch.process.PAD_HALF_UM / top.layout().dbu)
    for shape in shapes(sch._M1):
        if shape.is_box() and shape.box.width() == shape.box.height() == 2*half:
            pads[shape.box.center()].append(shape)
    result = {}
    for uid, net in expected.items():
        hits = labels[net] or [s for name, found in labels.items() if sch.spice.same_name(name, net) for s in found]
        if len(hits) != 1:
            raise ValueError(f"Port {net}: expected one exact top-level label, found {len(hits)}")
        label = hits[0]
        matches = pads[label.text.trans.disp.to_p()] if label_layer(top, label) == sch.process.PORT_LAYER else []
        if bound and label.property(sch._ID) != uid:
            raise ValueError(f"Port {net}: keep the bound pad and label together")
        if net in records:
            _check_landing(top, label, net, records[net])
            pad = None
        elif not bound and not matches:
            if label.property(LANDING) is not None:
                raise ValueError(f"Port {net}: existing label property {LANDING} conflicts with binding")
            _landing(top, label)
            pad = None
        else:
            if len(matches) != 1:
                raise ValueError(f"Port {net}: expected one centered {2*sch.process.PAD_HALF_UM:g} µm "
                                 f"{sch.process.PORT_LAYER} pad, found {len(matches)}")
            pad = matches[0]
            if bound and pad.property(sch._ID) != uid:
                raise ValueError(f"Port {net}: keep the bound pad and label together")
        result[uid] = label, pad
    return result
