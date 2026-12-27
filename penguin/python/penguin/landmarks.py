# SPDX-License-Identifier: GPL-3.0-or-later
"""Snap targets in view coordinates, expressed in the attached cell's DBU."""
from dataclasses import dataclass

from fractions import Fraction
from heapq import heappush, heappushpop

import pya


@dataclass(frozen=True)
class Candidate:
    point: pya.Point
    kind: str
    edge: pya.Edge | None = None
    source: str = ""
    origin: pya.Point | None = None
    axis: str = ""
    occurrence: tuple = ()
    guides: tuple = ()  # At most one alignment.Guide per axis.
    sites: tuple = ()  # (axis, coordinate) of what pulls, for snap_pick.

    @property
    def description(self):
        if self.guides:
            aligned = " · ".join(g.description for g in self.guides)
            if self.kind == "Align":
                return aligned
            return " · ".join(filter(None, (" ".join(filter(None, (self.kind, self.source))), aligned)))
        source = "" if self.source == "Ruler" else self.source
        return " ".join(filter(None, (self.kind, source, self.axis)))


def pixel_size(ed):
    """Microns per logical screen pixel, including Retina displays."""
    window = pya.MainWindow.instance().windowHandle()
    return (window.devicePixelRatio() if window is not None else 1) / ed.view.viewport_trans().mag


def _limit(default, value, mode):
    # KLayout layer hierarchy overrides can be absolute, minimum or maximum.
    return min(value, default) if mode == 1 else max(value, default) if mode == 2 else value


def visible(view, node):
    """Use the canvas mask as well as the inherited visibility of the tree."""
    return view.is_layer_visible(node) if hasattr(view, "is_layer_visible") else node.visible_(True)


def displays(ed, layer=None):
    """How the view shows the shapes near this layer: (layer index, name, transformation, hierarchy levels).

    Ask again for every pointer position, since the user can hide a layer at any time.
    """
    view = ed.view
    cv = view.active_cellview_index
    if view.is_cell_hidden(ed.top.cell_index(), cv):
        return []
    # Routing layers and cuts have a common landing, device masks an enclosure.
    # Move and Paste can involve several layers at once.
    names = ed.base.tech.layers if layer is None else ed.base.process.snap_layers(layer)
    layout = ed.top.layout()
    layers = {layout.find_layer(*ed.base.tech.layers[name]): name
              for name in names if name in ed.base.tech.layers}
    layers.pop(None, None)
    found = []
    for node in view.each_layer():
        index = node.layer_index()
        if index not in layers or node.source_cellview_(True) != cv or not visible(view, node):
            continue
        lo, hi = view.min_hier_levels, view.max_hier_levels
        if node.has_lower_hier_level(True):
            lo = _limit(lo, node.lower_hier_level_(True), node.lower_hier_level_mode(True))
        if node.has_upper_hier_level(True):
            hi = _limit(hi, node.upper_hier_level_(True), node.upper_hier_level_mode(True))
        if hi <= max(0, lo):
            continue
        found.extend((index, layers[index], pya.ICplxTrans.from_dtrans(display, ed.dbu), max(0, lo), hi - 1)
                     for display in node.trans_(True))
    return found


def _polygons(ed, layer, area, *, identify=False, shown=None):
    """The visible shapes near an area. Pass the ``displays`` for several areas of one pointer position."""
    view = ed.view
    cv = view.active_cellview_index
    for index, name, layer_trans, lowest, highest in displays(ed, layer) if shown is None else shown:
        query = layer_trans.inverted() * area
        it = ed.top.begin_shapes_rec_touching(index, query.enlarged(1))
        try:
            it.shape_flags = pya.Shapes.SBoxes | pya.Shapes.SPolygons | pya.Shapes.SPaths
            it.min_depth = lowest
            it.max_depth = highest
            while not it.at_end():
                if not any(view.is_cell_hidden(s.inst().cell_index, cv) for s in it.path()):
                    trans = layer_trans * it.itrans()
                    polygon = it.shape().polygon
                    item = trans * polygon, polygon.is_box(), name
                    if identify:
                        path = tuple(s.inst().cell_index for s in it.path())
                        yield *item, (path, str(trans))
                    else:
                        yield item
                it.next()
        finally:
            # An active recursive iterator holds the live layout read-locked.
            it._destroy()


