# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""A design goes from Penguin to the stock KLayout and back, as GDS and as OASIS.

The stock program is the same build without any part of Penguin, in a process of its own. What it leaves
alone stays as it is, and what it changes is named together with the way out. The official decks judge
the file itself and what Penguin makes of it.
"""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import examples
import plain_circuits
import plain_flow
import shards
from penguin import explain_layout, rebuild, schematic, streams, ui, verify, wording

wording.language = "ja"
dock = ui.panel
dock.timer.stop()
dock.on_save.box.checked = False
win = dock.window
root = Path(tempfile.mkdtemp(prefix="return-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
STOCK = """
import os, pya, sys, traceback
assert not [name for name in sys.modules if name.startswith("penguin")]
try:
    view = pya.MainWindow.instance().load_layout({source!r}, 1) and pya.LayoutView.current()
    layout, top = view.active_cellview().layout(), view.active_cellview().cell
    M1, TEXT = layout.layer(13, 0), layout.layer(48, 0)
    device = lambda name: next(i for i in top.each_inst() if str(i.property(122)) == "pg1:" + name + ":0")
    label = lambda name: next(s for s in top.shapes(TEXT).each() if s.is_text() and s.text_string == name)
    options = pya.SaveLayoutOptions()
    options.set_format_from_filename({target!r})
    view.transaction("Edit")
    {edit}
    view.commit()
    view.save_as(view.active_cellview().index(), {target!r}, options)
except Exception:
    traceback.print_exc()
    os._exit(1)
