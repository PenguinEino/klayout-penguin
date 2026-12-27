# SPDX-License-Identifier: GPL-3.0-or-later
"""Check and place the via with which the stock Path changes the layer.

The check covers the wire up to the via, the cut and both landings. A click
that fails leaves everything as it was and names the nearest legal place.
"""
from . import (budget, feedback, native_snap, native_via, occurrences, path_walk, snap_contacts, snap_pick, stock_delete,
               ui, unconnected, wording)
from .tech import Violation, pya

TOOL = "path-via:"  # Followed by the name of the via type.
SEARCH_UM = 10
SEARCH_LIMIT = 0.1  # seconds of CPU time


def _bare(path):
    points = list(path.each_point())
    return all(p == points[0] for p in points)


def _outline(hooks, path):
    if hooks.ed.snaps and hooks.panel.snap.checked:
        try:
            corrected = hooks._path_outline(path)
        except ValueError:  # For instance a segment too short for its bend. It is checked as it is.
            corrected = None
        if corrected:
            return corrected[0]
    return path.polygon()


def _moved(path, q):
    """End the wire at ``q``, or None when that would turn its last segment."""
    points = list(path.each_point())
    result = path.dup()
    if _bare(path):
        result.points = [q for _ in points]
        return result
    a, b = points[-2:]
    old, new = b - a, q - a
    if q != b and (old.x * new.y != old.y * new.x or old.sprod(new) <= 0):
        return None
    result.points = points[:-1] + [q]
    return result


def _landing(work, kind, at):
    name, side = native_via.split(work.tech, kind)
    single = work.landing(name, at)
    return single if side == 1 else native_via.array(work.process, name, side).geometry(single)


def halves(work, kind):
    """Half the size of the via on each layer, in DBU."""
    if not _known(work, kind):
        return []
    origin = pya.Point()
    return [(k, region.bbox().right) for k, region in _landing(work, kind, origin).items()]


def landing(work, kind, at):
    """{layer: region} of a via at this place. Empty if the PDK does not know it."""
    return _landing(work, kind, at) if _known(work, kind) else {}


def _known(work, kind):
    found = native_via.split(work.tech, kind)
    return found is not None and (found[1] == 1 or native_via.array(work.process, *found) is not None)


def metal(hooks, kind, path):
    """The wire up to a via together with the via, as {layer: region}."""
    return _additions(hooks, kind, path) if _known(hooks.work, kind) else {}


def _additions(hooks, kind, path):
    *_, at = path.each_point()
    adds = dict(_landing(hooks.work, kind, at))
    if not _bare(path):
        adds[hooks.layer] = (adds[hooks.layer] + pya.Region(_outline(hooks, path))).merged()
    return adds


def _owners(work, layer, region):
    return {net for _, _, owners in work._touches(layer, region) for net in owners}


def _tie(hooks, path):
    """The via belongs to the wire that it ends."""
    points = list(path.each_point())
    hooks.tie([*points, points[-1]], None if _bare(path) else path.polygon())


def _net(hooks, path):
    """The net of the wire so far, or of the metal under a first via. path_walk.LOOSE for a wire on no metal yet."""
    work, layer = hooks.work, hooks.layer
    if _bare(path):
        nets = work.probe(layer, next(path.each_point()))
    else:
        wire = pya.Region(_outline(hooks, path))
        nets = _owners(work, layer, wire)
        if not nets and unconnected.candidate(work, layer, wire):
            return path_walk.LOOSE
    return next(iter(nets)) if len(nets) == 1 else None


def _stopping(hooks, faults):
    """The faults that keep a via away. A later segment can still complete a gate or an open end."""
    pending = hooks.work.process.completion_rules
    return (f for f in faults if f.rule not in pending and (f.blocking or hooks.ed.stops_drawing))


