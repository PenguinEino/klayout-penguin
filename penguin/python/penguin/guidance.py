# SPDX-License-Identifier: GPL-3.0-or-later
"""The physical islands that a drawing has joined, independently of Qt."""


def reached(state, name, origin, legs=()):
    """Physical islands joined by the drawing so far. It may claim unconnected metal, see Physical.loose."""
    start = state._cluster(*origin)
    joined = {start} if state._owners.get(start) == {name} else set()
    for pieces in legs:
        contacts = set()
        for layer, region in pieces.items():
            for other, poly, owners in state._touches(layer, region):
                # Never fold a conflicted leg into the guides for the
                # earlier valid legs.
                if owners != {name}:
                    if state.loose(other, poly.point_hull(0)):
                        continue
                    return joined
                contacts.add(state._cluster(other, poly.point_hull(0)))
        if state.joined(joined | contacts).shorted:
            return joined  # Both ends of one MOS
        joined.update(contacts)
    return joined
