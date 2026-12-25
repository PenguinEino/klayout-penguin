# SPDX-License-Identifier: GPL-3.0-or-later
"""Official TR-1um comparison and offscreen Findings on a damaged INV_X1."""
import os
from pathlib import Path
import tempfile
import time

import pya
from penguin import editor, reports, schematic, ui, verify
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels


def check(folder):
    dock = ui.panel
    dock.window.show()  # The result is docked below the canvas.
    dock.demo()
    channels.place_and_route(dock)
    ed = dock.ed
    ed.bridge = schematic.Bridge(ed.project)
    message = ed.bridge._dir / "to-xschem"
    top = ed.top
    metal = top.shapes(top.layout().find_layer(*schematic._M1))
    labels = top.shapes(top.layout().find_layer(*schematic._PIN))
    label, = [s for s in labels.each() if s.is_text() and s.text_string == "Y"]
    uid = label.property(schematic._ID)
    pad, = [s for s in metal.each() if s.property(schematic._ID) == uid]
    target = pad.bbox()

    def run(case):
        dock.run_verify(folder / case)
        deadline = time.monotonic() + 60
        while dock.job and time.monotonic() < deadline:
            pya.QApplication.processEvents()
            time.sleep(.025)
        print(case, ed.dirty, dock.results.text, dock.status.text, flush=True)
        assert dock.report and not dock.report["drc_count"], dock.status.text
        dock.buttons["Findings"].click()
        assert dock.findings.dialog.isVisible(), dock.status.text
        return dock.findings

    incoming = ed.bridge._dir / "to-klayout"

    def receive(command):
        incoming.write_text(command)
        dock.tick()
        assert not incoming.exists()

    def legal():
        assert not ed.dirty
        receive("NY")
        assert dock.net.currentText == "Y" and dock.lines
        receive("IM2")
        assert dock.focus
        dock.clear(dock.focus)
        receive("Tp2.p")
        assert dock.focus and dock.lines

    def blocked():
        assert ed.dirty
        before = ed.view.box(), list(dock.focus), dock.net.currentText
        dock.paint("Y")
        dock.call(dock.show_net)
        dock.call(dock.show_instance, "p2.p")
        assert not dock.lines and before == (ed.view.box(), dock.focus, dock.net.currentText)
        for command in ("Tp2.p", "NY", "IM2"):
            receive(command)
            assert not dock.lines and before == (ed.view.box(), dock.focus, dock.net.currentText)
            assert dock.report and message.read_text() == "Tp2.p"

    assert not run("normal").rows and dock.report["lvs_match"]
    legal()
    dock.clear(dock.focus)

    def annotate(x):
        ed.view.transaction("Legal annotation")
        top.shapes(top.layout().layer(999, 0)).insert(pya.Box(x, -90000, x + 4000, -86000))
        ed.view.commit()
        assert not ed.guard.vetoed, ed.rejected

    def expect_instance():
        assert incoming.exists()
        dock.tick()
        assert not ed.dirty and not incoming.exists() and dock.focus and "M2" in dock.status.text
        dock.clear(dock.focus)

    # Ordinary dirty geometry must not consume a valid delivery.
    assert ed.protect
    annotate(-90000)
    incoming.write_text("IM2")
    annotate(-78000)
    expect_instance()

    ed.protect = False
    ed.view.transaction("Break port before recovery")
    label.delete()
    ed.view.commit()
    dock.call(dock.tick)
    assert ed.dirty
    dock.window.cm_undo()
    incoming.write_text("IM2")
    annotate(-66000)
    expect_instance()
    print("Instance survives protected edits and post-Undo annotation PASS", flush=True)

    # The timer need not run between changes. A delivery after any
    # number of annotations still belongs to the broken layout.
    receipt = ed.bridge._dir / "reading"
    for poll, edits in ((False, 0), (True, 1), (True, 3), (False, 2)):
        label, = [s for s in labels.each() if s.is_text() and s.text_string == "Y"]
        ed.view.transaction("Break port between ticks")
        label.delete()
        ed.view.commit()
        if poll:
            dock.call(dock.tick)
        for i in range(edits):
            annotate(-54000 + 12000 * i)
        incoming.write_text("IM2")
        for _ in range(edits + 1):
            dock.window.cm_undo()
            assert not incoming.exists() and receipt.read_text() == "IM2"
        # Replay the same layer twice without letting the view redraw.
        dock.window.cm_redo()
        incoming.write_text("IM2")
        dock.window.cm_undo()
        assert not incoming.exists() and receipt.read_text() == "IM2"
        dock.tick()
        assert not ed.dirty and not dock.focus, dock.status.text
        incoming.write_text("IM2")
        expect_instance()
    print("Stale and fresh probes across intervening edits and rapid Undo PASS", flush=True)

    label, = [s for s in labels.each() if s.is_text() and s.text_string == "Y"]
    ed.view.transaction("Remove Y label")
    label.delete()
    ed.view.commit()

    # Before signoff, extraction raises on every tick. Undo must not
    # replay a probe sent while the port was broken.
    incoming.write_text("IM2")
    dock.call(dock.tick)
    assert ed.dirty and not incoming.exists() and not dock.focus, dock.status.text
    dock.window.cm_undo()
    dock.tick()
    assert not ed.dirty and not dock.focus, dock.status.text

    # The mailbox can fill after a failed tick. Undo must retire those
    # messages synchronously, even if nothing polls before recovery.
    dock.window.cm_redo()
    dock.call(dock.tick)
    assert ed.dirty
    incoming.write_text("IM2")
    dock.window.cm_undo()
    assert not incoming.exists() and receipt.read_text() == "IM2"
    dock.tick()
    assert not ed.dirty and not dock.focus, dock.status.text
    dock.window.cm_redo()
    for command in ("NY", "Tp2.p", "IM2"):
        incoming.write_text(command)
        dock.call(dock.tick)
        assert ed.dirty and not incoming.exists() and not dock.focus, dock.status.text
    incoming.write_text("Tp2.p")
    assert ed.bridge.poll() is None and ed.bridge._last
    incoming.write_text("IM2")
    dock.window.cm_undo()
    assert not ed.bridge._last and not incoming.exists() and receipt.read_text() == "IM2"
    # A new delivery with identical content after Undo must still work.
    incoming.write_text("IM2")
    dock.tick()
    assert not ed.dirty and not incoming.exists() and dock.focus and "M2" in dock.status.text
    print("Failed extraction drains probes, fresh instance on Undo PASS", flush=True)
    dock.window.cm_redo()
    dlg = run("missing")
    assert not dock.report["lvs_match"]
    dlg.search.text = "LVS.PORTS"
    row, = dlg.rows
    assert row.terminal == "port.Y" and not row.net and row.box == target, row
    assert "missing" in row.detail and ".SUBCKT" in row.detail, row
    dlg.button.click()
    assert message.read_text() == "Tp2.p" and dock.focus, dock.status.text
    assert ed.view.box().contains(target.center().to_dtype(ed.dbu))
    assert verify.revision(top) == dock.report["layout_sha256"]
    print(row.detail, target, message.read_text(), flush=True)

    blocked()
    dock.tick()
    assert dock.report and dlg.dialog.isVisible()

    # Separate synthetic header control: an internal node spelled Y does
    # not declare a pin. Keep the real deck evidence untouched.
    synthetic = folder / "layout.extracted"
    synthetic.write_text(".SUBCKT INV_X1 A GND VDD\nM1 Y A GND GND NMOS\n.ENDS\n")
    record = dict(dock.report, directory=str(folder), report_sha256={str(synthetic): verify.digest(synthetic)},
                  deck_lvs_match=True, port_error="external pin check failed")
    pin, = reports.findings(ed, record)
    assert pin.terminal == "port.Y" and not pin.net and "external pin check failed" in pin.detail

    # The same gap exists when a failed official report is retained.
    incoming.write_text("IM2")
    dock.window.cm_undo()
    assert not incoming.exists() and receipt.read_text() == "IM2"
    dock.tick()
    assert not dock.report and not dock.focus
    legal()
    dock.window.cm_redo()

    # A detached conductor tagged Y and a stale anchor from the intact
    # editor must never substitute for a missing port identity.
    pad.delete_property(schematic._ID)
    other = metal.insert(pya.Box(-90000, -90000, -86000, -86000))
    other.set_property(editor.NET, editor.PREFIX + "Y")
    for _ in range(4):
        pya.QApplication.processEvents()
    dock.call(dock.tick)
    assert not dock.report and not dlg.dialog.isVisible(), dock.results.text
    dlg = run("internal")
    dlg.search.text = "LVS.PORTS"
    row, = dlg.rows
    assert row.terminal == "port.Y" and not row.net and row.box.empty(), row
    before = ed.view.box()
    message.unlink()
    dlg.button.click()
    assert message.read_text() == "Tp2.p"
    assert not dock.focus and not dock.lines and before == ed.view.box()
    assert "no unique" in dlg.detail.text, dlg.detail.text
    print(row.detail, "no layout jump", flush=True)

    blocked()

    # Duplicate binding IDs are ambiguous even if one of them was the
    # original port. Exercise just the resolver on this synthetic damage.
    for shape in (pad, other):
        shape.set_property(schematic._ID, uid)
    ambiguous, = reports._missing_ports(ed, record)
    assert ambiguous.box.empty() and not ambiguous.net



if os.environ.get("PENGUIN_RESULTS"):
    check(Path(tempfile.mkdtemp(prefix="missing-port-", dir=os.environ["PENGUIN_RESULTS"])))
else:
    with tempfile.TemporaryDirectory() as work:
        check(Path(work))