def _joined(work, net, adds):
    """The via can be the first contact of a loose wire with a net. Returns what it sees there, and the net or None."""
    if net != path_walk.LOOSE:
        return work, net
    metal = {k: region for k, region in adds.items() if k in work.tech.routing}
    work = work.whole.joined_by(metal)
    return work, min((n for k, region in metal.items() for n in _owners(work, k, region)), default=None)


def _loose_faults(hooks, k, region):
    """What keeps the metal on one layer from staying without a net."""
    if unconnected.candidate(hooks.work, k, region):
        return []
    return [Violation("UNKNOWN", f"No net on this {k} landing", k, region.bbox())]


def _faults(hooks, net, adds):
    ed, work = hooks.ed, hooks.work
    drc = ed.mode != "Post Edit"
    work, net = _joined(work, net, adds)
    if net is None:
        faults = [f for k, region in adds.items() if k in work.tech.routing
                  for f in unconnected.check(ed, work, k, region, True)[0] or _loose_faults(hooks, k, region)]
        faults += work.local_drc(adds) if drc else []
        return list(_stopping(hooks, faults))
    faults = work.check(net, adds, drc, provisional=True)
    if not any(f.blocking for f in faults):
        faults += occurrences.check(ed, adds, drc, net=net, native=True)
    return list(_stopping(hooks, faults))


def _fits(hooks, net, adds, unions=None):
    """Without any of _faults(). Most places of a search have one, so the cheap and likely reasons come first."""
    ed, work = hooks.ed, hooks.work
    drc = ed.mode != "Post Edit"

    def stopped(faults):
        return next(_stopping(hooks, faults), None) is not None

    work, net = _joined(work, net, adds)
    if net is None:
        routing = [(k, region) for k, region in adds.items() if k in work.tech.routing]
        return not (any(stopped(_loose_faults(hooks, *item)) for item in routing)
                    or drc and stopped(work.new_faults(adds))
                    or any(stopped(unconnected.check(ed, work, *item, True)[0]) for item in routing))
    faults, invalid = work.contact_faults(net, adds)
    if stopped(faults):
        return False
    if drc and not invalid:
        for fault in work.new_faults(adds, unions):
            if stopped([fault]):
                return False
            faults.append(fault)
    return any(f.blocking for f in faults) or not stopped(occurrences.check(ed, adds, drc, net=net, native=True))


def _apart(hooks, k, polygon, wire):
    """Does this metal keep its spacing now, and does the wire not touch it?

    Then any landing beside it, without joining it, is a new violation, whatever its net is.
    """
    work = hooks.work
    near = pya.Region(polygon).sized(work.rules[k].space - 1)
    return (k != hooks.layer or wire.interacting(pya.Region(polygon)).is_empty()) and all(
        s.polygon == polygon for s in work._index[k].each_touching(near.bbox())
        if s.polygon == polygon or not near.interacting(pya.Region(s.polygon)).is_empty())


def _reaching(path, reach):
    """All that a wire can cover whose end moves along its last segment, up to this far beyond its end."""
    if _bare(path):
        return pya.Region()
    longest = path.dup()
    points = list(path.each_point())
    a, b = points[-2:]
    longest.points = [*points[:-1], b + pya.Vector(*(round(v * reach / a.distance(b)) for v in (b.x - a.x, b.y - a.y)))]
    return pya.Region(longest.polygon()).sized(2)  # Also what the grid makes of a slanted outline.


