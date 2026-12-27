# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the official decks on a faulty layout and navigate their Qt findings."""
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace

import pya
from penguin import editor, reports, schematic, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
from inverter_fixture import route_inverter


def settle():
    for _ in range(4):
        pya.QApplication.processEvents()


def check(folder):
    dock = ui.panel
    dock.window.show()
    source = Path(examples.make(folder)["inv"])
    project = schematic.read(source)
    cv = dock.window.create_layout(project["pdk"], 1)
    top = cv.layout().create_cell(project["cell"])
    cv.cell = top
    schematic.apply(top, project)
    route_inverter(top, project)
    metal = top.shapes(cv.layout().layer(*schematic._M1))
    # One ambiguous physical short and a separate too-thin branch rooted on A.
    metal.insert(pya.Box(-2000, 0, 2000, 500))
    metal.insert(pya.Box(-23400, 20200, -22900, 28000))
    ed = dock.add_editor(dock.window.current_view(), top, project)
    ed.bridge = schematic.Bridge(project)
    settle()

    def rerun():
        dock.run_verify(folder)
        end = time.monotonic() + 60
        while dock.job and time.monotonic() < end:
            settle()
            time.sleep(0.025)
        report = dock.report
        assert report and report["drc_count"] > 0 and not report["lvs_match"], dock.status.text
        return report

    report = rerun()
    dock.buttons["Findings"].click()
    settle()
    dlg = dock.findings
    assert dlg.dialog.isVisible(), dock.status.text
    # Refreshing the local rows of the same layout must keep the official result.
    verdict = dock.results.text
    ed.refresh()
    dock.tick()
    assert dock.report is report and dlg.report is report and dock.results.text == verdict
    assert dock.listed == ed.issues + ed.notices
    widths = [f for f in dlg.rows if f.code == "M1.W1"]
    assert len(widths) == report["drc_count"]
    branch = next(f for f in widths if f.net == "A" and f.box.top == 28000)
    assert "0.5 µm" in branch.detail
    dlg.items.currentRow = dlg.rows.index(branch)
    dlg.button.click()
    assert dock.focus and dock.net.currentText == "A", dock.status.text
    message = ed.bridge._dir / "to-xschem"
    assert message.read_text() == "NA"
    dlg.items.currentRow = dlg.rows.index(next(f for f in widths if f.box.left == -700))
    dlg.button.click()
    assert message.read_text() == "N", "A short should never choose a single schematic owner"
    dlg.search.text = "LVS.DEVICE"
    assert dlg.rows and dlg.rows[0].instance == "M2"
    dlg.button.click()
    assert message.read_text() == "IM2"
    dlg.search.text = "LVS.NET"
    assert all(not f.net for f in dlg.rows if "GND,Y" in f.detail)
    assert all(not f.box.empty() for f in dlg.rows)
    print("DRC and LVS navigation · exact markers, pin ownership, ambiguity handling PASS", flush=True)

    def refused(action, *, keep=None):
        before = message.read_text()
        try:
            action()
        except (ValueError, RuntimeError, OSError):
            assert message.read_text() == before
            assert dock.report is keep, dock.results.text
            if keep is None:
                assert "LVS mismatch" not in dock.results.text
                assert not dlg.dialog.isVisible() and not dlg.summary.text
                assert not dlg.rows and not dlg.results
            return
        raise AssertionError("Opened or navigated a stale report")

    def local_only():
        """The old result is gone for good. What opens is the list of the checks after each edit."""
        before = message.read_text()
        dlg.open()
        assert dlg.dialog.isVisible() and dock.issues.isVisible() and not dlg.split.isVisible()
        assert dock.report is None and dlg.report is None and not dlg.rows and not dlg.results
        assert "LVS mismatch" not in dock.results.text + dlg.summary.text + dlg.dialog.windowTitle
        try:
            dlg.locate()
        except ValueError:
            assert message.read_text() == before
            return
        raise AssertionError("Navigated a stale report")

    text = source.read_text()
    source.write_text(text + "\n")
    refused(dlg.locate)
    source.write_text(text)
    local_only()
    report = rerun()
    dlg.open()
    for action, missing in ((dlg.locate, False), (dlg.open, False), (dlg.locate, True)):
        path = Path(report["drc_report"])
        original = path.read_bytes()
        if missing:
            path.unlink()
        else:
            path.write_bytes(original + b"\n")
        try:
            refused(action)
        finally:
            path.write_bytes(original)
        local_only()
        report = rerun()
        dlg.open()

    dock.owner = None
    refused(dlg.locate, keep=report)
    dock.owner = ed
    dlg.open()
    old = reports.Dialog(dock)
    old.open()
    report = rerun()
    dlg.open()
    refused(old.locate, keep=report)
    assert dlg.dialog.isVisible() and dlg.report is report
    with ed.change("test revision"):
        top.shapes(cv.layout().layer(250, 0)).insert(pya.Box(0, 0, 2000, 2000))
    assert verify.revision(top) != report["layout_sha256"]
    refused(dlg.locate)
    report = rerun()
    with ed.change("edit before a local refresh"):
        top.shapes(cv.layout().layer(250, 0)).insert(pya.Box(3000, 0, 5000, 2000))
    ed.refresh()
    assert not ed.dirty and verify.revision(top) != report["layout_sha256"]
    dock.tick()
    assert dock.report is None and dlg.report is None
    print("Report revision guards · schematic, report file, editor and layout changes PASS", flush=True)


