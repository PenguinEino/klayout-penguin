# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive real Qt controls and canvas events in the editable fork. See run-tests."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import sys
import subprocess
import tempfile
import time

import pya
from penguin import editor, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrange
import channels
import draw
import examples
import official
import shards

stream = os.environ.get("PENGUIN_GUI_STREAM", "gds")
assert stream in ("gds", "oas")
panel = ui.panel
window = panel.window
app, qt = pya.QApplication, pya.Qt
# The whole way for three circuits, and changed copies of a saved result.
SCENES = dict(workflow=("inv", "mirror", "hierarchy"), databases=("inv", "mirror"), inputs=("inv",))
root = Path(os.environ.get("PENGUIN_GUI_REOPEN", "/nowhere"))


def record(**item):
    print(json.dumps(item, ensure_ascii=False), flush=True)
    with (root / "actions.jsonl").open("a") as log:
        log.write(json.dumps(item, ensure_ascii=False) + "\n")


def settle():
    for _ in range(4):
        app.processEvents()


def choose(button, path):
    """Exercise the actual file chooser, including KLayout StringValue conversion."""
    errors = []
    def enter():
        d = app.activeModalWidget()
        try:
            d.setDirectory(str(path.parent))
            edit = next(v for v in app.allWidgets() if v.isVisible() and v.objectName == "fileNameEdit")
            edit.text = str(path)
            d.accept()
            if d.isVisible():
                raise RuntimeError(f"Dialog did not accept {path}")
        except Exception as exc:
            errors.append(exc)
            if d:
                d.reject()
    timer = pya.QTimer(panel.widget)
    timer.singleShot = True
    timer.timeout += enter
    timer.start(100)
    panel.buttons[button].click()
    settle()
    if errors:
        raise errors[0]
    if button == "Open saved results":
        deadline = time.monotonic() + 320
        while panel.restore.worker and time.monotonic() < deadline:
            settle()
            time.sleep(.02)
        assert panel.restore.worker is None, "Saved result worker did not finish"
    record(button=button, file=path.name, status=panel.status.text)


