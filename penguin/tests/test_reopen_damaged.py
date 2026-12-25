# SPDX-License-Identifier: GPL-3.0-or-later
"""Open a layout that was saved with deleted objects, and repair it from the result screen.

Another program, or an earlier version, replaced only the stream, so the sidecar
still describes the intact design. Real files, a new view and the official decks. Offscreen Qt.
"""
from functools import cache
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

import pya
from penguin import saved_results, schematic, streams, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
sys.path.insert(0, str(Path(__file__).resolve().parent))
import result_rows
import shards

wording.language = "en"
dock = ui.panel
dock.timer.stop()
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="reopen-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
paths = examples.make(root)


def named(cell, name):
    return next((i for i in cell.each_inst() if schematic.instance_name(i) == name), None)


@cache
def export(name, suffix):
    """An intact exported design, without any open view."""
    path = root / f"{name}.{suffix}"
    ed = dock.generate(paths[name])
    channels.place_and_route(dock)
    dock.on_save.box.checked = False
    dock.save(str(path))
    assert dock.status.text.startswith("Saved"), dock.status.text
    assert schematic.load(streams.sidecar(path), ed.top) == ed.project
    win.close_current_view()
    dock.call(dock.tick)
    return path


def damaged(path, name, change):
    """The same files after KLayout saved a layout changed without protection."""
    copy = root / f"{path.stem}-{name}{path.suffix}"
    layout = pya.Layout()
    layout.read(str(path))
    cell = json.loads(streams.sidecar(path).read_text())["cell"]
    change(layout.cell(cell))
    layout.write(str(copy))
    shutil.copyfile(streams.sidecar(path), streams.sidecar(copy))
    return copy, cell


def attach(path, cell):
    win.load_layout(str(path), "TR-1um", 1)
    cv = win.current_view().active_cellview()
    cv.cell = cv.layout().cell(cell)
    dock.call(dock.tick)
    before = len(dock.editors)
    dock.call(dock.attach)
    dock.on_save.box.checked = False
    return dock.require() if len(dock.editors) > before else None


def close():
    win.close_current_view()
    dock.call(dock.tick)


def verified():
    end = time.monotonic() + 120
    while dock.job:
        assert time.monotonic() < end
        dock.call(dock.tick)
        time.sleep(.03)
    assert dock.report, dock.status.text
    return dock.report


def repair(words):
    if not dock.findings.dialog.isVisible():
        dock.show_findings()
    found = dock.findings
    rows = [i for i, p in enumerate(found.entries) if p and all(w in p.title for w in words)]
    assert len(rows) == 1, [p.title for p in found.entries if p]
    result_rows.select(found, rows[0])
    dock.call(found.show)
    assert not found.fix.isHidden(), words
    found.fix.click()


def frozen(ed):
    """No protected edit until the layout is complete."""
    before = verify.revision(ed.top)
    ed.view.transaction("note")
    ed.top.shapes(ed.top.layout().layer(999, 0)).insert(pya.Box(0, 0, 10, 10))
    ed.view.commit()
    assert ed.guard.vetoed and ed.protect and verify.revision(ed.top) == before
    ed.rejected = ""


def places(path):
    """Position of every bound object, as the last Export recorded it."""
    return json.loads(streams.sidecar(path).read_text())["places"]


def exercise(path, name, change, *steps):
    copy, cell = damaged(path, name, change)
    ed = attach(copy, cell)
    assert ed, dock.status.text
    for text in ("missing", "Press LVS"):
        assert text in dock.status.text, dock.status.text
    dock.call(dock.tick)
    assert "Press LVS" in dock.status.text, dock.status.text  # Not replaced by the timer.
    frozen(ed)
    dock.run_verify(root / "reports")
    dock.job.present = True
    assert not verified()["lvs_match"]
    for n, words in enumerate(steps):
        repair(words)
        assert verified()["lvs_match"] == (n == len(steps) - 1), dock.status.text
    assert not dock.report["drc_count"] and not ed.dirty and ed.protect
    # Everything is where it was, and an ordinary Export and Attach work again.
    dock.save(str(copy))
    assert dock.status.text.startswith("Saved"), dock.status.text
    assert places(copy) == places(path)
    close()
    ed = attach(copy, cell)
    assert ed and not ed.dirty and not ed.missing, dock.status.text
    close()
    print(path.name, name, "PASS", flush=True)


