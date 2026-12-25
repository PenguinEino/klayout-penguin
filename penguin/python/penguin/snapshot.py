# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic ordering for the actual GDS submitted to both decks."""
from struct import unpack_from


def ordered(stream):
    # KLayout assigns new cell/layer indices on reload. Move only complete
    # structures and ENDEL-terminated elements, including all properties.
    # Preserve library records, structure headers, multiplicity and context.
    offset = 0
    cells = []
    start = element = None
    while offset < len(stream):
        size, kind = unpack_from(">HB", stream, offset)
        end = offset + size
        if size < 4 or end > len(stream):
            raise ValueError("Invalid GDS snapshot record")
        if kind == 5:  # BGNSTR
            if start is not None:
                raise ValueError("Nested GDS structure")
            if not cells:
                prefix = stream[:offset]
            start = offset
            elements = []
            name = None
        elif kind == 6:  # STRNAME
            name = stream[offset+4:end]
            header = stream[start:end]
            element = end
        elif kind == 17:  # ENDEL
            elements.append(stream[element:end])
            element = end
        elif kind == 7:  # ENDSTR
            if element != offset or name is None:
                raise ValueError("Unexpected GDS structure content")
            cells.append((name != b"$$$CONTEXT_INFO$$$", name,
                          header + b"".join(sorted(elements)) + stream[offset:end]))
            start = element = None
            tail = end
        offset = end
    if not cells or start is not None:
        raise ValueError("Incomplete GDS snapshot")
    result = prefix + b"".join(cell for _, _, cell in sorted(cells)) + stream[tail:]
    if len(result) != len(stream):
        raise ValueError("Unsupported GDS snapshot records")
    return result