def _blocked(hooks, kind, net, places, wire):
    """Places that surely fail against metal of another net, or beside any metal that ``wire`` cannot join.

    Only parallel edges count for the clearance. Corners and everything else
    are left to the full check, which costs about 2 ms for each place.
    """
    work, result = hooks.work, pya.Region()
    for k, half in halves(work, kind):
        if k not in work.tech.routing:
            continue
        space = work.rules[k].space if hooks.ed.stops_drawing else 0
        window = places.enlarged(half + space)
        foreign, others = pya.Region(), pya.Region()
        for s in work._index[k].each_touching(window):
            if work.probe(k, s.polygon.point_hull(0)) - {net}:
                foreign.insert(s.polygon)
            elif space and _apart(hooks, k, s.polygon, wire):
                others.insert(s.polygon)
        for metal in (foreign, others) if net == path_walk.LOOSE else (others,):
            # It may join one of them, but not stay too close.
            on = metal.minkowski_sum(pya.Box(-half, -half, half, half))
            for dx, dy in ((half + space - 1, half - 1), (half - 1, half + space - 1)) if space else ():
                result += metal.minkowski_sum(pya.Box(-dx, -dy, dx, dy)) - on
        if net == path_walk.LOOSE:
            continue
        long = half + max(space, 1) - 1
        for dx, dy in ((long, half - 1), (half - 1, long)):
            result += foreign.minkowski_sum(pya.Box(-dx, -dy, dx, dy))
    return result.merged()


