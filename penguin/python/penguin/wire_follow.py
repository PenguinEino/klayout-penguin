# SPDX-License-Identifier: GPL-3.0-or-later
"""Reshape the wires around moving metal so that no connection opens.

Move and Partial share this. A wire is read as straight legs from its merged
metal, whatever primitives draw it. When its contact moves, a leg slides and
its neighbours stretch, or it takes one more bend. The result is a proposal
only: the caller replays it in full before it accepts anything.
"""
from collections import defaultdict
from typing import NamedTuple

from . import editor, schematic
from .tech import Violation, pya
from .wording import pick

B, P, R = pya.Box, pya.Point, pya.Region
_SWAP = pya.Trans(pya.Trans.M45)


class Edit(NamedTuple):
    """One changed wire: remove these shapes, then add these values."""
    layer: str
    dropped: tuple  # (polygon, prop_id)
    added: tuple  # (value, prop_id or None, net)


class Plan(NamedTuple):
    edits: tuple
    lines: tuple  # (layer, net, region) of the reshaped wires, for the canvas
    faults: tuple  # Nets that have no reshaped wire at all


class Contact(NamedTuple):
    layer: str
    net: str
    box: pya.Box  # Where the wire and the moving metal meet
    direct: bool  # It touches something fixed, without a wire between them


class _Leg(NamedTuple):
    """A slid, stretched or bent leg, in a frame where it runs along X."""
    metal: pya.Region
    swap: pya.Trans
    old: pya.Box
    new: pya.Box  # The part at the moved contact
    ends: tuple  # Old and new end positions
    shift: int
    grown: tuple
    cut: tuple
    boxes: tuple


def _polygon(value):
    if isinstance(value, pya.Path):
        return value.polygon()
    return pya.Polygon(value) if isinstance(value, B) else value


def _geometry(s):
    return s.is_box() or s.is_path() or s.is_polygon()


def _hull(boxes):
    result = B()
    for box in boxes:
        result += box
    return result


def _column(metal, x, y, extent):
    """The covered interval across a wire at one point, or None."""
    low, high = extent.bottom, extent.top
    for hole in (R(B(x - 1, low, x + 1, high)) - metal).each_merged():
        b = hole.bbox()
        if b.bottom < y < b.top:
            return None
        if b.top <= y:
            low = max(low, b.top)
        else:
            high = min(high, b.bottom)
    return (low, high) if low < high else None


def _run(metal, point, extent):
    """The longest rectangle along X with the full width of the wire here."""
    column = _column(metal, point.x, point.y, extent)
    if column is None:
        return None
    left, right = extent.left, extent.right
    for hole in (R(B(left, column[0], right, column[1])) - metal).each_merged():
        b = hole.bbox()
        if b.right <= point.x:
            left = max(left, b.right)
        elif b.left >= point.x:
            right = min(right, b.left)
        else:
            return None
    return B(left, column[0], right, column[1])