def repair(ed):
    # Select the longest clear part of a routed bus between neighboring vias.
    lo, cut, hi = [name for name, _ in ed.base.tech.landings["Via"]]
    by_row = {}
    for s in ed.top.shapes(ed.top.layout().layer(*ed.base.tech.layers[cut])).each():
        c = s.bbox().center()
        by_row.setdefault(c.y, []).append(c.x)
    gap, x, y = max((b-a, (a+b)//2, y) for y, xs in by_row.items()
                    for a, b in zip(sorted(xs), sorted(xs)[1:]))
    x = round(x / ed.base.grid) * ed.base.grid
    width = ed.base.rules[hi].width
    assert gap > 3*width
    center, gap = pya.Point(x, y), pya.Box(x - width//2, y - 2*width, x + width//2, y + 2*width)
    net, = ed.base.probe(hi, center)
    ed.view.transaction("Cut " + net)
    for s in list(ed.top.shapes(ed.top.layout().layer(*ed.base.tech.layers[hi])).each_touching(pya.Box(center, center))):
        rest = pya.Region(s.polygon) - pya.Region(gap)
        s.delete()
        editor.put(ed.top, net, {hi: rest})
    ed.view.commit()
    assert not ed.rejected, ed.rejected
    settle()
    panel.tick()
    assert any(i.rule == "OPEN" for i in ed.issues), panel.status.text
    window.cm_undo()
    settle()
    panel.tick()
    assert not ed.issues
    window.cm_redo()
    settle()
    panel.tick()
    assert ed.issues
    draw.wire(ed, net, hi, [pya.Point(x-width, y), pya.Point(x+width, y)], width)
    settle()
    panel.tick()
    assert not ed.issues, (ed.issues, panel.status.text)
    record(repaired=net, layer=hi, point_dbu=str(center))
    ed.view.zoom_fit()
    settle()


def wait_report():
    deadline = time.monotonic() + 60
    while panel.job and time.monotonic() < deadline:
        settle()
        time.sleep(.03)
    assert panel.job is None, "GUI verification did not finish"
    return panel.report


def structure_elements(path):
    # Independent of snapshot.ordered. Compare each full element, including
    # its properties, in its original cell and retain duplicate occurrences.
    data = path.read_bytes()
    offset = 0
    cells = {}
    while offset < len(data):
        size = int.from_bytes(data[offset:offset+2], "big")
        assert 4 <= size <= len(data) - offset
        kind = data[offset+2]
        end = offset + size
        if kind == 6:  # STRNAME
            name = data[offset+4:end].rstrip(b"\0").decode("ascii")
            assert name not in cells
            cells[name] = Counter()
            start = end
        elif kind == 17:  # ENDEL
            cells[name][data[start:end]] += 1
            start = end
        elif kind == 7:  # ENDSTR
            assert start == offset
        offset = end
    return cells


def check_hierarchy(ed, run):
    native = root / "native.gds"
    ed.top.write(str(native))
    submitted = run / "layout.gds"
    cells = structure_elements(submitted)
    assert cells == structure_elements(native)
    context = cells["$$$CONTEXT_INFO$$$"]
    assert context and all(b"PCELL=" in element for element in context)
    assert sum(n for e, n in cells[ed.top.name].items() if e[2] == 10 and b"INV_X1" in e) == 2
    layout = pya.Layout()
    layout.read(str(submitted))
    top = layout.top_cell()
    assert top.name == ed.top.name and verify.revision(top) == verify.digest(submitted)
    record(structures=len(cells), context=sum(context.values()), elements=sum(sum(c.values()) for c in cells.values()))


def case(key, path):
    choose("Open .sch", Path(path))
    ed = panel.require()
    assert ed.project["cell"] == Path(path).stem
    panel.buttons["Place"].click()
    d = panel.placement
    uids = [uid for uid, _ in d.rows]
    arrange.place(ed, uids, x=80000, y=0, gap=30000)
    if key == "mirror":
        arrange.reflect(ed, *uids, "X", 120000)
    d.reload()
    assert all("Placed" in d.units.item(i).text for i in range(len(d.rows))), d.hint.text
    record(case=key, placement=[d.units.item(i).text for i in range(len(d.rows))])
    d.dialog.hide()
    panel.call(channels.place_and_route, panel)
    settle()
    record(status=panel.status.text, issues=len(ed.issues))
    assert not ed.issues, panel.status.text
    repair(ed)
    path = root / (ed.top.name + "." + stream)
    if key == "inv":
        panel.run_verify(root)
        window.cm_undo()
        assert wait_report() is None
        assert "match" not in panel.results.text, panel.results.text
        record(fault="edit during verification", result=panel.results.text)
        window.cm_redo()
        settle()
        panel.tick()
        assert not ed.issues
    result = official.press(panel, lambda button: choose(button, root), wait_report)
    assert result and result["drc_count"] == 0 and result["lvs_match"], panel.status.text
    record(case=key, drc=result["drc_count"], match=result["lvs_match"], sha256=result["layout_sha256"],
           report=Path(result["directory"]).name)
    choose("Export", path)
    assert path.exists() and Path(str(path)+".penguin.json").exists()
    if key == "hierarchy":
        check_hierarchy(ed, Path(result["directory"]))
        panel.buttons["Findings"].click()
        assert panel.findings.dialog.isVisible() and panel.findings.report is panel.report, panel.status.text
        panel.findings.dialog.hide()


def reject_databases(run, copy, raw, mirror):
    lvs = (run / "lvs.lvsdb").read_bytes()
    layout, reference = lvs.rsplit(b"\nH(", 1)
    # Modify native records while retaining the INV top and match log.
    assert lvs.count(b"E(W 10.2)") == 2
    for case, name, payload, diagnostic in (
        ("garbage", "lvs.lvsdb", b"x", "Invalid LVS database"),
        ("trailing garbage", "lvs.lvsdb", lvs + b"x", "Invalid LVS database"),
        ("truncated", "lvs.lvsdb", lvs[:-3], "Invalid LVS database"),
        ("other design", "lvs.lvsdb", (mirror / "lvs.lvsdb").read_bytes(), "top cell"),
        ("mismatch", "lvs.lvsdb", lvs.replace(b"X(INV_X1 INV_X1 1", b"X(INV_X1 INV_X1 2"), "mismatch"),
        ("device mismatch", "lvs.lvsdb", lvs.replace(b"D(1 1 1)", b"D(1 1 2)"), "correspondence mismatch"),
        ("1x1 circuit boundary", "lvs.lvsdb",
         re.sub(rb"(?m)^  R\(\(-?\d+ -?\d+\) \(\d+ \d+\)\)$", b"  R((0 0) (1 1))", lvs, count=1),
         "LVS database differs"),
        ("same top", "lvs.lvsdb", lvs.replace(b"E(W 10.2)", b"E(W 11.2)"), "differs"),
        ("wrong reference", "lvs.lvsdb", layout + b"\nH(" + reference.replace(b"E(W 10.2)", b"E(W 11.2)"), "differs"),
        ("empty DRC", "drc.lyrdb", b"<report-database><top-cell>INV_X1</top-cell><items/></report-database>",
         "DRC database"),
    ):
        artifact = copy / name
        before = artifact.read_bytes()
        assert payload != before
        try:
            artifact.write_bytes(payload)
            data = json.loads(raw)
            data["report_sha256"][str(artifact)] = verify.digest(artifact)
            path = copy / "result.json"
            path.write_text(json.dumps(data))
            choose("Open saved results", path)
            assert not panel.report and diagnostic in panel.status.text, (case, panel.status.text)
            assert "rerun DRC and LVS" in panel.results.text
        finally:
            artifact.write_bytes(before)
            (copy / "result.json").write_text(raw)


def restore_saved(ed, original):
    run = root / original["report"]
    if original["case"] == "hierarchy":
        panel.scope.currentText = "INV_X1"
        panel.buttons["Edit cell"].click()
        assert panel.require().parent is ed and len(panel.context.items) == 2
        choose("Open saved results", run / "result.json")
        assert not panel.report and "top cell" in panel.status.text, panel.status.text
        panel.scope.currentText = ed.top.name
        panel.buttons["Edit cell"].click()
        assert panel.require() is ed and verify.revision(ed.top) == original["sha256"]
    choose("Open saved results", run / "result.json")
    assert panel.report and panel.results.text.startswith("Restored · DRC 0 · LVS match"), panel.status.text
    assert panel.report["layout_sha256"] == original["sha256"] == verify.revision(ed.top)
    record(restored=run.name, summary=panel.results.text)
    if original["case"] == "hierarchy":
        panel.buttons["Findings"].click()
        assert panel.findings.dialog.isVisible() and panel.findings.report is panel.report, panel.status.text
        panel.findings.dialog.hide()


def altered(ed, original, scene):
    """A changed copy of the saved result is refused."""
    run = root / original["report"]
    copy = root / "altered"
    shutil.copytree(run, copy)
    path = copy / "result.json"
    raw = path.read_text().replace(str(run), str(copy))
    if scene == "databases":
        reject_databases(run, copy, raw, next(root / r["report"] for r in exported() if r["case"] == "mirror"))
        return
    marker = root / "unexpected-command"
    data = json.loads(raw)
    data["commands"][0] = ["/usr/bin/touch", str(marker)]
    path.write_text(json.dumps(data))
    choose("Open saved results", path)
    assert not marker.exists() and not panel.report and "Unexpected verification command" in panel.status.text
    assert "rerun DRC and LVS" in panel.results.text
    for key, expected in (("tool", "KLayout verifier"), ("deck", "05_Compare.lvs")):
        data = json.loads(raw)
        if key == "tool":
            data["tool"]["version"] = "KLayout unknown"
        else:
            include = next(k for k in data["input_sha256"] if k.endswith("/05_Compare.lvs"))
            data["input_sha256"][include] = "0" * 64
        path.write_text(json.dumps(data))
        choose("Open saved results", path)
        assert not panel.report and expected in panel.status.text, panel.status.text
    source = Path(ed.project["source"])
    before = source.read_bytes()
    try:
        source.write_bytes(before + b"\n")
        choose("Open saved results", run / "result.json")
        assert not panel.report and "Xschem" in panel.status.text, panel.status.text
    finally:
        source.write_bytes(before)
    # Rehash the changed input and the claimed revision too. A PCell
    # property change leaves the flattened polygons and text intact.
    gds = copy / "layout.gds"
    before = gds.read_bytes()
    changed = before.replace(b"PCELL=cont_p", b"PCELL=cont_x", 1)
    assert changed != before
    gds.write_bytes(changed)
    data = json.loads(raw)
    data["layout_sha256"] = data["input_sha256"][str(gds)] = verify.digest(gds)
    path.write_text(json.dumps(data))
    choose("Open saved results", path)
    assert not panel.report and "Layout differs" in panel.status.text, panel.status.text
    gds.write_bytes(before)
    spice = copy / "reference.spice"
    spice.write_bytes(spice.read_bytes() + b"\n")
    data = json.loads(raw)
    data["input_sha256"][str(spice)] = verify.digest(spice)
    path.write_text(json.dumps(data))
    choose("Open saved results", path)
    assert not panel.report and "Reference SPICE differs" in panel.status.text, panel.status.text
    path.write_text(raw)
    spice.unlink()
    choose("Open saved results", path)
    assert not panel.report and "reference.spice" in panel.status.text, panel.status.text
    (copy / "reference.spice").write_bytes((run / "reference.spice").read_bytes())
    choose("Open saved results", path)
    assert panel.report, panel.status.text
    path.write_text("{}")
    panel.tick()
    assert not panel.report and "Files changed" in panel.results.text
    record(invalidated=panel.results.text)


def exported():
    """What the KLayout before this one has verified and exported."""
    return [r for r in map(json.loads, (root / "actions.jsonl").read_text().splitlines()) if "case" in r and "sha256" in r]


window.resize(1450, 1000)
window.show()
settle()
if "PENGUIN_GUI_REOPEN" in os.environ:
    actions = [json.loads(line) for line in (root / "actions.jsonl").read_text().splitlines()]
    files = [entry["file"] for entry in actions if entry.get("button") == "Export"]
    assert len(files) == len(set(files)) == len(SCENES[os.environ["PENGUIN_GUI_SCENE"]])
    originals = exported()
    assert len(originals) == len(files)
    scene = os.environ["PENGUIN_GUI_SCENE"]
    for name, original in zip(files, originals):
        path = root / name
        cv = window.load_layout(str(path), 1)
        settle()
        panel.buttons["Attach"].click()
        settle()
        ed = panel.require()
        assert ed.top == cv.cell and ed.project and not ed.issues, panel.status.text
        assert not ed.base.flightlines()
        restore_saved(ed, original)
        if scene != "workflow":
            altered(ed, original, scene)
            record(altered=scene)
        result = official.press(panel, lambda button: choose(button, root), wait_report)
        assert result and result["drc_count"] == 0 and result["lvs_match"], panel.status.text
        assert "Restored" not in panel.results.text and result["layout_sha256"] == original["sha256"]
        record(reopened=name, drc=result["drc_count"], match=result["lvs_match"], sha256=result["layout_sha256"],
               report=Path(result["directory"]).name)
        if scene != "workflow":
            break  # The first one is the inverter.
else:
    for scene, kinds in shards.part(SCENES.items()):
        # The audit of a full run reads the folder gui-*.
        prefix = "gui-" if scene == "workflow" else f"altered-{scene}-"
        root = Path(tempfile.mkdtemp(prefix=prefix, dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
        print("GUI evidence", root, flush=True)
        paths = examples.make(root)
        for kind in kinds:
            case(kind, paths[kind])
        subprocess.run(["klayout", "-e", "-nc", "-z", "-rm", str(Path(__file__).resolve().parents[1] / "start.py"),
                        "-r", str(Path(__file__).resolve())],
                       env=dict(os.environ, PENGUIN_GUI_REOPEN=str(root), PENGUIN_GUI_SCENE=scene), timeout=900, check=True)
        done = [json.loads(line) for line in (root / "actions.jsonl").read_text().splitlines()]
        assert sum("reopened" in line for line in done) == (3 if scene == "workflow" else 1)
        assert [line["altered"] for line in done if "altered" in line] == ([] if scene == "workflow" else [scene])
    print("GUI workflow PASS", flush=True)