def visible_pin(ed, layer, point):
    return any(source == layer and polygon.inside(point)
               for polygon, _, source in _polygons(ed, layer, pya.Box(point, point)))


def _rulers(ed):
    # Annotations belong to the view, with points already in microns.
    ant = pya.Annotation
    for ruler in ed.view.each_annotation():
        pts = ruler.points
        outline = ruler.outline
        rid = ruler.id()
        if len(pts) == 1:
            yield rid, pts[0], pts[0]
        if outline == ant.OutlineBox:
            pts = [ruler.p1, ruler.p2]
        for i, (a, b) in enumerate(zip(pts, pts[1:])):
            if outline == ant.OutlineAngle and i not in (0, len(pts) - 2):
                continue
            if outline in (ant.OutlineDiag, ant.OutlineDiagXY, ant.OutlineDiagYX, ant.OutlineAngle):
                yield rid, a, b
            if outline in (ant.OutlineXY, ant.OutlineDiagXY, ant.OutlineBox):
                bend = pya.DPoint(b.x, a.y)
                yield rid, a, bend
                yield rid, bend, b
            if outline in (ant.OutlineYX, ant.OutlineDiagYX, ant.OutlineBox):
                bend = pya.DPoint(a.x, b.y)
                yield rid, a, bend
                yield rid, bend, b


