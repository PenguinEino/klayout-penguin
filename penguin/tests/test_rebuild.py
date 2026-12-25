# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild deleted devices, blocks and ports from the result screen, one undo step each."""
import os
from pathlib import Path
import sys
import tempfile
import time

import pya
from penguin import rebuild, result_marks, schematic, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
sys.path.insert(0, str(Path(__file__).resolve().parent))
import result_rows

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="rebuild-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
paths = examples.make(root)


def start(name):
    dock.generate(paths[name])
    channels.place_and_route(dock)
    dock.on_save.box.checked = False
    dock.call(dock.tick)
    return dock.require()


def verified():
    end = time.monotonic() + 120
    while dock.job:
        assert time.monotonic() < end
        dock.call(dock.tick)
        time.sleep(.03)
    assert dock.report, dock.status.text
    return dock.report


def named(cell, name):
    return [i for i in cell.each_inst() if schematic.instance_name(i) == name]


def port(cell, net, layer):
    return [s for s in cell.shapes(cell.layout().layer(*layer)).each() if schematic.instance_name(s)
            and (s.text_string == net if s.is_text() else s.property(schematic._ID) == uids[net])]


def damage(ed, change):
    """A deletion that the user has insisted on."""
    dock.protected.checked = False
    ed.view.transaction("delete")
    change()
    ed.view.commit()
    dock.protected.checked = True
    dock.call(dock.tick)


def select(words):
    """Choose the problem as a click does."""
    if not dock.findings.dialog.isVisible():
        dock.show_findings()
    found = dock.findings
    rows = [i for i, p in enumerate(found.entries) if p and all(w in p.title for w in words)]
    assert len(rows) == 1, [p.title for p in found.entries if p]
    result_rows.select(found, rows[0])
    dock.call(found.show)
    return found


def repair(words):
    found = select(words)
    assert not found.fix.isHidden(), words
    found.fix.click()


def run(ed):
    dock.run_verify(root / "reports")
    dock.job.present = True
    return verified()


ed = start("inv")
top, layout = ed.top, ed.top.layout()
uids = {p["net"]: schematic._uid(p["name"], "port") for p in ed.project["ports"]}
intact = verify.revision(top)

# A device
place = str(named(top, "M7")[0].cplx_trans)
damage(ed, lambda: named(top, "M7")[0].delete())
broken = verify.revision(top)
assert not run(ed)["lvs_match"]
found = select(["M7", "missing"])
assert "Rebuild in place" in found.about.toPlainText(), found.about.toPlainText()
frame, = (m for m in dock.focus if isinstance(m, result_marks.Empty))  # The empty place is shown.
repair(["M7", "missing"])
assert [str(i.cplx_trans) for i in named(top, "M7")] == [place], dock.status.text
assert verify.revision(top) == intact and ed.protect
report = verified()  # Started by the same click.
assert report["lvs_match"] and report["drc_count"] == 0 and not dock.findings.dialog.isVisible()
win.cm_undo()
assert verify.revision(top) == broken, ed.rejected
dock.call(dock.tick)
win.cm_redo()
assert verify.revision(top) == intact, ed.rejected
dock.call(dock.tick)
print("Device PASS", flush=True)

# A port, or half of it
for layers in ((schematic._PIN,), (schematic._M1,), (schematic._M1, schematic._PIN)):
    damage(ed, lambda: [s.delete() for layer in layers for s in port(top, "Y", layer)])
    assert verify.revision(top) != intact
    assert not run(ed)["lvs_match"]
    repair(["Y"])
    assert verify.revision(top) == intact, dock.status.text
    assert verified()["lvs_match"]
print("Port PASS", flush=True)

# Several at once
damage(ed, lambda: [named(top, n)[0].delete() for n in ("M2", "M7")])
run(ed)
repair(["M2", "missing"])
assert named(top, "M2") and not named(top, "M7"), dock.status.text
assert not verified()["lvs_match"]
repair(["M7", "missing"])
assert verify.revision(top) == intact, dock.status.text
assert verified()["lvs_match"]
print("Several PASS", flush=True)

# Something else is there now
box = named(top, "M7")[0].bbox()
for layer, shape in (("M1", pya.Box(box.left, box.center().y - 900, box.right, box.center().y + 900)),
                     ("AN", pya.Box(box.left, box.bottom, box.right, box.top))):
    def replace():
        named(top, "M7")[0].delete()
        top.shapes(layout.layer(*ui.editor.LAYERS[layer])).insert(shape)
    damage(ed, replace)
    blocked = verify.revision(top)
    run(ed)
    repair(["M7", "missing"])
    assert verify.revision(top) == blocked and not named(top, "M7") and not dock.job and ed.protect
    assert "Move it away first" in dock.status.text, dock.status.text
    dock.protected.checked = False
    win.cm_undo()
    dock.protected.checked = True
    dock.call(dock.tick)
    assert verify.revision(top) == intact
print("Blocked PASS", flush=True)

# The place is only known while it was attached with the device
damage(ed, lambda: named(top, "M7")[0].delete())
run(ed)
ed.places.clear()
before = verify.revision(top)
repair(["M7", "missing"])
assert verify.revision(top) == before and "unknown" in dock.status.text, dock.status.text
dock.protected.checked = False
win.cm_undo()
dock.protected.checked = True
dock.call(dock.tick)
assert verify.revision(top) == intact

# Inside a block that is used twice, and the block itself
ed = start("hierarchy")
top, layout = ed.top, ed.top.layout()
child, intact = layout.cell("INV_X1"), verify.revision(top)
damage(ed, lambda: named(child, "M7")[0].delete())
assert not run(ed)["lvs_match"]
repair(["M7", "missing"])
assert verify.revision(top) == intact, dock.status.text
assert verified()["lvs_match"]
damage(ed, lambda: named(top, "x1")[0].delete())
run(ed)
repair(["x1", "missing"])
assert verify.revision(top) == intact, dock.status.text
assert verified()["lvs_match"]
print("Rebuild PASS", flush=True)
