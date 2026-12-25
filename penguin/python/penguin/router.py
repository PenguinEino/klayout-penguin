# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-layer Manhattan walk-around for the TR-1um editor (integer DBU)."""
from bisect import bisect_left, bisect_right
from heapq import heappop, heappush

from .physical import Physical, pya


def grid_vertex(point, grid):
    """Recover the clicked line from an odd-width center, even below zero."""
    bias = (grid - 1) // 2
    return pya.Point((point.x + bias) // grid * grid, (point.y + bias) // grid * grid)


def centerline(vertices, width, grid):
    """Project immutable click positions to a flush-ended Manhattan path.

    With an odd number of grid steps the normal coordinate needs a half
    step, while the longitudinal coordinate of a flush cap must stay on the
    grid. Bends inherit the normal coordinate of both adjacent legs.
    """
    if len(vertices) < 2 or width % (2 * grid) != grid:
        return vertices
    if grid % 2:
        raise ValueError("This DBU cannot represent a half grid. Use an even number of grid steps")
    result = []
    for i, pt in enumerate(vertices):
        neighbors = vertices[max(0, i - 1):i] + vertices[i + 1:i + 2]
        dx = grid // 2 if any(other.x == pt.x for other in neighbors) else 0
        dy = grid // 2 if any(other.y == pt.y for other in neighbors) else 0
        result.append(pya.Point(pt.x + dx, pt.y + dy))
    return result


def odd_detour(snapshot, net, layer, vertices, end, width, vertical=False):
    """Walk on half-grid axes and return editable grid vertices to the dock."""
    grid = snapshot.grid
    offset = pya.Vector(grid // 2, grid // 2)

    def clicks(leg):
        return vertices + [p - offset for p in leg[1:]]

    def safe(leg):
        wire = pya.Path(centerline(clicks(leg), width, grid), width)
        return not snapshot.check(net, {layer: pya.Region(wire.polygon())}, provisional=True)

    leg = _find(snapshot, net, layer, vertices[-1] + offset, end + offset, width, safe, vertical)
    return clicks(leg) if leg else []


def _blocked(xs, ys, keepout, vertical):
    """Mark grid links crossing a keepout, clipping all scan lines in C++."""
    axis, rows = (ys, xs) if vertical else (xs, ys)
    lines = pya.Edges()
    row_id = {row: i for i, row in enumerate(rows)}
    for row in rows:
        if vertical:
            lines.insert(pya.Edge(row, axis[0], row, axis[-1]))
        else:
            lines.insert(pya.Edge(axis[0], row, axis[-1], row))
    blocked = set()
    for e in lines.inside_part(keepout).each():
        if vertical:
            lo, hi = sorted((e.y1, e.y2))
            j = row_id[e.x1]
        else:
            lo, hi = sorted((e.x1, e.x2))
            j = row_id[e.y1]
        for i in range(bisect_right(axis, lo) - 1, bisect_left(axis, hi)):
            blocked.add((j, i) if vertical else (i, j))
    return blocked


def _neighbors(x, y, xs, ys, blocked):
    for i, j, d in ((x - 1, y, 0), (x + 1, y, 0), (x, y - 1, 1), (x, y + 1, 1)):
        if not (0 <= i < len(xs) and 0 <= j < len(ys)):
            continue
        if (min(x, i), min(y, j)) in blocked[d]:
            continue
        yield i, j, d


def _isolated(target, start, xs, ys, blocked):
    """Prove disconnection only if the small target component runs out.

    Grid links are undirected. Ignoring turn costs cannot remove a path.
    Leave larger components to the original forward search and its limits.
    """
    seen = {target}
    pending = [target]
    while pending:
        x, y = pending.pop()
        for i, j, _ in _neighbors(x, y, xs, ys, blocked):
            if (i, j) == start:
                return False
            if (i, j) not in seen:
                seen.add((i, j))
                if len(seen) > 64:
                    return False
                pending.append((i, j))
    return True


def _walk(start, end, width, grid, keepout):
    """A* on obstacle corners projected to the manufacturing grid.

    The graph grows with the number of distinct obstacle edges, independent
    of the number of DBUs separating the terminals. Keep interactive work
    bounded. Failure to find a path never implies that one cannot exist.
    """
    axes = [{start.x, end.x}, {start.y, end.y}]
    offset = (width // 2) % grid
    for edge in keepout.edges().each():
        for axis, v in zip(axes, (edge.x1, edge.y1)):
            lower = (v - offset) // grid * grid + offset
            axis.update((lower, lower + grid))
    xs, ys = map(sorted, axes)
    if len(xs) * len(ys) > 65536:
        return
    blocked = [_blocked(xs, ys, keepout, vertical) for vertical in (False, True)]
    initial = (xs.index(start.x), ys.index(start.y), None)
    target = (xs.index(end.x), ys.index(end.y))
    if _isolated(target, initial[:2], xs, ys, blocked):
        return
    costs = {initial: 0}
    prev = {initial: None}
    queue = [(0, 0, initial)]
    while queue and len(costs) <= 8192:
        _, cost, state = heappop(queue)
        if costs[state] != cost:
            continue
        x, y, direction = state
        if (x, y) == target:
            # Drop collinear grid nodes so the user can edit real bends only.
            bends = [end]
            while prev[state] is not None:
                before = prev[state]
                if before[2] != state[2]:
                    bends.append(pya.Point(xs[before[0]], ys[before[1]]))
                state = before
            yield bends[::-1]
            continue
        for i, j, d in _neighbors(x, y, xs, ys, blocked):
            link = abs(xs[x] - xs[i]) + abs(ys[y] - ys[j])
            new = cost + link + (width if direction not in (None, d) else 0)
            nxt = (i, j, d)
            if new < costs.get(nxt, float("inf")):
                costs[nxt], prev[nxt] = new, state
                remaining = abs(xs[i] - end.x) + abs(ys[j] - end.y)
                heappush(queue, (new + remaining, new, nxt))


def route(snapshot: Physical, net: str, layer: str, start: pya.Point,
          end: pya.Point, width: int, vertical: bool = False) -> list[pya.Point]:
    """Return a provisional flush-ended pya.Path centerline, or [] on failure.

    No geometry is committed. The caller must recheck at commit, especially
    if the layout or routing width changed since the preview. ``vertical``
    prefers the corner of a clear L above or below the start.
    """
    if (not net or layer not in snapshot.tech.routing or start == end
            or width < snapshot.rules[layer].width or width % snapshot.grid):
        return []
    for pt in (start, end):
        if snapshot.has_conductor(layer, pt) and snapshot.probe(layer, pt) != {net}:
            return []

    def safe(points):
        wire = pya.Region(pya.Path(points, width).polygon())
        return not snapshot.check(net, {layer: wire}, provisional=True)

    return _find(snapshot, net, layer, start, end, width, safe, vertical)


def _find(snapshot, net, layer, start, end, width, safe, vertical=False):
    # Most cursor positions need no search.
    if start.x == end.x or start.y == end.y:
        if safe([start, end]):
            return [start, end]
    else:
        corners = [pya.Point(end.x, start.y), pya.Point(start.x, end.y)]
        for corner in reversed(corners) if vertical else corners:
            if safe([start, corner, end]):
                return [start, corner, end]

    half = width // 2
    span = pya.Box(start, end)
    window = span.enlarged(max(8 * (width + snapshot.rules[layer].space),
                               max(span.width(), span.height()) // 2))
    avoid = snapshot.route_obstacles(net, layer, window, width, walk=True)

    if not avoid.is_empty():
        for points in _walk(start, end, width, snapshot.grid, avoid):
            if safe(points):
                return points

    # Passing close to disconnected metal on our own net may leave a narrow
    # slot. Retry with an exclusion around those islands, except the pads
    # being connected. A same-net overlap itself remains legal.
    islands = pya.Region()
    for shape in snapshot._index[layer].each_touching(window):
        poly = shape.polygon
        if (not poly.inside(start) and not poly.inside(end)
                and snapshot.probe(layer, poly.point_hull(0)) == {net}):
            islands.insert(poly)
    if not islands.is_empty():
        clearance = snapshot.clearance(layer, snapshot.is_wide(layer, width))
        avoid += islands.sized(half + clearance - 1)
        for points in _walk(start, end, width, snapshot.grid, avoid.merged()):
            if safe(points):
                return points
    return []