def refused(path, name, change=lambda top: None, sidecar=None, reason="", cell=None):
    copy, top = damaged(path, name, change)
    if sidecar:
        saved = json.loads(streams.sidecar(copy).read_text())
        sidecar(saved)
        streams.sidecar(copy).write_text(json.dumps(saved))
    assert attach(copy, cell or top) is None, name
    assert reason in dock.status.text and dock.status.text, (name, dock.status.text)
    close()
    print("refused", name, "·", dock.status.text, flush=True)


def drop(*names):
    return lambda top: [named(top, n).delete() for n in names]


def drop_port(net):
    def change(top):
        layout = top.layout()
        uid = next(s.property(schematic._ID) for s in top.shapes(layout.layer(*schematic._PIN)).each()
                   if s.is_text() and s.text_string == net)
        for layer in (schematic._M1, schematic._PIN):
            for shape in [s for s in top.shapes(layout.layer(*layer)).each() if s.property(schematic._ID) == uid]:
                shape.delete()
    return change


def device():
    exercise(export("inv", "gds"), "device", drop("M7"), ["M7", "missing"])

    # A saved result cannot make a damaged layout match either.
    copy, cell = damaged(export("inv", "gds"), "restore", drop("M7"))
    ed = attach(copy, cell)
    result = next((root / "reports").glob("*/result.json"))
    try:
        saved_results._request(ed, result)
    except ValueError as exc:
        assert "M7" in str(exc), exc
    else:
        raise AssertionError("A damaged layout restored a result")
    close()


def two():
    exercise(export("inv", "oas"), "two", lambda top: (drop("M2")(top), drop_port("Y")(top)), ["M2", "missing"], ["Y"])


def inside():
    exercise(export("hierarchy", "gds"), "inside",
             lambda top: named(top.layout().cell("INV_X1"), "M7").delete(), ["M7", "missing"])


def block():
    exercise(export("hierarchy", "gds"), "block", drop("x1"), ["x1", "missing"])


# Anything that the recorded objects do not complete is refused as before.
MATCH = "missing or mismatched layout binding"


def moved(top):
    drop("M7")(top)
    named(top, "M2").transform(pya.Trans(0, 100))


def shifted(saved):
    for row in saved["places"]:
        if row[2] == "instance":
            row[3] = str(pya.ICplxTrans(0, 100) * pya.ICplxTrans.from_s(row[3]))


def wrong_size(saved):
    device = next(d for d in saved["devices"] if d["name"] == "M2")
    device["w"] += 1


def refusals():
    gds, chain = export("inv", "gds"), export("hierarchy", "gds")
    refused(gds, "moved", moved, reason=MATCH)
    refused(gds, "moved-only", lambda top: named(top, "M2").transform(pya.Trans(0, 100)), reason="differ from the sidecar")
    refused(gds, "empty", lambda top: top.clear())
    refused(gds, "duplicate", lambda top: (drop("M7")(top), top.insert(named(top, "M2"))))
    refused(gds, "old-sidecar", drop("M7"), lambda s: s.pop("places"), MATCH)
    refused(gds, "no-digest", drop("M7"), lambda s: s.pop("binding_sha256"), "differ from the sidecar")
    refused(gds, "digest", drop("M7"), lambda s: s.update(binding_sha256="0" * 64), MATCH)
    refused(gds, "places", drop("M7"), shifted, MATCH)
    refused(gds, "malformed", drop("M7"), lambda s: s.update(places=[["INV_X1", 1]]), MATCH)
    refused(gds, "nonsense", drop("M7"), lambda s: s.update(places=[["INV_X1", "x", "shape", "?"]]), MATCH)
    refused(gds, "device-size", drop("M7"), wrong_size)
    refused(gds, "netlist", drop("M7"), lambda s: s.update(spice=s["spice"] + "* edited\n"))
    refused(chain, "wrong-top", drop("x1"), reason="Show the schematic's top cell InverterChain", cell="INV_X1")
    other, _ = damaged(chain, "other", lambda top: None)
    shutil.copyfile(streams.sidecar(gds), streams.sidecar(other))
    assert attach(other, "INV_X1") is None or not dock.require().missing, "Another layout was accepted for repair"
    close()

    # The schematic changed after the export: repair first, then review the change.
    source = Path(paths["inv"])
    text = source.read_text()
    source.write_text(text + "\n")
    refused(gds, "schematic", drop("M7"), reason="schematic has changed")
    source.write_text(text)


for scene in shards.part((device, two, inside, block, refusals)):
    scene()
print("Reopen PASS", flush=True)
