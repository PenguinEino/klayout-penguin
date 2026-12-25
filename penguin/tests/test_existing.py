# SPDX-License-Identifier: GPL-3.0-or-later
"""Start with plain untagged GDS/OASIS and recover a manual net assignment."""
from pathlib import Path
import sys
import tempfile

import pya
from penguin import ui, editor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw


def load(path):
    cv = dock.window.load_layout(str(path), 1)
    dock.buttons["Attach"].click()
    ed = dock.require()
    assert ed.top == cv.cell and not ed.project, dock.status.text
    return ed


dock = ui.panel
P = pya.Point
with tempfile.TemporaryDirectory() as folder:
    for fmt in ("gds", "oas"):
        ly = pya.Layout()
        top = ly.create_cell("MANUAL")
        metal = top.shapes(ly.layer(*editor.LAYERS["M1"]))
        metal.insert(pya.Path([P(0, 0), P(0, 12000)], 2000))
        metal.insert(pya.Box(12000, 0, 15000, 12000))
        path = Path(folder) / ("manual." + fmt)
        ly.write(str(path))
        original = path.read_bytes()
        e = load(path)
        a, b = P(0, 6000), P(13000, 6000)
        assert not e.base.probe("M1", a)
        draw.bind(e, "M1", a, "A")
        assert "UNKNOWN" in {v.rule for v in draw.check(e, "A", {"M1": draw.path([a, b], 1800)})}
        draw.bind(e, "M1", b, "B")
        assert "SHORT" in {v.rule for v in draw.check(e, "A", {"M1": draw.path([a, b], 1800)})}
        draw.wire(e, "A", "M1", [a, P(6000, 6000)], 1800)
        target = path.with_name("recovered." + fmt)
        dock.save(target)
        assert original == path.read_bytes()
        restored = load(target)
        assert not restored.issues
        assert restored.base.probe("M1", P(5500, 6000)) == {"A"}
        assert restored.base.probe("M1", b) == {"B"}
        print(fmt, "native path + box, unknown metal, label, short, legal branch and reattach PASS")
