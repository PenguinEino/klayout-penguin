# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep the free corner of the stock Box where the whole box is legal.

The area is the one of the stock Path without a wire width: every conductor of
another net, grown by the minimum spacing. A box that grows from its fixed
corner hides everything behind an obstacle as well. So the free corner can be
in a shape like a staircase. Its closest place there is proposed. The preview,
the click and the commit check it on their own.
"""
import pya

from . import gap_snap, landmarks, path_walk, snap_pick


def corners(zone, fixed, point, steps):
    """The best places of the free corner, first the closest. Empty if the box is clear.

    Right at a border the box can only grow along it. Then the place is that of a flat box.
    """
    box = pya.Box(fixed, point)
    near = pya.Region([s.polygon for s in zone.pieces.each_touching(box)]) & pya.Region(box)
    if near.is_empty():
        return []
    sx, sy = (1 if point.x > fixed.x else -1), (1 if point.y > fixed.y else -1)
    # Distances from the fixed corner. The interior of the area begins one unit behind its border.
    hidden = sorted((sy * (q.y - fixed.y) - 1, sx * (q.x - fixed.x) - 1)
                    for poly in near.merged().each() for q in poly.each_point_hull())

    def place(x, y):
        """On the grid, towards the fixed corner. A box that is flat but for the hand keeps one step."""
        if abs(point.x - fixed.x) < steps[0]:
            x = max(x, steps[0])
        if abs(point.y - fixed.y) < steps[1]:
            y = max(y, steps[1])
        x, y = fixed.x + sx * x, fixed.y + sy * y
        return pya.Point(sx * (sx * x // steps[0]) * steps[0], sy * (sy * y // steps[1]) * steps[1])

    width, found = abs(point.x - fixed.x), {}
    for i, (high, _) in enumerate(hidden):
        # As high as this corner of an obstacle, and as wide as everything below it allows.
        if i == 0 or high > hidden[i - 1][0]:
            q = place(width, high)
            found[q.x, q.y] = q
        width = min(width, hidden[i][1])
    q = place(width, abs(point.y - fixed.y))
    found[q.x, q.y] = q
    legal = [q for q in found.values() if (q.x - fixed.x) * sx > 0 and (q.y - fixed.y) * sy > 0
             and not any(s.polygon.touches(pya.Box(fixed, q)) for s in zone.pieces.each_touching(pya.Box(fixed, q)))]
    if not legal:
        x, y = place(abs(point.x - fixed.x), 0).x, place(0, abs(point.y - fixed.y)).y
        for q, step in ((pya.Point(x, fixed.y), steps[0]), (pya.Point(fixed.x, y), steps[1])):
            far = zone.entry(fixed, q)
            if far is not None:
                away = pya.Vector(sx if q.x != fixed.x else 0, sy if q.y != fixed.y else 0)
                q = fixed + away * (int(far + 1) // step * step)
            legal.append(q)
    return sorted(legal, key=lambda q: q.sq_distance(point))


class Corner:
    """Also the source of the display, as the steering of the Path is."""
    mode = "box"

    def __init__(self, hooks):
        self.hooks = hooks
        self.area = None
        self.on = True

    def drawing(self):
        hooks, ed = self.hooks, self.hooks.ed
        return (hooks._active(ed) and hooks.move is None and ed.view.mode_name() == self.mode
                and hooks.steer.covers(ed, hooks.layer))

    def look(self, shape):
        """The area to show, at every motion. The snap alone would often have none, e.g. for a flat box."""
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        owner = self._seen(shape) or (path_walk.LOOSE, frozenset())
        self.area = hooks.steer._place(ed, work, layer, work.rules[layer].width, 0, *owner)

    def _seen(self, shape):
        clicks = self.hooks.area.points
        return self.owner(clicks[0], self.hooks.aim.to_itype(self.hooks.ed.dbu)) if clicks else None

    def lit(self):
        return self.area.window, self.area.lit()

    def owner(self, fixed, point):
        """(net, clusters of plain metal) of the metal under the fixed corner and the pointer. None if it is not clear.

        The net is path_walk.LOOSE where both have none. All other metal is closed to the box. It joins
        only what the pointer is on, not everything that it would cover (docs/spec.md).
        """
        work, layer = self.hooks.work, self.hooks.layer
        nets, places = work.probe(layer, fixed), [p for p in (fixed, point) if work.has_conductor(layer, p)]
        nets = nets or work.probe(layer, point)
        if len(nets) > 1 or not nets and not all(work.loose(layer, p) for p in places):
            return None  # Shorted metal, or a device without a net
        return (next(iter(nets), path_walk.LOOSE),
                frozenset(work._cluster(layer, p) for p in places if work.loose(layer, p)))

    def snap(self, fixed, point, steps, near):
        """(box, corner, choice) at the closest legal place, or None if the pointer may stay.

        ``near`` is the drawing_snap.Near of this motion.
        """
        hooks = self.hooks
        ed, work, layer = hooks.ed, hooks.work, hooks.layer
        self.area = None
        if not self.on or fixed is None or not hooks.steer.covers(ed, layer):
            return None
        owner = self.owner(fixed, point)
        if owner is None:
            return None
        least = work.rules[layer].width
        if fixed.x == point.x or fixed.y == point.y:
            self.area = hooks.steer._place(ed, work, layer, least, 0, *owner)
            return None
        # On the way to a real box the pointer passes thin ones. They must not touch another net either.
        thin = min(abs(point.x - fixed.x), abs(point.y - fixed.y)) < least
        for wide in (False, True):
            size = min(abs(point.x - fixed.x), abs(point.y - fixed.y)) if wide else least
            if wide and not work.is_wide(layer, size):
                break
            size += -size % (2 * work.grid)  # Only a wire of an odd width has its center beside the grid.
            area = hooks.steer._place(ed, work, layer, size, 0, *owner)
            self.area = self.area or area
            found = corners(area, fixed, point, steps)
            flat = found and (found[0].x == fixed.x or found[0].y == fixed.y)
            if wide and (not found or flat):
                area = self.area
                break
            if flat:
                return None, found[0], None
            if not found:
                continue
            clear = self._clear(area, fixed, steps)
            places = [near.beside(q, self._borders(area, fixed, q, near), clear) for q in found[:5]]
            if thin:
                # Almost wide enough: take the minimum width, as in free space.
                wider = [self._widen(fixed, q, steps, least, snap_pick.ENTER * near.px) for q in found[:5]]
                places = [landmarks.Candidate(q, near.wall.name) for q in wider if q and clear(q)] + places
            for choice in places:
                result = self._judge(fixed, choice, steps, thin)
                if result:
                    return result
            # Something else is wrong, e.g. at the fixed corner. That is no reason to enter the area.
            return pya.Polygon(pya.Box(fixed, found[0])), found[0], landmarks.Candidate(found[0], near.wall.name)
        # The same for a clear box with a border some pixels ahead of its free sides.
        borders = self._borders(area, fixed, point, near)
        for choice in near.choices(borders, self._clear(area, fixed, steps))[:5] if any(borders) else ():
            if not choice.kind.startswith(near.wall.name):
                return None
            result = self._judge(fixed, choice, steps, thin)
            if result:
                return result
        return None

    def line(self, box, point, steps):
        """Where a box without a width, between the first click and the pointer, stops in front of the area.

        The hand is right above or beside the click there, often only for a pixel. The boxes on both sides stop as well.
        """
        hooks = self.hooks
        self.area = None
        fixed = pya.Point(box.left + box.right - point.x, box.bottom + box.top - point.y)
        if not self.on or fixed == point or not hooks.steer.covers(hooks.ed, hooks.layer):
            return point
        owner = self.owner(fixed, point)
        if owner is None:
            return point
        self.area = hooks.steer._place(hooks.ed, hooks.work, hooks.layer, hooks.work.rules[hooks.layer].width, 0, *owner)
        far = self.area.entry(fixed, point)
        if far is None:
            return point
        axis = int(fixed.x == point.x)
        way, step = point - fixed, steps[axis]
        length = int(far + 1) // step * step
        return fixed + (pya.Vector(0, length if way.y > 0 else -length) if axis else
                        pya.Vector(length if way.x > 0 else -length, 0))

    @staticmethod
    def _borders(area, fixed, point, near):
        return (near.border(area, pya.Point(point.x, fixed.y), point, 0, (1 if point.x > fixed.x else -1,)),
                near.border(area, pya.Point(fixed.x, point.y), point, 1, (1 if point.y > fixed.y else -1,)))

    @staticmethod
    def _clear(area, fixed, steps):
        return lambda q: q.x != fixed.x and q.y != fixed.y and not corners(area, fixed, q, steps)

    @staticmethod
    def _widen(fixed, q, steps, least, tol):
        """The corner of a box of the minimum width, or None if it is far or the box has it."""
        def side(a, b, step):
            size = abs(b - a)
            full = -(-least // step) * step
            return a + (full if b > a else -full) if least - tol <= size < least else b

        p = pya.Point(side(fixed.x, q.x, steps[0]), side(fixed.y, q.y, steps[1]))
        return p if p != q else None

    def _judge(self, fixed, choice, steps, thin):
        hooks, q = self.hooks, choice.point
        work, layer = hooks.work, hooks.layer
        box = pya.Box(fixed, q)
        if hooks.contradicts(pya.Polygon(box)):
            return None
        faults = [f for f in hooks.judged(pya.Polygon(box))[0]
                  if not f.later and not (thin and f.kind == "width")]
        if not faults:
            return pya.Polygon(box), q, choice
        # Other metal of the net itself can lie right behind. Stop before its gap or join it.
        if any(f.kind not in ("space", "notch") for f in faults):
            return None
        for delta, touched in gap_snap.proposals(work, self.area.owns, layer, gap_snap.corner(fixed, q), steps):
            p = q + delta
            if p.x == fixed.x or p.y == fixed.y or corners(self.area, fixed, p, steps):
                continue
            trial = pya.Polygon(pya.Box(fixed, p))
            if not any(not f.later for f in hooks.judged(trial)[0]):
                # The other axis stays on its line.
                kept = {"guides": tuple(g for g in choice.guides if g.at == (p.x if g.axis == "X" else p.y)),
                        "sites": tuple((axis, at) for axis, at in choice.sites if at == (p.y if axis else p.x))}
                return trial, p, landmarks.Candidate(p, f"{gap_snap.label(touched)} {layer}", **kept)
        return None
