# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw, wait for the recovery copy, draw once more, then die without closing.

With RECOVERY_CLOSE the program ends normally instead.
"""
import json
import os
from pathlib import Path
import signal
import sys
import time

import pya
from penguin import ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

root = Path(os.environ["RECOVERY_ROOT"])
dock = ui.panel
dock.timer.stop()
dock.generate(examples.make(root / f"circuit-{os.getpid()}")["inv"])
channels.place_and_route(dock)
ed = dock.require()
if (path := root / "saved.gds") and not path.exists():
    dock.save(path)
    dock.window.load_layout(str(path), 1)
    dock.attach()
    ed = dock.require()


def draw(x):
    protect, ed.protect = ed.protect, False
    ed.view.transaction("edit")
    ed.top.shapes(ed.top.layout().layer(13, 0)).insert(pya.Box(x, -90000, x + 5000, -80000))
    ed.view.commit()
    ed.protect = protect
    dock.call(dock.tick)


draw(-90000)
doc = next(d for d in dock.recovery.docs if d.layout == ed.top.layout())
doc.due = 0
end = time.monotonic() + 30
while not doc.copy:
    assert time.monotonic() < end, dock.recovery.note.text
    dock.call(dock.tick)
    time.sleep(.05)
(root / "expected.json").write_text(json.dumps(dict(
    revision=verify.revision(ed.top), project=ed.project, saved=verify.digest(root / "saved.gds"))))
draw(-70000)  # Lost: later than the copy.
if "RECOVERY_CLOSE" not in os.environ:
    os.kill(os.getpid(), signal.SIGKILL)