def _candidates(hooks, kind, path, adds, steps, reach):
    """Places next to every nearby clearance, nearest first."""
    work = hooks.work
    *_, p = path.each_point()
    window = pya.Box(p, p).enlarged(reach)
    xs, ys = {p.x}, {p.y}
    for k, half in halves(work, kind):
        gaps = {half + work.rules[k].space, half, -half}
        if k in work.tech.wide:
            gaps.add(half + work.clearance(k, True))
        for shape in work._index[k].each_touching(window.enlarged(max(gaps))):
            if k in work.tech.routing and k != hooks.layer and shape.polygon.is_box():
                xs.add(shape.bbox().center().x)
                ys.add(shape.bbox().center().y)
            for edge in shape.polygon.each_edge():
                for v in (edge.p1, edge.p2):
                    for gap in gaps:
                        xs.update((v.x - gap, v.x + gap))
                        ys.update((v.y - gap, v.y + gap))
    # Other rules, e.g. next to a pad opening, have no edge on these layers.
    for um in (0.5, 1, 2, 3, 4, 6, 8):
        d = work._u(um)
        xs.update((p.x - d, p.x + d))
        ys.update((p.y - d, p.y + d))

    def near(values, at, step):
        # Round to both sides. One of them keeps the clearance.
        grid = {n // step * step + extra for n in values for extra in (0, step)} | {at}
        return sorted((v for v in grid if abs(v - at) <= reach), key=lambda v: abs(v - at))

    xs, ys = near(xs, p.x, steps[0]), near(ys, p.y, steps[1])
    points = {pya.Point(x, p.y) for x in xs} | {pya.Point(p.x, y) for y in ys}
    points |= {pya.Point(x, y) for x in xs[:16] for y in ys[:16]}
    points.discard(p)
    return sorted((q for q in points if q.distance(p) <= reach), key=lambda q: (q.sq_distance(p), q.x, q.y))


def _search(hooks, kind, path, steps, reach, left, *, same_islands):
    """The nearest legal place that keeps the net, or None. ``left`` is the time for it."""
    net = _net(hooks, path)
    if net is None:
        return None
    work, layer = hooks.work, hooks.layer
    adds = _additions(hooks, kind, path)
    before = {k: snap_contacts.contacts(work, k, region) for k, region in adds.items()}
    *_, p = path.each_point()
    places = pya.Box(p, p).enlarged(reach)
    blocked = [poly for poly in _blocked(hooks, kind, net, places, _reaching(path, reach)).each()]
    for q in _candidates(hooks, kind, path, adds, steps, reach):
        if any(poly.inside(q) for poly in blocked):
            continue
        if left.spent():
            return None
        moved = _moved(path, q)
        if moved is None:
            continue
        trial = _additions(hooks, kind, moved)
        after = {k: snap_contacts.contacts(work, k, region) for k, region in trial.items()}
        # Never take the via off its own metal. Automatic motion must not
        # reach another island either, not even one of the same net.
        if after[layer] != before[layer] or same_islands and after != before:
            continue
        if _fits(hooks, net, trial):
            return q
    return None


def _notches(hooks, kind, net, a, b, pitch):
    """Distances from ``b`` towards ``a`` where the via is just flush with, or just far enough from, its own metal.

    A legal place between two notches can be a single grid step wide.
    """
    work, result = hooks.work, set()
    d = a - b
    for k, half in halves(work, kind):
        if k not in work.tech.routing:
            continue
        space = work.rules[k].space
        for shape in work._index[k].each_touching(pya.Box(a, b).enlarged(half + space)):
            if net not in work.probe(k, shape.polygon.point_hull(0)):
                continue
            for v in shape.polygon.each_point_hull():
                for at, start, way in ((v.x, b.x, d.x), (v.y, b.y, d.y)):
                    for gap in (half, -half, half + space, -half - space) if way else ():
                        n = (at + gap - start) * (1 if way > 0 else -1)
                        result |= {n // pitch * pitch, -(-n // pitch) * pitch}
    return result


def _back(hooks, kind, path, steps):
    """The last legal place on the way from the previous point to the pointer, or None."""
    if _bare(path):
        return None
    points = list(path.each_point())
    a, b = points[-2:]
    d = a - b
    if d.x and d.y and abs(d.x) != abs(d.y) or a == b:
        return None
    start = path.dup()
    start.points = points[:-1] + [a]
    net = _net(hooks, start)
    if net is None and not hooks.work.has_conductor(hooks.layer, a):
        net = path_walk.LOOSE  # It starts on no metal.
    if net is None:
        return None
    ux, uy = (d.x > 0) - (d.x < 0), (d.y > 0) - (d.y < 0)
    pitch, length = max(steps), max(abs(d.x), abs(d.y))
    # A loose wire can acquire a different owner at each landing.
    unions = {} if net != path_walk.LOOSE else None

    def legal(n):
        moved = _moved(path, pya.Point(b.x + n * ux, b.y + n * uy))
        return moved is not None and _fits(hooks, net, _additions(hooks, kind, moved), unions)

    # The hand goes on along the same line. Only the part of it that is new has to be tried.
    key = [kind, hooks.layer, net, path.width, [(p.x, p.y) for p in points[:-1]], ux, uy, pitch]
    known, end = hooks.via_back or (None, 0), length - 1
    if known[0] == key and known[1] is hooks.work and (known[2] is None or known[2] <= length):
        if length <= known[3]:
            return known[2] and pya.Point(a.x - known[2] * ux, a.y - known[2] * uy)
        end = length - known[3]
    else:
        known = None

    def keep(away):
        """``away`` is the distance from the previous point."""
        hooks.via_back = key, hooks.work, away, length
        return away and pya.Point(a.x - away * ux, a.y - away * uy)

    # Only a landing on this segment can be tried. _blocked expands
    # its box by the landing half-width and spacing on each layer.
    blocked = _blocked(hooks, kind, net, pya.Box(a, b), _reaching(path, 0))
    free = pya.Edges([pya.Edge(b, a)]) - blocked
    notches = _notches(hooks, kind, net, a, b, pitch)
    left = budget.Budget(SEARCH_LIMIT)
    for near, far in sorted(sorted(max(abs(p.x - b.x), abs(p.y - b.y)) for p in (e.p1, e.p2)) for e in free.each()):
        n, gap, last = -(-near // pitch) * pitch, pitch, None
        stops = sorted((m for m in notches if n < m <= min(far, end)), reverse=True)
        while n <= min(far, end):
            if left.spent():
                return None
            if legal(n):
                # The steps grow. The closest legal place can be one or more of them back.
                while last is not None and n - pitch > last and not left.spent() and legal(n - pitch):
                    n -= pitch
                return keep(length - n)
            last, step = n, n + gap
            while stops and stops[-1] <= n:
                stops.pop()
            if stops and stops[-1] < step:
                n = stops.pop()
            else:
                n, gap = step, min(gap * 2, 10 * hooks.ed.base.grid)
    return keep(known and known[2])


def _warn(hooks, kind, at, faults):
    """Tell before the click that the via has no place here: its landing in red dashes, and one distance."""
    ed = hooks.ed
    first = min(faults, key=lambda f: (f.rule != "SHORT", not f.blocking, f.later, f.rule == ed.base.process.grid_rule))
    pads = _landing(hooks.work, kind, at)
    pad = pads.get(first.layer) if first.layer in hooks.work.tech.routing else None
    box = pad.bbox() if pad is not None else max((r.bbox() for r in pads.values()), key=lambda b: b.area())
    hooks.panel.mark(hooks.guides, box, ui.RED).line_style = 2
    feedback.fault(ed, hooks.guides, first, ui.RED)
    hooks.guide_mode = ed.view.mode_name()


def _narrow_start(path, faults):
    """Is the wire too narrow where its last segment begins? That stays, wherever on the segment the via goes."""
    if _bare(path):
        return False
    *_, a, b = path.each_point()
    beside = pya.Box(a, a).enlarged(path.width)
    return a.distance(b) > 2 * path.width and any(f.kind == "width" and f.box.touches(beside) for f in faults)


def constrain(hooks, kind, path, grid):
    """Shift of the via to the nearest legal place within the snap radius.

    Over other metal it stays behind on the wire, at the last place that is legal.
    Without such a place it stays at the pointer, in red.
    """
    if not _known(hooks.work, kind):
        return pya.Vector()
    _tie(hooks, path)
    ed, steps = hooks.ed, native_snap.pitches(hooks.ed, grid)
    *_, p = path.each_point()
    net, q, faults = _net(hooks, path), None, []
    if net is not None:
        faults = _faults(hooks, net, _additions(hooks, kind, path))
        if not faults:
            return pya.Vector()
        if not any(f.blocking for f in faults):
            reach = round(snap_pick.ENTER * snap_pick.pixel(ed))
            q = _search(hooks, kind, path, steps, reach, budget.Budget(SEARCH_LIMIT), same_islands=True)
    if q is None and not _narrow_start(path, faults):
        q = _back(hooks, kind, path, steps)
    if q is None and faults:
        _warn(hooks, kind, p, faults)
    return pya.Vector() if q is None else q - p


def assess(hooks, kind, path):
    """Return ``(fault or None, parent veto, nearest legal place or None)``."""
    hooks._prepare()
    ed = hooks.ed
    if not _known(hooks.work, kind):
        return None, False, None
    _tie(hooks, path)
    adds = _additions(hooks, kind, path)
    net = _net(hooks, path)
    if net not in (None, path_walk.LOOSE) and _fits(hooks, net, adds):
        return None, False, None

    # The quick check can lack context. Replay the same metal completely.
    def edit(top):
        for k, region in adds.items():
            top.shapes(top.layout().layer(*ed.base.tech.layers[k])).insert(region)
        return adds

    fault, parent = stock_delete.assess_shapes(ed, edit)
    if fault is None:
        return None, False, None
    left = budget.Budget(SEARCH_LIMIT)
    place = _search(hooks, kind, path, native_snap.pitches(ed), hooks.work._u(SEARCH_UM), left, same_islands=False)
    if place is None and left.out:
        hint = wording.pick("近くに置ける位置を探しきれませんでした", "Not all places nearby could be checked")
    elif place is None:
        hint = wording.pick("近くに置ける位置は見つかりません", "No legal via place found nearby")
    else:
        x, y = place.x * ed.dbu, place.y * ed.dbu
        hint = wording.pick(f"近くで置ける位置 ({x:g}, {y:g}) µm", f"Nearest legal via ({x:g}, {y:g}) µm")
    message = fault.message if fault.rule in fault.message or fault.blocking else f"{fault.rule} · {fault.message}"
    return Violation(*fault)._replace(message=f"{message} · {hint}"), parent, place