os._exit(0)
"""


def stock(source, target, edit):
    script = target.with_suffix(".py")
    script.write_text(STOCK.format(source=str(source), target=str(target), edit=edit or "pass"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PENGUIN") and k != "KLAYOUT_PYTHONPATH"}
    env["KLAYOUT_HOME"] = str(root / "stock-home")
    result = subprocess.run(["klayout", "-e", "-nc", "-z", "-r", str(script)], env=env, cwd=root, timeout=100,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert result.returncode == 0 and target.exists(), result.stdout[-2000:]


def close():
    while win.current_view():
        win.close_current_view()
    dock.call(dock.tick)


def attach(path):
    win.load_layout(str(path), 1)
    dock.call(dock.attach)
    ed = dock.ed
    return ed if ed and ed.view == win.current_view() else None


def content(top):
    """Everything drawn, one row for each object, without its link to the schematic."""
    layout, rows = top.layout(), Counter()
    for i in top.each_inst():
        rows[i.cell.name.split("$")[0], str(i.trans)] += 1
    for index in layout.layer_indexes():
        for shape in top.shapes(index).each():
            rows[str(layout.get_info(index)), str(shape.text if shape.is_text() else shape.polygon)] += 1
    return rows


def drawn(folder):
    """The inverter from bare PCells, drawn and exported with Penguin."""
    sch = examples.make(folder / "sch")["inv"]
    ed = dock.generate(sch)
    ed.view.transaction("Draw")
    plain_circuits.arrange(ed.top, ed.project)
    plain_circuits.finish(ed.top, ed.project)
    ed.view.commit()
    dock.call(dock.tick)
    return sch, ed


REFUSED = {
    "copy": ("i = device('M7'); top.insert(pya.CellInstArray(i.cell_index, pya.Trans(60000, 0) * i.trans))"
             ".set_property(122, i.property(122))", "M7 が 2 つ以上ある。余分な方を消してください。"),
    "text": ("label('A').text_string = 'B'", "ピンの名前が A ではない。文字を「A」に戻してください。"),
    "device": ("device('M7').transform(pya.Trans(1000, 60000))", "M7 が、前に Penguin で保存した時の位置にありません。"
               "元の位置（M7 は x 0、y 28 µm）に戻してから、もう一度 Attach を押してください。"),
    "port": ("label('A').transform(pya.Trans(500, 0))", "ピン A が、前に Penguin で保存した時の位置にありません。"),
    "unit": ("options.dbu = 0.0005", "データベース単位が 0.0005 µm に変わっています。"),
    "name": ("top.name = 'OTHER'", "このファイルに、回路図のトップセル INV_X1 がありません。"),
}
# Nothing is missing here. The objects lack only their link, and must not come twice.
RETYPED = "s = label('A'); t = s.text.dup(); s.delete(); top.shapes(TEXT).insert(t); " \
          "i = device('M7'); a = i.cell_inst; i.delete(); top.insert(a)"
# Edit > Selection > Make Cell of the stock program keeps the link, one cell deeper.
GROUPED = "i = device('M7'); c = layout.create_cell('GROUP'); c.insert(i.cell_inst).set_property(122, i.property(122)); " \
          "i.delete(); top.insert(pya.CellInstArray(c.cell_index(), pya.Trans()))"
# The tap of the substrate is a drawing of the user, not a part of a device.
TAP = "next(i for i in top.each_inst() if i.cell.name.startswith('cont_p')).transform(pya.Trans(500, 0))"


def scene(suffix, name):
    folder = root / f"{name}-{suffix}"
    folder.mkdir()
    first, path = folder / f"first.{suffix}", folder / f"changed.{suffix}"
    sch, ed = drawn(folder)
    cell, before = ed.top.name, content(ed.top)
    streams.export(ed, first)
    if name == "older":  # The sidecar of a version that also counted the place of the tap.
        saved = json.loads(streams.sidecar(first).read_text())
        old = schematic._binding_digest(ed.top, ed.project, tap=True)
        assert old != saved["binding_sha256"]
        streams.sidecar(first).write_text(json.dumps(dict(saved, binding_sha256=old)))
    close()
    edit = REFUSED[name][0] if name in REFUSED else {"same": "", "older": "", "retyped": RETYPED, "grouped": GROUPED, "tap": TAP, "other": (
        "layout.create_cell('NOTE').shapes(M1).insert(pya.Box(0, 0, 9000, 9000))"),
        "wire": "top.shapes(M1).insert(pya.Box(30000, 0, 40000, 10000))"}[name]
    stock(first, path, edit)
    shutil.copyfile(streams.sidecar(first), streams.sidecar(path))
    ed = attach(path)
    if name in REFUSED:
        assert ed is None and REFUSED[name][1] in dock.status.text and "Attach" in dock.status.text, dock.status.text
        print("refused", suffix, name, dock.status.text, flush=True)
        close()
        return
    assert ed and ed.project, dock.status.text
    after = content(ed.top)
    assert (after == before) == (name not in ("wire", "tap", "grouped")), (after - before, before - after)
    if name == "grouped":
        fault, = explain_layout.Terminals(ed.top, ed.project).faults
        try:
            rebuild.place(ed, fault.key)
        except ValueError as exc:
            assert "M7 は、回路図にないセル GROUP の中にあります" in str(exc), exc
        else:
            raise AssertionError("a second M7 on the first")
        assert content(ed.top) == after
        view = ed.view
        unit = pya.ObjectInstPath()
        unit.top, unit.cv_index = ed.top.cell_index(), view.active_cellview().index()
        unit.append_path(pya.InstElement.new_i(next(i for i in ed.top.each_inst() if i.cell.name == "GROUP")))
        view.object_selection = [unit]

        def one_level():
            app = pya.QApplication.instance()
            dialog = app.activeModalWidget()
            next(w for w in app.allWidgets() if w.objectName == "first_level_rb" and w.window() == dialog).click()
            dialog.accept()

        timer = pya.QTimer(win)
        timer.singleShot = True
        timer.timeout = one_level
        timer.start(300)
        win.menu().action("edit_menu.selection_menu.flatten_insts").trigger()
        dock.call(dock.tick)
        assert content(ed.top) == before, (content(ed.top) - before, dock.status.text)
        assert not explain_layout.Terminals(ed.top, ed.project).faults
    if name == "retyped":
        faults = explain_layout.Terminals(ed.top, ed.project).faults
        assert {f.label for f in faults} == {"M7", "port.A"}, faults
        for fault in faults:
            rebuild.place(ed, fault.key)
        assert content(ed.top) == before, content(ed.top) - before
        dock.call(dock.tick)
        win.cm_undo()
        win.cm_undo()
        assert content(ed.top) == before and len(explain_layout.Terminals(ed.top, ed.project).faults) == 2
        win.cm_redo()
        win.cm_redo()
        dock.call(dock.tick)
    assert not ed.issues, ed.issues
    report = verify.run(ed.top, ed.project, folder / "penguin")
    plain = plain_flow.check(sch, path, cell, folder / "plain")
    assert (report["drc_count"], report["lvs_match"]) == (plain.drc.total(), plain.lvs) == (0, True), (report, plain)
    again = folder / f"again.{suffix}"
    dock.save(str(again))
    assert ("NOTE は入っていません" in dock.status.text) == (name == "other"), dock.status.text
    after = content(ed.top)
    close()
    ed = attach(again)
    assert ed and ed.project and content(ed.top) == after and not ed.issues, dock.status.text
    close()
    print("accepted", suffix, name, flush=True)


for item in shards.part([(suffix, name) for suffix in ("gds", "oas")
                         for name in ("same", "older", "wire", "tap", "retyped", "grouped", "other", *REFUSED)]):
    scene(*item)