def leg(metal, point, turn=True):
    """The straight leg through this point and the frame in which it is horizontal."""
    extent = metal.bbox()
    flat = _run(metal, point, extent)
    swapped = metal.transformed(_SWAP)
    tall = _run(swapped, _SWAP * point, swapped.bbox())
    options = [(box.width() / box.height(), box, trans)
               for box, trans in ((flat, pya.Trans()), (tall, _SWAP)) if box is not None and not box.empty()]
    if not options:
        return None
    ratio, box, trans = max(options, key=lambda item: item[0])
    if ratio >= 1:
        return box, trans
    if not turn:
        return None
    # The point is on a corner. Take the longest leg that starts there.
    row, column = _column(swapped, point.y, point.x, swapped.bbox()), _column(metal, point.x, point.y, extent)
    probes = [P((x + point.x) // 2, point.y) for x in row or ()] + [P(point.x, (y + point.y) // 2) for y in column or ()]
    legs = [found for found in (leg(metal, p, False) for p in probes)
            if found and (found[1].inverted() * found[0]).contains(point)]
    return max(legs, key=lambda item: item[0].width(), default=None)


def _span(u, width, grid):
    left = round((u - width / 2) / grid) * grid
    return left, left + width


def _side(metal, box):
    return [p.bbox() for p in (metal & R(box)).each_merged()]


def slide(metal, fixed, box, movers, d, grid, bend=None, hold=False, links=None):
    """Move the contact on one horizontal leg by d. Neighbours keep their place.

    Without a bend the whole leg slides. Its perpendicular neighbours grow or
    shrink, and fixed metal keeps a step to it. With a bend at that position
    only the part up to the contact slides. Hold also keeps a step to a wire
    that goes on straight behind either end. Links are the steps to fixed metal
    that the caller chose, with the metal that has to stay there, see wire_drag.
    """
    whole, held = R(box), metal & (fixed if links is None else links[1])
    rest, nubs = metal - whole, R()
    near = _hull(movers).enlarged(box.height())
    for part in rest.each_merged():
        # The end of the wire can overhang its leg, e.g. a pad drawn off center.
        if part.bbox().inside(near) and (R(part) & fixed).is_empty():
            nubs.insert(part)
    rest -= nubs
    free = rest - (fixed if links is None else links[1])
    width, across, along = box.height(), d.y, d.x
    above = _side(free, B(box.left, box.top, box.right, box.top + 1))
    below = _side(free, B(box.left, box.bottom - 1, box.right, box.bottom))
    left_end = _side(rest, B(box.left - 1, box.bottom, box.left, box.top))
    right_end = _side(rest, B(box.right, box.bottom, box.right + 1, box.top))
    taps = [p.bbox() for p in (fixed & whole).each_merged() if p.bbox().height() and p.bbox().width()]
    anchors = [(b.left, b.right) for b in above + below + taps]
    anchors += [(box.left, box.left)] * bool(left_end) + [(box.right, box.right)] * bool(right_end)
    mover = _hull(movers) & box
    if mover.empty():
        return None
    target = mover.moved(along, 0)
    # The contact owns an end of the leg when nothing fixed lies beyond it.
    owns_right = all(b <= mover.right for _, b in anchors) and not right_end
    owns_left = all(a >= mover.left for a, _ in anchors) and not left_end
    if owns_left and owns_right and anchors:
        owns_left, owns_right = (mover.left - box.left < box.right - mover.right,) * 2
        owns_right = not owns_left
    elif owns_left and owns_right:
        # A loose end stays where it is.
        owns_left = mover.left - box.left < box.right - mover.right
        owns_right = not owns_left
    x0 = box.left + (along if owns_left else 0)
    x1 = box.right + (along if owns_right else 0)
    grown, cut, steps = [], [], []
    if bend is None:
        lows = [a for a, _ in anchors] + ([] if owns_left else [box.left])
        highs = [b for _, b in anchors] + ([] if owns_right else [box.right])
        if across:
            if (left_end or right_end) and not hold or not anchors:
                return None  # Nothing would hold the open end in its place.
            for side, u in ((left_end, box.left), (right_end, box.right - width)):
                if side:
                    steps.append(B(u, min(box.bottom, box.bottom + across), u + width, max(box.top, box.top + across)))
            for side, facing in ((above, 1), (below, -1)):
                for b in side:
                    edge = box.top if facing > 0 else box.bottom
                    inner = (box.bottom if facing > 0 else box.top) + across
                    if (across > 0) != (facing > 0):
                        grown.append(B(b.left, edge, b.right, (box.bottom if across > 0 else box.top) + across))
                    elif (inner - edge) * facing > 0:
                        piece = B(b.left, edge, b.right, inner)
                        around = R(piece.enlarged(1, 0)) & free
                        if not (around ^ R(piece)).is_empty():
                            return None  # A branch or bend lies in the way.
                        cut.append(piece)
            for link in links[0] if links else ():
                steps.append(link)
                lows.append(max(link.left, box.left))
                highs.append(min(link.right, box.right))
            for tap in taps if links is None else ():
                a, b = _span(tap.center().x, min(width, max(tap.width(), width)), grid)
                steps.append(B(a, min(box.bottom, box.bottom + across), b, max(box.top, box.top + across)))
                lows.append(a)
                highs.append(b)
        lows.append(max(target.left, x0) if owns_left else target.left)
        highs.append(min(target.right, x1) if owns_right else target.right)
        x0 = min([x0] + lows) if owns_left else min(lows)
        x1 = max([x1] + highs) if owns_right else max(highs)
        if owns_right and along < 0:
            x1 = max(highs + [box.right + along])
        if owns_left and along > 0:
            x0 = min(lows + [box.left + along])
        new = B(x0, box.bottom, x1, box.top).moved(0, across)
        parts = [new]
    else:
        a, b = _span(bend, width, grid)
        steps = [B(a, min(box.bottom, box.bottom + across), b, max(box.top, box.top + across))]
        near = target.moved(0, across)
        if owns_right:
            far = B(min([box.left, a]), box.bottom, max([q for _, q in anchors] + [b]), box.top)
            new = B(a, box.bottom + across, max(x1, b), box.top + across)
        elif owns_left:
            far = B(min([q for q, _ in anchors] + [a]), box.bottom, max(box.right, b), box.top)
            new = B(min(x0, a), box.bottom + across, b, box.top + across)
        else:
            far = B(min(box.left, a), box.bottom, max(box.right, b), box.top)
            new = B(min(a, near.left), box.bottom + across, max(b, near.right), box.top + across)
        x0, x1 = far.left, far.right
        parts = [far, new]
    pieces = parts + grown + steps
    nubs.move(d)
    result = rest + held + nubs
    for piece in cut:
        result -= R(piece)
    for piece in pieces:
        if not piece.empty() and piece.width() and piece.height():
            result.insert(piece)
    return _Leg(result.merged(), pya.Trans(), box, new, ((box.left, box.right), (x0, x1)),
                across if bend is None else 0, tuple(grown), tuple(cut), (*pieces, *(p.bbox() for p in nubs.each() if p.is_box())))


def _back(found, trans):
    if found is None or trans == pya.Trans():
        return found
    return found._replace(metal=found.metal.transformed(trans), swap=trans)


def proposals(metal, fixed, movers, d, grid, space):
    """Reshaped metal for one moved contact, the plainest first."""
    found = leg(metal, movers[0].center())
    if found is None:
        return
    box, trans = found
    metal, fixed = metal.transformed(trans), fixed.transformed(trans)
    movers = [trans * b for b in movers]
    d = trans * d
    straight = slide(metal, fixed, box, movers, d, grid)
    if not d.y:
        if straight:
            yield _back(straight, trans)
        return
    stepped = not (fixed & R(box)).is_empty()
    if straight and not stepped:
        yield _back(straight, trans)
    mover = (_hull(movers) & box).moved(d.x, 0)
    if mover.empty():
        return
    u, half = mover.center().x, box.height() / 2
    far = box.left if u - box.left > box.right - u else box.right
    bends = [u]
    if abs(far - u) > 2 * box.height():
        # Neighbouring wires need their steps at different places.
        far += half if far < u else -half
        middle, pitch = (far + u) / 2, box.height() + space
        bends = [middle]
        for i in range(1, 5):
            bends += [x for x in (middle - i * pitch, middle + i * pitch) if min(u, far) < x < max(u, far)]
        bends += [u, far]
    for bend in bends:
        yield _back(slide(metal, fixed, box, movers, d, grid, bend), trans)
    if straight and stepped:
        yield _back(straight, trans)


def carry(metal, fixed, movers, d, grid, space):
    """Take the first leg along whole and let the next one do the stretching.

    This applies to a plain bend only, without a branch or a landing on it.
    """
    found = leg(metal, movers[0].center())
    if found is None:
        return
    box, trans = found
    back = trans.inverted()
    body = R(back * box)
    if not (fixed & body).is_empty():
        return
    rest = metal - body
    joints = [p.bbox() for p in (body.sized(grid) & rest).each_merged()]
    if len(joints) != 1:
        return
    moved = _Leg(None, trans, box, box.moved(trans * d), ((box.left, box.right),
                 (box.left + (trans * d).x, box.right + (trans * d).x)), (trans * d).y, (), (), (box.moved(trans * d),))
    for option in proposals(rest, fixed, joints, d, grid, space):
        if option:
            yield option._replace(metal=(option.metal + body.moved(d)).merged()), moved


def bridges(point, end, width):
    """Plain new wires from the old contact to the moved one."""
    if point.x == end.x or point.y == end.y:
        yield [point, end]
    else:
        yield [point, P(end.x, point.y), end]
        yield [point, P(point.x, end.y), end]


def _reshape(value, found):
    """Carry a drawn box or path through the change of its leg."""
    back = found.swap.inverted()
    value = value.transformed(found.swap)
    (a, b), (c, e) = found.ends
    old = found.old

    def end(x):
        return c if x == a else e if x == b else x

    def resize(box):
        if (old.contains(box.p1) and old.contains(box.p2) and box.height() == old.height()):
            box = B(end(box.left), box.bottom + found.shift, end(box.right), box.top + found.shift)
        else:
            for piece in found.grown:
                union = box + piece
                if box.touches(piece) and union.area() <= box.area() + piece.area():
                    box = union
            for piece in found.cut:
                if (box & piece) == piece and (R(box) - R(piece)).count() == 1:
                    left, = (R(box) - R(piece)).each()
                    box = left.bbox() if left.is_box() else box
        return box

    if isinstance(value, B):
        value = resize(value)
    elif isinstance(value, pya.Path):
        points = list(value.each_point())
        half, last = value.width // 2, len(points) - 1
        moved = list(points)
        for i in range(last):
            p, q = points[i], points[i + 1]
            if p.x != q.x and p.y != q.y:
                continue
            body = B(p, q).enlarged(half if p.x == q.x else 0, half if p.y == q.y else 0)
            ext = value.bgn_ext if i == 0 else 0, value.end_ext if i + 1 == last else 0
            if p.y == q.y and old.contains(body.p1) and old.contains(body.p2) and body.height() == old.height():
                for j, extra, sign in ((i, ext[0], 1 if p.x > q.x else -1), (i + 1, ext[1], 1 if q.x > p.x else -1)):
                    x = moved[j].x
                    if j in (0, last):
                        tip = points[j].x + sign * extra
                        x += end(tip) - tip
                    moved[j] = P(x, points[j].y + found.shift)
            elif p.x == q.x and (i == 0 or i + 1 == last):
                # A separate path may end on the leg that slides.
                capped = B(body.left, min(p.y, q.y) - (ext[0] if p.y < q.y else ext[1]),
                           body.right, max(p.y, q.y) + (ext[1] if p.y < q.y else ext[0]))
                box = resize(capped)
                for j, inner in ((i, i + 1), (i + 1, i)):
                    if j not in (0, last):
                        continue
                    low = points[j].y < points[inner].y
                    dy = (box.bottom - capped.bottom) if low else (box.top - capped.top)
                    moved[j] = P(moved[j].x, moved[j].y + dy)
        value = value.dup()
        value.points = moved
    return value.transformed(back)


class Rig:
    """The wires around one selection, read once per gesture before anything moves."""

    def __init__(self, ed, uids, selected, base=None):
        self.base = base = base or ed.base
        top = ed.top
        tech, layout = base.tech, top.layout()
        self.grid = base.grid
        indices = {k: layout.find_layer(*spec) for k, spec in tech.layers.items()}
        self.indices = {k: i for k, i in indices.items() if i is not None}
        units = schematic._instances(top, ed.project) if ed.project else {}
        moving = [units[uid] for uid in uids]
        names = [k for k in self.indices if k in tech.routing or any(k in pair for pair in tech.connections)]
        self.moving, self.fixed = {}, {}
        for k in names:
            here, there = R(), R()
            for inst in top.each_inst():
                if inst.cell.bbox_per_layer(self.indices[k]).empty():
                    continue
                local = R(inst.cell.begin_shapes_rec(self.indices[k]))
                into = here if inst in moving else there
                for trans in inst.cell_inst.each_cplx_trans():
                    into += local.transformed(trans)
            self.moving[k], self.fixed[k] = here.merged(), there.merged()
        self.shapes = defaultdict(list)  # Wires and cuts that may be redrawn
        self.pads = defaultdict(R)
        for k in names:
            for s in top.shapes(self.indices[k]).each():
                if not _geometry(s):
                    continue
                if (k, hash(s)) in selected:
                    self.moving[k] += R(s.polygon)
                elif s.property(schematic._ID) is not None:
                    self.fixed[k] += R(s.polygon)
                    self.pads[k].insert(s.polygon)
                else:
                    value = s.box if s.is_box() else s.path if s.is_path() else s.polygon
                    self.shapes[k].append((value.dup(), s.prop_id, editor.tag(s, editor.NET)))
        self.extent = _hull([region.bbox() for region in self.moving.values()])
        self.routing = [k for k in tech.routing if k in self.indices]
        # What must keep its place on a wire: cut landings and labels.
        self.held = {k: self.fixed[k].dup() for k in self.routing}
        for stack in tech.landings.values():
            sizes = dict(stack)
            cut = next(k for k in sizes if k not in tech.routing)
            for k in sizes.keys() & set(self.routing):
                for value, _, _ in self.shapes.get(cut, ()):
                    self.held[k].insert(_polygon(value).bbox().enlarged(base._u(sizes[k] - sizes[cut])))
        self.labels = defaultdict(R)
        for a in base.anchors:
            if a.label.startswith("label.") and a.layer in self.routing:
                box = B(a.point, a.point).enlarged(self.grid)
                self.labels[a.layer].insert(box)
                self.held[a.layer].insert(box)
        self.wires = {k: R() for k in self.routing}
        for k in self.routing:
            for value, _, _ in self.shapes[k]:
                self.wires[k].insert(_polygon(value))
            self.wires[k].merge()
            self.held[k].merge()
            self.moving[k].merge()
        self.pieces = {k: [(p, self._net(k, p)) for p in self.wires[k].each()] for k in self.routing}
        self.contacts, self.rigid = [], []
        self._contacts()
        self._others = {}
        self.upright = {}
        for c in self.contacts:
            piece = next((p for p, _ in self.pieces[c.layer] if not (R(p) & R(c.box)).is_empty()), None)
            found = leg(R(piece), c.box.center()) if piece is not None and not c.direct else None
            self.upright[c] = bool(found) and found[1] != pya.Trans()

    def _net(self, layer, polygon):
        owners = self.base.probe(layer, polygon.point_hull(0))
        return next(iter(owners)) if len(owners) == 1 else ""

    def _contacts(self):
        base = self.base
        seen = {k: R() for k in self.routing}
        for k in self.routing:
            touching = self.moving[k].sized(self.grid)
            for metal, direct in ((self.wires[k], False), (self.fixed[k], True)):
                for patch in (touching & metal).each_merged():
                    box = patch.bbox()
                    if direct and not seen[k].interacting(R(patch)).is_empty():
                        continue
                    point = self._inside(patch)
                    owners = base.probe(k, point)
                    if len(owners) > 1:
                        raise ValueError(pick(f"配線の持ち主が決まりません · {', '.join(sorted(owners))}",
                                              f"Ambiguous wire at the moving contact · {', '.join(sorted(owners))}"))
                    if not direct:
                        seen[k].insert(patch)
                    self.contacts.append(Contact(k, next(iter(owners), ""), box, direct))
        if not self.contacts:
            return
        for piece in self._loose():
            self.rigid.append(piece)
        for k in self.routing:
            carried = R()
            for piece in self.rigid:
                carried += piece.get(k, R())
            if not carried.is_empty():
                self.contacts = [c for c in self.contacts
                                 if c.layer != k or c.direct or carried.interacting(R(c.box)).is_empty()]

    @staticmethod
    def _inside(patch):
        point = patch.bbox().center()
        return point if patch.inside(point) else patch.point_hull(0)

    def _loose(self):
        """Wires between parts of the moving metal travel with it as they are.

        The open end of an unfinished wire stays, unless it lies on the device.
        """
        links = defaultdict(set)
        for a, b in self.base.tech.connections:
            links[a].add(b)
            links[b].add(a)
        cuts = {k: R([_polygon(v) for v, _, _ in shapes]).merged()
                for k, shapes in self.shapes.items() if k not in self.routing}
        metal = {**cuts, **self.wires}
        left = {k: region.dup() for k, region in metal.items()}
        for c in self.contacts:
            start = left[c.layer].interacting(R(c.box))
            if c.direct or start.is_empty():
                continue
            found, front = defaultdict(R), [(c.layer, start)]
            while front:
                k, region = front.pop()
                found[k] += region
                left[k] -= region
                for other in links[k]:
                    if other in left:
                        reached = left[other].interacting(region)
                        if not reached.is_empty():
                            front.append((other, reached))
            tied = any(not region.interacting(there).is_empty()
                       for k, region in found.items()
                       for there in (self.fixed.get(k, R()), self.labels.get(k, R()),
                                     *(self.fixed.get(o, R()) for o in links[k] if k not in self.routing)))
            ends = sum(not found[o.layer].interacting(R(o.box)).is_empty() for o in self.contacts
                       if not o.direct and o.layer in found)
            inner = all((region - R(self.extent)).is_empty() for region in found.values())
            if not tied and (ends > 1 or inner):
                yield dict(found)

    def attached(self):
        """Every drawn shape that some plan may change, as (value, prop_id, net) by layer."""
        result = {}
        for k, shapes in self.shapes.items():
            reach = R([p for p, _ in self.pieces.get(k, ())
                       if any(c.layer == k and not c.direct and R(p).interacting(R(c.box)).count() for c in self.contacts)])
            for piece in self.rigid:
                reach += piece.get(k, R())
            found = [s for s in shapes if not (R(_polygon(s[0])) & reach).is_empty()]
            if found:
                result[k] = found
        return result

    def _other(self, layer, net):
        """Metal of other nets that keeps its place, and the moving part of it."""
        key = layer, net
        if key not in self._others:
            own = self.base.region(net, layer)
            here = self.moving[layer] - own
            self._others[key] = (self.fixed[layer] - own).merged(), here
        return self._others[key]

    def plan(self, trans):
        """Reshape every attached wire for this transform of the moving metal."""
        shift = trans * P() - P()

        def lead(contact):
            # Of parallel wires, the one in front gives way first.
            c = contact.box.center()
            return (-c.x * shift.x if self.upright.get(contact) else -c.y * shift.y), -c.x * shift.x

        order = sorted(self.contacts, key=lead)
        best = None
        for _ in range(4):
            result, failed = self._arrange(trans, order)
            if best is None or len(result.faults) < len(best.faults):
                best = result
            if not failed or order[:len(failed)] == failed:
                break
            # Give the wire that found no room the first choice.
            order = failed + [c for c in order if c not in failed]
        return best

    def _arrange(self, trans, order):
        grid, base = self.grid, self.base
        current = {k: [[R(p), net, [], p] for p, net in pieces] for k, pieces in self.pieces.items()}
        carried = {k: R() for k in self.routing}
        moves = []
        for piece in self.rigid:
            for k, region in piece.items():
                moves.append((k, region))
                if k in carried:
                    carried[k] += region
        for k, region in carried.items():
            if not region.is_empty():
                current[k] = [entry for entry in current[k] if entry[0].interacting(region).is_empty()]
        faults, lines, failed = [], [], []
        pending = list(order)
        while pending:
            contact = pending.pop(0)
            layer, net, box, direct = contact
            center = box.center()
            goal = trans * center
            d = goal - center
            if d == pya.Vector():
                continue
            fresh = None
            space, least = base.rules[layer].space, base.rules[layer].width
            entry = None if direct else next(
                (e for e in current[layer] if not (e[0] & R(box)).is_empty()), None)
            if entry is None:
                entry = [R(), net, [], None]
                current[layer].append(entry)
            metal = entry[0]
            group = [box]
            found = None if metal.is_empty() else leg(metal, center)
            width = least
            if found:
                width = found[0].height()
                inside = found[1] * found[0]
                same = [c for c in pending if c.layer == layer and not c.direct and inside.touches(c.box)
                        and inside.contains(c.box.center()) and trans * c.box.center() - c.box.center() == d]
                group += [c.box for c in same]
                pending = [c for c in pending if c not in same]
            others = self._other(layer, net)
            pads = others[1].transformed(trans)
            own = (self.moving[layer] - others[1]).transformed(trans)
            blocked = others[0] + pads
            waiting = R([pya.Polygon(c.box) for c in pending if c.layer == layer and c.net != net and not c.direct])
            for other, name, *_ in current[layer]:
                # A wire that still has to follow will look for its own way.
                if other is not metal and name != net and (other & waiting).is_empty():
                    blocked += other
            for region in (piece.get(layer) for piece in self.rigid):
                if region is not None and net != self._net(layer, next(region.each())):
                    blocked += region.transformed(trans)
            options = []
            if found:
                args = metal, self.held[layer], group, d, grid, space
                options.extend((p,) for p in proposals(*args) if p)
                options.extend(carry(*args))
            for points in bridges(center, goal, width):
                line = pya.Path(points, width, width // 2, width // 2)
                a = line.bbox()
                line = line.moved(-((a.left + grid // 2) % grid - grid // 2), -((a.bottom + grid // 2) % grid - grid // 2))
                options.append((_Leg((metal + R(line.polygon())).merged(), None, None, None, None, 0, (), (), (line,)),))
            best = None
            for option in options:
                clash = self._clash(option[0].metal, metal, blocked, pads, own, space, least)
                if clash is None:
                    fresh = option
                    break
                if best is None:
                    best = option, clash
            if fresh is None:
                fresh, clash = best
                failed.append(contact)
                faults.append(self._fault(layer, net, clash))
            entry[0] = fresh[0].metal
            entry[2].extend(fresh)
            entry[4:] = [contact]
        if not failed:
            # Two wires can still meet where one passed before the other left.
            for layer, entries in current.items():
                space = base.rules[layer].space
                for i, entry in enumerate(entries):
                    if not entry[2]:
                        continue
                    halo = entry[0].sized(space - 1)
                    rest = R()
                    for j, other in enumerate(entries):
                        if other[1] != entry[1] and not (other[2] and j < i):
                            rest += other[0]
                    near = halo & rest
                    if not near.is_empty():
                        failed.append(entry[4])
                        faults.append(self._fault(layer, entry[1], near.bbox()))
        edits = []
        for k in self.routing:
            edit, drawn = self._write(k, current[k])
            if edit:
                edits.append(edit)
                lines.extend(drawn)
        for k, region in moves:
            dropped, added = [], []
            for value, prop, net in self.shapes[k]:
                if region.interacting(R(_polygon(value))).is_empty():
                    continue
                dropped.append((_polygon(value), prop))
                new = value.transformed(trans.s_trans()) if isinstance(value, B) else value.transformed(trans)
                added.append((new, prop, net))
            edits.append(Edit(k, tuple(dropped), tuple(added)))
            if k in self.routing:
                lines.append((k, self._net(k, next(region.each())), region.transformed(trans)))
        return Plan(tuple(edits), tuple(lines), tuple(faults)), failed

    @staticmethod
    def _fault(layer, net, box):
        return Violation("KEEP", pick(
            f"{net or layer} の {layer} 配線が通れません", f"The {layer} wire of {net or layer} cannot follow"),
            layer, box, (net,) if net else ())

    def kept(self, plan):
        """Drawn metal that this plan leaves alone, by layer."""
        gone = {(e.layer, polygon, prop) for e in plan.edits for polygon, prop in e.dropped}
        return {k: (self.pads[k] + R([_polygon(v) for v, prop, _ in self.shapes[k]
                                      if (k, _polygon(v), prop) not in gone])).merged()
                for k in self.indices}

    @staticmethod
    def _clash(new, old, blocked, pads, own, space, least):
        """A quick look at spacing and width, only to choose between proposals."""
        for near in ((new - old).sized(space - 1) & blocked, new.sized(space - 1) & pads):
            if not near.is_empty():
                return near.bbox()
        whole = (new + own).merged()
        for name, limit in (("notch_check", space), ("width_check", least)):
            bad = getattr(whole, name)(limit)
            if not bad.is_empty() and getattr(old, name)(limit).count() < bad.count():
                return bad.polygons().bbox()
        return None

    def _tag(self, layer, net, point):
        """The net to store on a new piece of wire. From a MOS it would decide source and drain for good."""
        return net if self.base.claims(layer, point) <= {net} else ""

    def _write(self, layer, entries, tidy=False):
        """Return the changed shapes. A box stays a box and a path a path where possible.

        Tidy leaves no shape below the minimum width, and none that others cover.
        """
        dropped, added, drawn = [], [], []
        for metal, net, changes, origin, *contact in entries:
            if not changes:
                continue
            tag = self._tag(layer, net, origin.point_hull(0) if origin else contact[0].box.center())
            kept, lines, origin, parts = R(), R(), R() if origin is None else R(origin), []
            for value, prop, own in self.shapes[layer]:
                if (R(_polygon(value)) & origin).is_empty():
                    continue
                new = value
                for change in changes:
                    if change.swap is not None:
                        new = _reshape(new, change) if isinstance(new, (B, pya.Path)) else new
                shape = _polygon(new)
                if (R(shape) - metal).is_empty():
                    kept.insert(shape)
                    if new != value:
                        dropped.append((_polygon(value), prop))
                        added.append((new, prop, own))
                        lines.insert(shape)
                    continue
                dropped.append((_polygon(value), prop))
                for part in (R(_polygon(value)) & metal).each_merged():
                    kept.insert(part)
                    added.append((part.bbox() if part.is_box() else part, prop, own))
                    parts.append(added[-1])
            missing = metal - kept
            for change in changes:
                for piece in change.boxes:
                    if missing.is_empty():
                        break
                    if change.swap is not None:
                        piece = change.swap.inverted() * piece
                    region = R(_polygon(piece))
                    if (region - metal).is_empty() and not (region & missing).is_empty():
                        added.append((piece, None, tag))
                        lines += region
                        missing -= region
            for part in missing.each_merged():
                added.append((part.bbox() if part.is_box() else part, None, tag))
                lines.insert(part)
            if tidy:
                self._tidy(layer, origin, dropped, added, parts)
            drawn.append((layer, net, lines.merged()))
        return (Edit(layer, tuple(dropped), tuple(added)), drawn) if dropped or added else (None, None)

    def _tidy(self, layer, origin, dropped, added, parts):
        """Draw the parts of a cut shape as one again, and join narrow pieces to the shape beside them.

        Pieces that other shapes cover go away.
        """
        least = self.base.rules[layer].width
        gone = {(polygon, prop) for polygon, prop in dropped}
        # A shape that was narrow before stays as it was drawn.
        narrow = {prop for polygon, prop in dropped if _thin(polygon, least)}
        still = [s for s in self.shapes[layer] if (_polygon(s[0]), s[1]) not in gone
                 and not (R(_polygon(s[0])) & origin).is_empty()]

        def take(items, item):  # Values of different types do not compare.
            del items[next(i for i, other in enumerate(items) if other is item)]

        if parts:
            pieces = parts + [i for i in added if i[1] is None]
            for item in pieces:
                take(added, item)
            parts = []
            for prop in dict.fromkeys(i[1] for i in pieces if i[1] is not None):
                own = next(i[2] for i in pieces if i[1] == prop)
                mine = R([_polygon(i[0]) for i in pieces if i[1] == prop or i[1] is None and not parts])
                parts += [(p.bbox() if p.is_box() else p, prop, own) for p in mine.merged().each()]
            added += parts
        for item in [i for i in added if _thin(i[0], least) and (i[1] is None or i[1] not in narrow)]:
            piece = R(_polygon(item[0]))
            for other in sorted((s for s in added + still if s is not item), key=lambda s: s[1] is None):
                union = (piece + R(_polygon(other[0]))).merged()
                if union.count() != 1 or not union.width_check(least).is_empty():
                    continue
                polygon, = union.each()
                if any(other is s for s in still):
                    take(still, other)
                    dropped.append((_polygon(other[0]), other[1]))
                else:
                    take(added, other)
                take(added, item)
                added.append((polygon.bbox() if polygon.is_box() else polygon, *other[1:]))
                break
        for item in [i for i in added if i[1] is None or any(i is p for p in parts)]:
            rest = self.fixed[layer] + R([_polygon(s[0]) for s in added + still if s is not item])
            if (R(_polygon(item[0])) - rest).is_empty():
                take(added, item)


def _thin(value, least):
    return not R(_polygon(value)).width_check(least).is_empty()


def redrawn(shapes, plan):
    """The attached shapes as this plan leaves them."""
    result = {k: list(items) for k, items in shapes.items()}
    for layer, dropped, added in plan.edits:
        items = result.setdefault(layer, [])
        for polygon, prop in dropped:
            items.remove(next(s for s in items if s[1] == prop and _polygon(s[0]) == polygon))
        items.extend(added)
    return result


def install(top, plan):
    """Redraw the wires in a detached trial or in the open transaction."""
    layout, tech = top.layout(), editor.current(top)
    for layer, dropped, added in plan.edits:
        shapes = top.shapes(layout.layer(*tech.layers[layer]))
        for polygon, prop in dropped:
            source = next((s for s in shapes.each_touching(polygon.bbox())
                           if s.prop_id == prop and _geometry(s) and s.polygon == polygon), None)
            if source is None:
                raise ValueError(pick("配線が変わりました。Move をやり直してください", "A wire changed. Restart Move"))
            source.delete()
        for value, prop, net in added:
            shape = shapes.insert(value)
            if prop is not None:
                shape.prop_id = prop
            elif net:
                shape.set_property(editor.NET, editor.PREFIX + net)
