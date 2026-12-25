#  This program source code file is part of KiCad, a free EDA CAD application.
#
#  Copyright (C) 2013-2017 CERN
#  Copyright The KiCad Developers, see AUTHORS.txt for contributors.
#  @author Tomasz Wlostowski <tomasz.wlostowski@cern.ch>
#  @author Maciej Suminski <maciej.suminski@cern.ch>
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, see https://www.gnu.org/licenses/
#
#  SPDX-License-Identifier: GPL-2.0-or-later
#  Modified for the Penguin KLayout fork, 2026-12-24.
#  KiCad 10.0.8, https://gitlab.com/kicad/code/kicad
#  commit e432beac2668303194ba2040274f9e5efe773fc0
#  Adapted from pcbnew/tools/pcb_selection_tool.cpp: GuessSelectionCandidates,
#  and hitTestDistance. Python over the candidates of overlap.py instead of a
#  GENERAL_COLLECTOR. A device takes the place of a footprint. A wire shape counts with its straight piece under the pointer, as a
#  KiCad track is one segment. Without the rules for silk screen, courtyards,
#  reference images and covered footprints.
"""Which of the overlapping objects an ordinary click means."""
import pya

from . import native_via

MAX_SLOP = 5  # Logical pixels
SIZE_RATIO = 1.5


def _steps(path):
    """The instances down to an object, whichever array member the click hit."""
    return tuple((str(s.inst()), s.inst().prop_id) for s in path.path)


def _distance(polygon, point):
    if polygon.inside(point):
        return 0.0
    return min(edge.euclidian_distance(point) for edge in polygon.each_edge())


def _slop(row, point, px, screen):
    from . import overlap
    most, found = MAX_SLOP * px, _distance(row.outline, point)
    if row.kind == overlap.LABEL:
        return min(max(found - most / 2, 0), most)
    box = row.outline.bbox()
    if row.path.is_cell_inst() and (box.width() > screen.width() or box.height() > screen.height()):
        return float("inf")  # Larger than the screen: only as a last resort.
    return min(found, most)


def _piece(outline, point, dbu):
    """Area of the straight piece of a wire at the pointer."""
    if outline.is_box():
        return outline.area()
    region, best = pya.Region(outline.to_itype(dbu)), []
    for mode in (pya.Polygon.TD_htrapezoids, pya.Polygon.TD_vtrapezoids):
        parts = [p.to_dtype(dbu) for p in region.decompose_trapezoids_to_region(mode).each()]
        near = min(_distance(p, point) for p in parts)
        best.append(max(p.area() for p in parts if _distance(p, point) <= near + dbu))
    return max(best)


def _is_via(path):
    if not path.is_cell_inst():
        return False
    library = path.path[-1].inst().cell.library()
    return library is not None and library.name() in {f"Penguin {name}" for name in native_via._libraries}


def _area(row, point, px, dbu):
    from . import overlap
    outline = row.outline
    if row.kind == overlap.CUT:
        # A via hides little. It must win over a short wire below it.
        return outline.area() / 4
    elif _is_via(row.path):
        return outline.area() / 16  # The square of half the cut. The outline is the metal.
    elif row.kind == overlap.WIRE:
        return _piece(outline, point, dbu)
    return outline.area()


def _on_layer(view, rows, point, px):
    """The rows that have something on the current layer here."""
    it = view.current_layer
    if it.at_end() or it.current().has_children() or it.current().layer_index() < 0:
        return []
    layer, cv = it.current().layer_index(), view.active_cellview()
    back = pya.VCplxTrans((cv.context_dtrans() * pya.CplxTrans(cv.layout().dbu)).inverted())
    shapes = cv.cell.begin_shapes_rec_touching(layer, back * pya.DBox(point, point).enlarged(px))
    owners = set()
    while not shapes.at_end():
        steps = tuple((str(s.inst()), s.inst().prop_id) for s in shapes.path())
        owners.update(steps[:n] for n in range(1, len(steps) + 1))
        shapes.next()
    return [r for r in rows if (_steps(r.path) in owners if r.path.is_cell_inst() else r.path.layer == layer)]


def _one_wire(rows):
    """Pieces of one conductor on one layer are no question. U widens the selection."""
    from . import overlap
    kept, seen = [], set()
    for row in rows:
        key = row.path.layer, row.net
        if row.kind == overlap.WIRE and row.net:
            if key in seen:
                continue
            seen.add(key)
        kept.append(row)
    return kept


def guess(view, point, rows, px):
    """Narrow the candidates like KiCad. overlap.find already leaves out what is inside a device.

    More than one is left only if it is really unclear.
    """
    if len(rows) < 2:
        return rows
    # Objects inside a cell are only here when the user selects through all levels.
    # Like KLayout, take those and not the cell around them. A device has none.
    around = {steps[:n] for steps in map(_steps, (r.path for r in rows)) for n in range(1, len(steps))}
    around |= {_steps(r.path) for r in rows if not r.path.is_cell_inst()}
    rows = [r for r in rows if not (r.path.is_cell_inst() and _steps(r.path) in around)]
    screen, dbu = view.box(), view.active_cellview().layout().dbu
    # Prefer exact hits to sloppy ones.
    slops = [_slop(r, point, px, screen) for r in rows]
    least = min(slops)
    rows = [r for r, s in zip(rows, slops) if s <= least + px]
    # A small object within a much larger one is the one that was meant.
    sized = sorted(((_area(r, point, px, dbu), i) for i, r in enumerate(rows)))
    kept = [sized[0][1]]
    for (before, _), (area, i) in zip(sized, sized[1:]):
        if area > before * SIZE_RATIO:
            break
        kept.append(i)
    rows = _one_wire([rows[i] for i in kept])
    # What is left has a similar size. Prefer the current layer.
    if len(rows) > 1:
        rows = _on_layer(view, rows, point, px) or rows
    return rows
