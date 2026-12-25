# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay the actual native draw, Boolean or clipboard output in a detached cell."""
from . import editor, schematic, stock_candidate, stock_delete, twisted
from .tech import Violation, pya


def _insert(ed, top, additions, areas):
    for layer, index, shape in additions:
        copy = top.shapes(index).insert(shape)
        if copy.prop_id != shape.prop_id or copy.is_text() != shape.is_text():
            raise ValueError("Cannot confirm native shape type or properties")
        if shape.is_text():
            if copy.text != shape.text:
                raise ValueError("Cannot confirm native label")
            footprint = copy.bbox().enlarged(1)
        else:
            if stock_candidate.shape_value(copy) != stock_candidate.shape_value(shape):
                raise ValueError("Cannot confirm native draw result")
            footprint = copy.polygon
        # Replay annotations in the same batch. Only process layers have a
        # role in the occurrence markers used to locate electrical faults.
        if layer is not None:
            areas.setdefault(layer, pya.Region()).insert(footprint)

    # Validate after the entire batch: a pad and its label can arrive in
    # either order. A Boolean replacement can legally retain the port.
    port = schematic.process.PORT_LAYER
    if ed.project and port in areas:
        try:
            schematic._ports(top, ed.project)
        except ValueError as exc:
            return Violation("INVALID", str(exc), port, areas[port].bbox())
    return areas


def _apply(ed, top, layer, index, removed, added):
    if top.layout().find_layer(*ed.base.tech.layers[layer]) != index:
        raise ValueError("Draw layer changed")
    edits = {}
    for shape in removed:
        if not ed.top.shapes(index).is_valid(shape):
            raise ValueError("Invalid Boolean source")
        key = layer, shape.polygon.dup(), shape.prop_id, hash(shape)
        if key in edits:
            raise ValueError("Duplicate Boolean source")
        edits[key] = (stock_candidate.shape_value(shape),)
    sources = stock_candidate._sources(ed.top, top, edits, edits)
    area = pya.Region()
    for source in sources.values():
        area.insert(source.polygon)
        source.delete()
    return _insert(ed, top, ((layer, index, shape) for shape in added), {layer: area})


def assess(ed, index, removed, added, *, suspected=False):
    """Consume native Shape references synchronously in this callback only.

    After a preview with violations, first look for them near the drawing.
    """
    layout = ed.top.layout()
    layer = next((k for k, spec in ed.base.tech.layers.items() if layout.find_layer(*spec) == index), None)
    if layer is None or not (removed or added) or not all(
            s.is_box() or s.is_path() or s.is_polygon() for s in (*removed, *added)):
        return None, False
    if ed.stops_drawing:
        crossed = [f for s in added if not s.is_box() for f in twisted.faults(layer, pya.Region(s.polygon))]
        if crossed:
            return crossed[0], False
    if suspected and not removed and stock_delete.ready(ed):
        from . import click_window
        found = click_window.faults(ed, layer, added)
        # Whether metal has a net can also be decided far away.
        if found and found[0].rule != "UNKNOWN":
            return found[0], False
    return stock_delete.assess_shapes(ed, lambda top: _apply(ed, top, layer, index, removed, added))


def _paste(ed, indices, shapes):
    """Preserve clipboard order, multiplicity and cross-layer connectivity."""
    def edit(top):
        layers = {top.layout().find_layer(*spec): name
                  for table in (ed.base.tech.layers, ed.base.tech.labels) for name, spec in table.items()}
        additions = []
        for index, shape in zip(indices, shapes):
            if (index is None or not ed.top.layout().is_valid_layer(index)
                    or not top.layout().is_valid_layer(index)
                    or not (shape.is_text() or shape.is_box() or shape.is_path() or shape.is_polygon())
                    or ed.top.layout().get_info(index) != top.layout().get_info(index)):
                raise ValueError("Unsupported paste layer or shape")
            additions.append((layers.get(index), index, shape))
        return _insert(ed, top, additions, {})

    return edit


class PasteBaseline:
    """Reuse only the live baseline check, never the destination verdict."""
    verified = None

    def matches(self, ed):
        # Compare exact records once per definition on each motion. A change
        # may arrive before its geometry notification, including after Undo.
        inputs = stock_candidate.preview_inputs(ed)
        if inputs is not None and self.verified == (ed.base, inputs):
            return True
        self.verified = None
        if not ed.base.matches(ed.top, editor.anchors(ed.top, None), identities=True):
            return False
        if inputs is not None:
            self.verified = ed.base, inputs
        return True


def _local_paste(ed, index, batch, baseline):
    """Replay tagged metal in one verified window, including gaps between pads."""
    if ed.dirty or ed.project or ed.parent or ed.base.witnesses or ed.top.parent_cells():
        return None
    net = editor.tag(batch[0], editor.NET)
    if not net or any(not (s.is_box() or s.is_polygon() or s.is_path())
                      or editor.tag(s, editor.NET) != net or set(s.properties()) != {editor.NET}
                      for s in batch):
        return None
    polygons = [s.polygon for s in batch]
    if len(batch) > 1 and not all(poly.is_box() and poly.area() for poly in polygons):
        return None
    from . import move_window
    layer = next((k for k in ed.base.tech.routing
                  if ed.top.layout().find_layer(*ed.base.tech.layers[k]) == index), None)
    if layer is None or not baseline.matches(ed):
        return None
    window = move_window.isolate_addition(ed, layer, polygons[0], polygons[1:])
    if window is None:
        return None
    trial, before = window
    top = trial.top_cell()
    target = trial.find_layer(*ed.base.tech.layers[layer])
    _insert(ed, top, [(layer, target, s) for s in batch], {})
    current = editor.snapshot(top, None)
    faults = current.violations_since(before, drc=ed.mode != "Post Edit")
    if len(batch) > 1:
        # Two new islands in one component can tie for the short marker.
        # Distinct components have one new anchor each and are reported in
        # the same sorted wire order as the full trial.
        clusters = {current._cluster(layer, poly.point_hull(0)) for poly in polygons}
        if None in clusters or len(clusters) != len(batch):
            return None
        faults_to_check = [f for f in faults if f.rule != "SHORT"]
    else:
        faults_to_check = faults
    # Preserve the full extraction's marker order for tied edge pairs.
    return faults if len({f.rule for f in faults_to_check}) == len(faults_to_check) else None


def preview_paste(ed, indices, shapes, baseline):
    if not shapes or len(indices) != len(shapes) or not stock_delete.ready(ed):
        raise ValueError("Incomplete paste or inactive protection")
    if len(set(indices)) == 1:
        faults = _local_paste(ed, indices[0], shapes, baseline)
        if faults is not None:
            return faults
    faults, _ = stock_delete.shape_faults(ed, _paste(ed, indices, shapes), preview=True)
    return faults


def assess_paste(ed, indices, shapes):
    if not shapes or len(indices) != len(shapes):
        return None, False
    return stock_delete.assess_shapes(ed, _paste(ed, indices, shapes))