def repeated_child(folder):
    project = schematic.read(Path(folder) / "InverterChain.sch")
    ly = pya.Layout()
    top = ly.create_cell(project["cell"])
    schematic.apply(top, project)
    channels.prepare(top, project)
    channels.apply(top, project, channels.plan(editor.snapshot(top, project)))
    child = ly.cell("INV_X1")
    ports = schematic.anchors(child, schematic.child_project(project, child.name))
    points = {label: pt for _, _, pt, label, _ in ports}
    child.shapes(ly.layer(*schematic._M1)).insert(pya.Box(points["M2.D"], points["M2.S"] + pya.Vector(0, 500)))
    result = verify.run(top, project, folder)
    assert result["drc_count"] and not result["lvs_match"]
    ed = SimpleNamespace(top=top, project=project, dbu=ly.dbu, base=editor.snapshot(top, project))
    rows = list(reports.findings(ed, result))
    assert {row.instance for row in rows if row.code == "LVS.DEVICE"} == {"x1/M2", "x2/M2"}
    pins = {r.terminal: r.box for r in rows if r.code == "LVS.PIN"}
    assert set(pins) == {"x1/port.GND", "x2/port.GND"}
    for a in ed.base.anchors:
        if a.label in pins:
            assert pins[a.label].contains(a.point)
    print("LVS · repeated child terminals and transformed geometry PASS", flush=True)


def repeated_marker(folder):
    """A synthetic report on a generated cell. Show both markers at every array element."""
    ly = pya.Layout()
    ly.dbu = .001
    top, child = ly.create_cell("ARRAY"), ly.create_cell("UNIT")
    cols, rows, step = 17, 15, 12000
    child.shapes(ly.layer(*schematic._M1)).insert(pya.Box(0, 0, 500, 5000))
    top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(), pya.Vector(step, 0),
                                pya.Vector(0, step), cols, rows))
    db = pya.ReportDatabase("DRC")
    cell, category = db.create_cell(child.name), db.create_category("M1.W1: narrow")
    for y in (1, 3):
        db.create_item(cell, category).add_value(pya.DBox(0, y, .5, y + 1))
    path = str(Path(folder) / "repeated.lyrdb")
    db.save(path)
    ed = SimpleNamespace(top=top, project=None, dbu=ly.dbu, dirty=True)
    report = dict(drc_count=2, drc_report=path, input_sha256={}, lvs_match=None)
    found = list(reports.findings(ed, report))
    assert len(found) == rows * cols * 2
    for number, y in enumerate((1000, 3000)):
        expected = {pya.Box(i*step, j*step + y, i*step + 500, j*step + y + 1000)
                    for i in range(cols) for j in range(rows)}
        assert {f.box for f in found if f.items == {number}} == expected
    print("DRC · two synthetic markers at all 255 generated placements PASS", flush=True)


with tempfile.TemporaryDirectory(prefix="penguin-findings-") as folder:
    repeated_marker(folder)
    check(folder)
    repeated_child(folder)