def _intersection(first, second, grid):
    """Unique finite intersection. Never round a rational crossing onto metal."""
    x, y, u, v = first
    a, b, c, d = second
    dx, dy, ex, ey = u - x, v - y, c - a, d - b
    det = dx * ey - dy * ex
    t = (a - x) * ey - (b - y) * ex
    s = (a - x) * dy - (b - y) * dx
    if not det or not (min(0, det) <= t <= max(0, det) and min(0, det) <= s <= max(0, det)):
        return None
    nx, ny = x * det + dx * t, y * det + dy * t
    if nx % (grid * det) or ny % (grid * det):
        return None
    return pya.Point(nx // det, ny // det)


def _coordinates(edge):
    return edge.x1, edge.y1, edge.x2, edge.y2


def candidates(ed, layer, point, tol, *, limit=8, allowed=None):
    """Closest visible landmarks inside the circular cursor tolerance (DBU).

    Prefer discrete points to sliding along an edge. The caller checks nets,
    tool constraints and design rules before using a candidate.
    """
    cv = ed.view.active_cellview()
    if tol < 0 or not cv.is_valid() or cv.cell != ed.top or cv.context_path:
        return []
    area = pya.Box(point, point).enlarged(tol)
    found = {}

    def add(pos, kind, edge, source="Ruler", occurrence=()):
        d2 = (pos.x - point.x)**2 + (pos.y - point.y)**2
        if d2 > tol * tol or (allowed and not allowed(pos)):
            return
        key = pos.x, pos.y, source
        adjacent = source not in (layer, "Ruler")
        support = _coordinates(edge) if edge is not None else ()
        rank = (kind == "Edge", adjacent, d2, kind, key, support)
        if key not in found or rank < found[key][0]:
            found[key] = rank, Candidate(pos, kind, edge, source, occurrence=occurrence)

    def midpoint(a, b):
        return pya.DPoint((a.x + b.x) / 2, (a.y + b.y) / 2).to_itype(1)

    # Bound the additional work to 32*64 + 32*31/2 pairs, even in
    # dense views. Preserve ordinary landmarks outside these shortlists.
    rulers, shapes = [], []

    def keep(heap, limit, edge, identity):
        entry = (-edge.euclidian_distance(point), identity)
        (heappush if len(heap) < limit else heappushpop)(heap, entry)

    for rid, a, b in _rulers(ed):
        edge = pya.Edge(a.to_itype(ed.dbu), b.to_itype(ed.dbu))
        if not edge.bbox().touches(area):
            continue
        add(edge.p1, "Ruler end", edge)
        add(edge.p2, "Ruler end", edge)
        add(midpoint(edge.p1, edge.p2), "Ruler midpoint", edge)
        if a != b:
            keep(rulers, 32, edge, (rid, (a.x, a.y, b.x, b.y)))

    for polygon, rectangle, source, occurrence in _polygons(ed, layer, area, identify=True):
        if rectangle:
            box = polygon.bbox()
            add(midpoint(box.p1, box.p2), "Center", None, source, occurrence)
        for edge in polygon.each_edge():
            if not edge.bbox().touches(area):
                continue
            if rulers:
                keep(shapes, 64, edge, (source, occurrence, _coordinates(edge)))
            a, b = edge.p1, edge.p2
            add(a, "Corner", edge, source, occurrence)
            add(b, "Corner", edge, source, occurrence)
            add(midpoint(a, b), "Midpoint", edge, source, occurrence)
            dx, dy = b.x - a.x, b.y - a.y
            length2 = dx*dx + dy*dy
            dot = dx*(point.x - a.x) + dy*(point.y - a.y)
            if 0 < dot < length2:
                foot = pya.DPoint(a.x + dx*dot/length2, a.y + dy*dot/length2)
                add(foot.to_itype(1), "Edge", edge, source, occurrence)
    previous = []
    for _, (rid, coords) in sorted(rulers):
        # Annotations may have sub-DBU endpoints. Convert their decimal
        # coordinates before intersecting, independent of display rounding.
        # The ruler tool stores grid multiples as floats (2.3000000000000003).
        # Drop that noise at 1e-6 DBU, far below any real off-grid position.
        line = tuple(Fraction(str(round(n / ed.dbu, 6))) for n in coords)
        line = tuple(int(n) if n.denominator == 1 else n for n in line)
        for other_id, other in previous:
            if rid != other_id:
                q = _intersection(line, other, ed.base.grid)
                if q is not None:
                    add(q, "Intersection", None, occurrence=tuple(sorted((line, other))))
        previous.append((rid, line))
        for _, (name, path, segment) in shapes:
            q = _intersection(line, segment, ed.base.grid)
            if q is not None:
                # Keep source=Ruler even on the current layer. Only an
                # independent direct shape snap can acquire its island.
                add(q, "Intersection " + name, pya.Edge(*segment),
                    occurrence=(line, name, path, segment))
    # Keep coincident sources together so a crowded drawing layer cannot
    # evict the adjacent layer at the very first target.
    sites = {}
    for _, candidate in sorted(found.values()):
        sites.setdefault((candidate.point.x, candidate.point.y), []).append(candidate)
    return [candidate for group in sites.values() for candidate in group][:limit]


def paint(ed, markers, candidates, selected, everything=True, own=None, wire=None):
    """Append non-interactive marker geometry. The caller owns its lifetime.

    The selected target gets the marks of snap_marks, all others a small gray sign.
    Without ``everything`` only the selected target appears. ``own`` is the box
    of the shape in work, whose sides can be flush with another one, and ``wire`` a Path, see partner.
    """
    from . import snap_marks
    radius = 4 * pixel_size(ed)

    def draw(shape):
        marker = pya.Marker(ed.view)
        markers.append(marker)
        marker.color, marker.line_width, marker.dither_pattern = 0x79959B, 1, 1
        marker.set(shape)

    # Pins and geometric targets can coincide. Preserve the caller's priority.
    unique = {}
    for item in candidates:
        unique.setdefault(item.point, item)
    for item in unique.values() if everything else ():
        if selected is not None and item.point == selected or item.kind in ("", "Align"):
            continue
        p = item.point.to_dtype(ed.dbu)

        def vertex(x, y):
            return p + pya.DVector(x * radius, y * radius)

        if item.kind.startswith("Intersection"):
            draw(pya.DBox(vertex(-1, -1), vertex(1, 1)))
            draw(pya.DEdge(vertex(-1, -1), vertex(1, 1)))
            draw(pya.DEdge(vertex(-1, 1), vertex(1, -1)))
        elif item.kind == "Ruler end":
            draw(pya.DEdge(vertex(-1, -1), vertex(1, 1)))
            draw(pya.DEdge(vertex(-1, 1), vertex(1, -1)))
        elif item.kind == "Edge":
            draw(pya.DEdge(vertex(-1, 0), vertex(1, 0)))
            draw(pya.DEdge(vertex(0, -1), vertex(0, 1)))
        elif item.kind in ("Corner", "Center"):
            draw(pya.DBox(vertex(-1, -1), vertex(1, 1)))
        elif item.kind == "Midpoint":
            draw(pya.DPolygon([vertex(0, 1), vertex(-1, -1), vertex(1, -1)]))
        else:
            draw(pya.DPolygon([vertex(0, 1), vertex(1, 0), vertex(0, -1), vertex(-1, 0)]))
    if selected is not None and selected in unique:
        snap_marks.partner(ed, markers, unique[selected], own, wire)
