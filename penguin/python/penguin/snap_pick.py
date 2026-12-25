# SPDX-License-Identifier: GPL-3.0-or-later
"""Which place a snap takes. The same for every tool, see penguin/docs/spec.md.

A tool collects its Places for each axis, from everything within SEARCH pixels, and asks once per motion:

    px = snap_pick.pixel(ed)
    xs = [Place(border, RULE, room=spacing), Place(center, POINTED, what), Place(edge, BESIDE, what, near=gap)]
    x, y = choose((xs, ys), (p.x, p.y), px, held, free)

``at`` of a Place is where the pointer would be on this axis, or for a Move its whole displacement. ``held`` is
``{axis: at}`` of the last answer, see ``sites``. ``free(x, y)`` tells whether the shape may be at these two places,
each of them None where the pointer or the grid decides. Both answers are None if nothing pulls.

What pulls has to be drawn. Never pass a place for something that is only expected, e.g. a well.
In the gray area the wall decides, not this: the tool goes to the closest border first and leaves
only the other axis to this choice.
"""
from typing import NamedTuple

# In logical pixels. The owner decides them by hand, so they are nowhere else.
ENTER = 8  # A place pulls from here,
LEAVE = 12  # and holds up to here.
SWITCH = 4  # Another place takes over when it is this much closer.
APART = 6  # Closer together, only the more important one counts.
REACH = 400  # How far away something to line up with can be.
SEARCH = LEAVE + APART  # Whatever is further away changes nothing.

RULE, POINTED, OWN, BESIDE = 1, 2, 3, 4  # The more important first. What is left is the grid.


class Place(NamedTuple):
    at: int
    level: int
    what: object = None  # For the marks.
    room: int = 0  # The value of the rule. A border pulls from at most half of it.
    near: int = 0  # The way to the partner. It decides between partners at the same place.
    wide: int = 0  # Pulls from here at least, e.g. anywhere inside of a narrow wire.


def pixel(ed):
    """Database units per logical pixel."""
    from . import landmarks
    return landmarks.pixel_size(ed) / ed.dbu


def reach(place, px, held=False):
    """From how far away it pulls."""
    limit = max(ENTER * px, place.wide)
    if place.room:
        limit = min(limit, place.room / 2)
    return limit * LEAVE / ENTER if held else limit


def ranked(places, here, px, held=None, slack=0):
    """The places of one axis that pull, the best first. ``slack`` is what rounding has taken from ``here``."""
    unique = {}
    for place in places:
        old = unique.get(place.at)
        if old is None or (place.level, place.near) < (old.level, old.near):
            unique[place.at] = place
    kept, above = [], []
    for level in (RULE, POINTED, OWN, BESIDE):
        found = [p for p in unique.values() if p.level == level and not any(abs(p.at - at) < APART * px for at in above)]
        above += [p.at for p in found]
        kept += found

    def far(place):
        return abs(place.at - here) - (SWITCH * px if place.at == held else 0)

    return sorted((p for p in kept if abs(p.at - here) <= reach(p, px, p.at == held) + slack),
                  key=lambda p: (far(p), p.at == held, p.level, p.near, p.at))


def choose(places, here, px, held=None, free=None, slack=0, trials=12):
    """The best place for both axes, as [x, y]. Where the shape may not be, the place further from ``here`` goes."""
    held, left = held or {}, [list(found) for found in places]
    ranks = [ranked(left[axis], here[axis], px, held.get(axis), slack) for axis in (0, 1)]
    for _ in range(trials):
        answer = [found[0] if found else None for found in ranks]
        if answer == [None, None] or free is None or free(*answer):
            return answer
        axis = max((a for a in (0, 1) if answer[a]), key=lambda a: (abs(answer[a].at - here[a]), answer[a].level))
        left[axis] = [p for p in left[axis] if p.at != answer[axis].at]
        ranks[axis] = ranked(left[axis], here[axis], px, held.get(axis), slack)
    return [None, None]


def sites(answer):
    """What to pass as ``held`` next time."""
    return {axis: place.at for axis, place in enumerate(answer) if place}
