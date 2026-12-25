# SPDX-License-Identifier: GPL-3.0-or-later
"""Xschem net and device ECO through Qt, native Undo, both stream restarts and signoff."""
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pya
from penguin import eco_nets, editor, manual, schematic, streams, taps, ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package), str(package / "xschem")]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import draw
import examples
import audit
import shards
import together
from penguin import wording

wording.language = "en"

P, B = pya.Point, pya.Box
dock = ui.panel
window = dock.window


def settle():
    for _ in range(3):
        pya.QApplication.processEvents()
    dock.tick()


def state(ed):
    """Compare complete records even if rollback changed native slot order."""
    def props(o):
        return tuple(sorted(o.properties().items()))
    ly = ed.top.layout()
    return {cell.name: (props(cell),
                        Counter((i.cell_inst, props(i)) for i in cell.each_inst()),
                        Counter((layer, str(s), props(s)) for layer in ly.layer_indexes()
                                for s in cell.shapes(layer).each()))
            for cell in ly.each_cell()}, deepcopy(ed.project)


def inverter(root):
    # Xschem can prefer the PDK's INV_X1.sym even beside a local copy.
    # Give both source files a unique basename for editable ECO examples.
    original = Path(examples.make(root)["inv"])
    source = original.with_name("EcoInverter.sch")
    lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
    source.write_bytes(original.read_bytes())
    source.with_suffix(".sym").write_bytes((lib / "INV_X1.sym").read_bytes())
    return source


def check_inverter(project, supply, device="MM7"):
    assert project["cell"] == "EcoInverter"
    assert [p["net"] for p in project["ports"]] == ["A", "OUT", "GND", supply]
    lines = project["spice"].splitlines()
    assert lines[0] == f".subckt EcoInverter {supply} A OUT GND", lines
    assert [line.split()[:6] for line in lines[1:-1]] == [
        [device, "OUT", "A", supply, supply, "PMOS"], ["MM2", "OUT", "A", "GND", "GND", "NMOS"]]
    assert project["header_symbol"] == str(Path(project["source"]).with_suffix(".sym"))
    assert project["header_symbol"] in project["symbols"]
    schematic.validate_reference(project)


def review(path, *pairs):
    source = Path(path)
    text = source.read_text()
    for old, new in pairs:
        assert "lab=" + old + "}" in text
        text = text.replace("lab=" + old + "}", "lab=" + new + "}")
    source.write_text(text)
    symbol = source.with_suffix(".sym")
    if symbol.is_file():
        text = symbol.read_text()
        for old, new in pairs:
            assert f"name={old} " in text
            text = text.replace(f"name={old} ", f"name={new} ").replace("{" + old + "}", "{" + new + "}")
        symbol.write_text(text)
    dock.buttons["Update"].click()
    r = dock.eco
    assert r.dialog.isVisible() and r.changes, dock.status.text
    return r


def apply(r, select=lambda c: True, error=None):
    ed = dock.require()
    before = state(ed)
    r.none.click()
    for i, c in enumerate(r.changes):
        r.items.item(i).setSelected(select(c))
    r.button.click()
    settle()
    assert not ed.view.is_transacting()
    if error:
        assert r.dialog.isVisible() and error in r.hint.text, (error, r.hint.text)
        assert state(ed) == before
    else:
        assert state(ed) != before, r.hint.text
        assert r.dialog.isVisible() == bool(ed.project.get("pending")), r.hint.text


def own_label(ed, net):
    uid = next(schematic._uid(p["name"], "port") for p in ed.project["ports"] if p["net"] == net)
    return schematic._ports(ed.top, ed.project)[uid]


def aliases(ed, original, renames):
    actual = ed.base
    expected = {renames.get(name, name) for name in original._groups}
    assert expected == set(actual._groups) and expected <= set(schematic.nets(ed.project))
    for layer in original.layers:
        assert (original.layers[layer] ^ actual.layers[layer]).is_empty(), layer
    for name, groups in original._groups.items():
        for group in groups.values():
            for a in group:
                assert actual.probe(a.layer, a.point) == {renames.get(name, name)}, a


def history(ed, before):
    after = state(ed)
    window.cm_undo()
    settle()
    assert state(ed) == before
    window.cm_redo()
    settle()
    assert state(ed) == after


def seed(ed, fn):
    # Simulate annotations from an existing stream, before managed editing.
    ed.protect = False
    ed.view.transaction("Imported metal and labels")
    try:
        fn()
        ed.view.commit()
    finally:
        ed.protect = True
    settle()
    ed.refresh()


def own(ed, name):
    return next(a.point for a in ed.base.anchors if a.label == "port." + name)


def shape_layer(ed, spec):
    return ed.top.shapes(ed.top.layout().layer(*spec))


def legacy(root):
    source = inverter(root / "old")
    ed = dock.generate(source)
    path = root / "legacy.gds"
    dock.save(path)
    sidecar = streams.sidecar(path)
    project = json.loads(sidecar.read_text())
    project["symbols"].pop(project.pop("header_symbol"))
    sidecar.write_text(json.dumps(project))
    original = sidecar.read_bytes()
    window.close_current_view()
    settle()
    window.load_layout(str(path), 1)
    dock.buttons["Attach"].click()
    settle()
    ed = dock.require()
    assert ed.project.get("pending") and schematic.stale(ed.project)
    before = list(schematic.anchors(ed.top, ed.project))
    dock.buttons["Update"].click()
    r = dock.eco
    assert r.dialog.isVisible() and not r.changes and r.button.text == "Refresh link"
    r.button.click()
    settle()
    assert not r.dialog.isVisible() and not ed.project.get("pending")
    assert ed.project == schematic.read(source) and before == schematic.anchors(ed.top, ed.project)
    assert sidecar.read_bytes() == original
    window.close_current_view()
    settle()
    print("Legacy sidecar Attach pending → Refresh link, source and file preserved PASS")


def controls(root):
    for case, error in (("collision", "already in use"), ("mixed", "already in use"),
                        ("external", "external label"), ("manual", "external label"),
                        ("overlap", "conflicting ownership")):
        source = inverter(root / case)
        ed = dock.generate(source)
        port = own(ed, "Y")
        m1 = shape_layer(ed, editor.LAYERS["M1"])
        labels = shape_layer(ed, editor.LABELS["M1"])
        if case == "overlap":
            seed(ed, lambda: labels.insert(pya.Text("A", pya.Trans(port.x, port.y))))
            assert ed.base.probe("M1", port) == {"A", "Y"}
        else:
            note = "OUT" if case in ("collision", "mixed") else "Y"
            def add():
                m1.insert(B(80000, 0, 90000, 7000))
                s = labels.insert(pya.Text(note, pya.Trans(84000, 3000)))
                if case == "manual":
                    s.set_property(manual.MANUAL, manual.PREFIX + "X")
            seed(ed, add)
        if case == "mixed":
            source.write_text(source.read_text().replace("10.2u", "13.6u"))
        r = review(source, ("Y", "OUT"))
        revision = verify.revision(ed.top)
        apply(r, error=error)
        if case in ("manual", "external"):
            assert verify.revision(ed.top) == revision
        r.dialog.reject()
        window.close_current_view()
        settle()
    print("Existing owner, mixed edit, foreign label, conflicting net vetoed PASS")


def pin_edit(root):
    for wire in ("none", "extension", "coincident"):
        source = Path(examples.make(root / f"pin-{wire}")["hierarchy"])
        ed = dock.generate(source)
        a, = (a.point for a in ed.base.anchors if a.label == "x2/port.A")
        witness = a
        if wire != "none":
            m1 = shape_layer(ed, editor.LAYERS["M1"])
            if wire == "extension":
                box = B(a.x, a.y - 1400, a.x + 14500, a.y + 1400)
                witness = a + pya.Vector(12000, 0)
            else:
                x2 = schematic._instances(ed.top, ed.project)["pg1:x2:block"]
                pads = x2.cell.shapes(ed.top.layout().layer(*editor.LAYERS["M1"]))
                box, = (x2.trans * s.bbox() for s in pads.each()
                        if s.property(122) and (x2.trans * s.bbox()).contains(a))
            seed(ed, lambda: m1.insert(box))
        assert ed.base.probe("M1", witness) == {"MID"}
        before = state(ed)
        source.write_text(source.read_text().replace("name=p6 lab=MID", "name=p6 lab=A"))
        r = review(source)
        assert len(r.changes) == 1 and r.changes[0].pin == "A"
        if wire == "none":
            apply(r)
            assert ed.base.probe("M1", a) == {"A"}
            history(ed, before)
        else:
            apply(r, error="Retained M1")
            assert ed.base.probe("M1", witness) == {"MID"}
            r.dialog.reject()
        window.close_current_view()
        settle()
    print("x2.A rebind allowed only without manual extension or coincident wire PASS")


def metadata(root):
    source = inverter(root / "metadata")
    ed = dock.generate(source)
    p, q = own(ed, "Y"), P(80000, 5000)
    m1 = shape_layer(ed, editor.LAYERS["M1"])
    seed(ed, lambda: m1.insert(B(75000, 0, 85000, 10000)))
    draw.bind(ed, "M1", q, "Y")
    draw.wire(ed, "Y", "M1", [p, p + pya.Vector(15000, 0)], 1800)
    draw.box(ed, "Y", "M1", P(95000, -5000), P(118000, 16000))
    buried = B(100000, 0, 108000, 6000)
    seed(ed, lambda: m1.insert(buried))
    initial = ed.base
    before = state(ed)
    r = review(source, ("Y", "OUT"))
    apply(r)
    history(ed, before)
    aliases(ed, initial, {"Y": "OUT"})
    for ext in ("gds", "oas"):
        path = root / f"metadata.{ext}"
        dock.save(path)
        ly = pya.Layout()
        ly.read(str(path))
        top = ly.top_cell()
        project = schematic.load(streams.sidecar(path), top)
        check_inverter(project, "VDD")
        actual = editor.snapshot(top, project)
        assert actual.probe("M1", q) == {"OUT"}
        assert [label.text_string for _, labels in editor.layers(top, editor.LABELS)
                for label in labels.each() if manual.is_manual(label)] == ["OUT"]
        assert actual.probe("M1", buried.center()) == {"OUT"}
    print("Label, wires and hidden fixed metal after Undo/Redo + GDS/OASIS PASS")


def hierarchy(root):
    source = examples.make(root / "hierarchy")["hierarchy"]
    ed = dock.generate(source)
    dock.call(channels.place_and_route, dock)
    settle()
    assert not ed.issues
    insts = schematic._instances(ed.top, ed.project)
    first, second = (insts["pg1:" + name + ":block"] for name in ("x1", "x2"))
    sub = first.cell
    spec = schematic.child_project(ed.project, sub.name)
    y = next(p for net, layer, p, label, _ in schematic.anchors(sub, spec) if label == "port.Y")
    labels = sub.shapes(sub.layout().layer(*editor.LABELS["M1"]))
    seed(ed, lambda: labels.insert(pya.Text("Y", pya.Trans(y.x, y.y))))
    original = Counter((str(s), str(s.properties())) for s in labels.each())
    before, initial = state(ed), ed.base
    r = review(source, ("MID", "Inter"), ("Y", "OUT"))
    apply(r)
    aliases(ed, initial, {"MID": "Inter", "Y": "OUT"})
    assert not ed.issues and not ed.base.flightlines()
    assert ed.base.probe("M1", first.trans * y) == {"Inter"}
    assert ed.base.probe("M1", second.trans * y) == {"OUT"}
    assert Counter((str(s), str(s.properties())) for s in labels.each()) == original
    history(ed, before)
    print("Repeated INV_X1, opposite orientation, same spelling and distinct parent owners PASS")


def paired_attributes(ed, name, net):
    inst = schematic._instances(ed.top, ed.project)[schematic._uid(name, 0)]
    assert inst.property(77) == "keep-device"
    wire, = (s for s in shape_layer(ed, editor.LAYERS["M1"]).each() if s.property(77) == "keep-wire")
    assert editor.tag(wire, editor.NET) == net
    return inst.cell_inst, wire.polygon


def paired(root):
    path = inverter(root)
    ed = dock.generate(path)
    dock.call(channels.place_and_route, dock)
    settle()
    assert not ed.issues and not ed.base.flightlines()

    def annotate():
        schematic._instances(ed.top, ed.project)["pg1:M7:0"].set_property(77, "keep-device")
        wire = next(s for s in shape_layer(ed, editor.LAYERS["M1"]).each() if editor.tag(s, editor.NET) == "Y")
        wire.set_property(77, "keep-wire")

    seed(ed, annotate)
    initial, before = ed.base, state(ed)
    placement = paired_attributes(ed, "M7", "Y")
    renamed = path.read_text().replace("name=M7 ", "name=M8 ")

    def pair(*nets):
        r = review(path, *nets)
        assert r.options == [(("EcoInverter", "M7"), "M8")]
        r.link.click()
        return r

    path.write_text(renamed)
    apply(pair())
    aliases(ed, initial, {})
    assert paired_attributes(ed, "M8", "Y") == placement
    history(ed, before)
    window.cm_undo()
    settle()

    # Split the drain wire and tie M8.D to VDD instead of OUT.
    path.write_text(renamed.replace("100 -180 100 -140", "100 -160 100 -140") +
                    "\nC {devices/lab_pin.sym} 100 -180 0 0 {name=p5 lab=VDD}\n")
    r = pair(("Y", "OUT"))
    assert any(c.name == "M8" and c.pin == "D" and "→ VDD" in c.detail for c in r.changes)
    assert not eco_nets.plan(ed, r.incoming, {c.id for c in r.changes}, r.renames)
    apply(r, error="Short:")
    r.dialog.reject()
    assert state(ed) == before

    path.write_text(renamed.replace("lab=Y}", "lab=OUT}"))
    r = pair()
    apply(r, lambda c: c.kind == "rename" or c.name == "M8", "select all related")
    # The pair identifies the drain, but selecting only the net must leave
    # the old physical device and its properties intact until a later Apply.
    apply(r, lambda c: c.kind in ("port", "pin"))
    aliases(ed, initial, {"Y": "OUT"})
    assert paired_attributes(ed, "M7", "OUT") == placement
    assert [c.kind for c in r.changes] == ["rename"]
    assert ed.project["pending"] == [r.changes[0].id]
    history(ed, before)
    pending = state(ed)
    apply(r)
    assert paired_attributes(ed, "M8", "OUT") == placement
    history(ed, pending)
    window.cm_undo()
    window.cm_undo()
    settle()
    assert state(ed) == before
    apply(pair())
    aliases(ed, initial, {"Y": "OUT"})
    assert paired_attributes(ed, "M8", "OUT") == placement
    history(ed, before)
    assert ed.project == schematic.read(path) and not ed.issues and not ed.base.flightlines()
    for ext in ("gds", "oas"):
        dock.save(root / ("renamed." + ext))
    print("M7 → M8 alone, drain rewire veto, combined Y → OUT and Undo/Redo PASS", flush=True)


def repeated_pair(root):
    source = Path(examples.make(root)["hierarchy"])
    lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
    (root / "Shared.sym").write_bytes((lib / "INV_X1.sym").read_bytes())
    child = root / "Shared.sch"
    child.write_text((root / "INV_X1.sch").read_text().replace("3.4u l=1u m=1", "3.4u l=1u m=2"))
    source.write_text(source.read_text().replace("{INV_X1.sym}", "{./Shared.sym}"))
    ed = dock.generate(source)
    settle()
    # A retained, tagged MID island makes a partial parent rename unsafe.
    island = B(-400000, -400000, -396000, -396000)
    seed(ed, lambda: editor.put(ed.top, "MID", {"M1": pya.Region(island)}))
    initial, before = ed.base, state(ed)
    child.write_text(child.read_text().replace("name=M2 ", "name=M9 "))
    r = review(source, ("MID", "Inter"))
    assert r.options == [(("Shared", "M2"), "M9")]
    r.link.click()
    apply(r, lambda c: c.name == "x1" or c.kind == "rename", "select all related")
    apply(r)
    aliases(ed, initial, {"MID": "Inter"})
    assert ed.base.probe("M1", island.center()) == {"Inter"}
    for block, net in (("x1", "Inter"), ("x2", "Y")):
        for index in range(2):
            label = f"{block}/M9[{index}].D"
            assert [a.net for a in ed.base.anchors if a.label == label] == [net], label
    history(ed, before)
    print("Repeated parallel device rename preserves distinct parent owners PASS", flush=True)


def write(root, path):
    ed = dock.generate(path)
    dock.call(channels.place_and_route, dock)
    settle()
    assert not ed.issues and not ed.base.flightlines()
    pin, = (a.point for a in ed.base.anchors if a.label == "M7.BG")
    center = pin + pya.Vector(0, -5000)
    draw.tap(ed, "cont_n", "VDD", center)
    draw.wire(ed, "VDD", "M1", [center, pin], 1800)
    before = state(ed)
    initial = ed.base
    r = review(path, ("Y", "OUT"), ("VDD", "VPWR"))
    apply(r, lambda c: c.kind == "port" and c.detail.startswith("Y "), "select all related")
    apply(r, lambda c: "→ OUT" in c.detail)
    aliases(ed, initial, {"Y": "OUT"})
    assert ed.project["pending"] and not ed.issues
    history(ed, before)
    try:
        ed.fresh()
    except ValueError as exc:
        assert "pending" in str(exc)
    else:
        raise AssertionError("Authorized edits while another rename was pending")
    before = state(ed)
    apply(r)
    aliases(ed, initial, {"Y": "OUT", "VDD": "VPWR"})
    history(ed, before)
    assert ed.project == schematic.read(path) and not ed.issues and not ed.base.flightlines()
    assert [taps.identity(i) for i in ed.top.each_inst() if taps.identity(i)] == [("cont_n", "VPWR")]
    for ext in ("gds", "oas"):
        dock.save(root / ("renamed." + ext))
    print("Complete alias groups, rejected subset, managed tap, partial review and Undo/Redo PASS", flush=True)


def reopen(root, ext):
    path = root / ("renamed." + ext)
    cv = window.load_layout(str(path), 1)
    settle()
    dock.buttons["Attach"].click()
    settle()
    ed = dock.require()
    assert ed.top == cv.cell and ed.project == schematic.load(streams.sidecar(path), ed.top)
    assert ed.project == schematic.read(ed.project["source"])
    assert not ed.issues and not ed.base.flightlines()
    if root.name == "paired":
        supply = "VDD"
        check_inverter(ed.project, supply, "MM8")
        paired_attributes(ed, "M8", "OUT")
    else:
        supply = "VPWR"
        check_inverter(ed.project, supply)
        assert [(a.label, a.net) for a in ed.base.witnesses] == [("cont_n", "VPWR")]
    assert set(ed.base._groups) == {"OUT", supply, "A", "GND"}
    assert all(a.net in ed.base._groups for a in ed.base.anchors)
    revision = verify.revision(ed.top)
    job = verify.run(ed.top, ed.project, root / ext)
    run = Path(job["directory"])
    proof = audit.check(root, "eco-net." + ext, run, revision, sidecar=streams.sidecar(path))
    assert verify.revision(ed.top) == revision
    reference = (run / "reference.spice").read_text()
    assert reference == ed.project["spice"]
    assert reference.splitlines()[0] == f".subckt EcoInverter {supply} A OUT GND"
    proof.update(pid=os.getpid(), files={p.name: verify.digest(p) for p in (path, streams.sidecar(path))})
    (root / ext / "checked.json").write_text(json.dumps(proof, indent=2) + "\n")


def run():
    root = Path(tempfile.mkdtemp(prefix="eco-net-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
    print("Net ECO evidence", root, flush=True)

    def pair(root):
        paired(root / "paired")
        restarts(root / "paired")

    def renamed(root):
        write(root, inverter(root))
        restarts(root)

    def case(root):
        """The label follows a port that only changes case, whichever way it was written."""
        for name, text in (("generated", "Y"), ("drawn", "y")):
            folder = root / name
            folder.mkdir()
            source = inverter(folder)
            ed = dock.generate(source)
            dock.call(channels.place_and_route, dock)
            settle()
            label = own_label(ed, "Y")
            seed(ed, lambda: setattr(label, "text_string", text))
            assert not ed.issues, ed.issues
            before = state(ed)
            apply(review(source, ("Y", "y")))
            assert not ed.project.get("pending") and own_label(ed, "y").text_string == "y" and not ed.issues
            history(ed, before)

    for scene in shards.part((repeated_pair, pair, legacy, controls, pin_edit, metadata, hierarchy, renamed, case)):
        scene(root / "parallel" if scene is repeated_pair else root)


def restarts(root):
    rows = []
    before = {ext: {p.name: verify.digest(p) for p in (path, streams.sidecar(path))}
              for ext in ("gds", "oas") for path in [root / ("renamed." + ext)]}

    def restart(ext):
        home = root / ("home-" + ext)
        home.mkdir()
        env = dict(os.environ, KLAYOUT_HOME=str(home), PENGUIN_HOME=str(home), QT_QPA_PLATFORM="offscreen",
                   PENGUIN_ECO_NET=str(root), PENGUIN_ECO_EXT=ext)
        subprocess.run(["klayout", "-e", "-nc", "-z", "-rm", str(package / "start.py"),
                        "-r", str(Path(__file__).resolve())], check=True, timeout=240, env=env)

    def judge(_, ext):
        path, hashes = root / ("renamed." + ext), before[ext]
        proof = json.loads((root / ext / "checked.json").read_text())
        assert proof["pid"] != os.getpid() and proof["files"] == hashes
        report = audit.one((root / ext).glob("verification-*"))
        row = audit.check(root, "eco-net." + ext, report, proof["layout_sha256"], sidecar=streams.sidecar(path))
        assert all(proof[k] == v for k, v in row.items())
        rows.append(proof)

    together.in_order(restart, [("gds",), ("oas",)], judge)
    assert rows[0]["pid"] != rows[1]["pid"]
    (root / "eco-net-results.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    window.resize(1520, 1000)
    window.show()
    settle()
    if "PENGUIN_ECO_NET" in os.environ:
        reopen(Path(os.environ["PENGUIN_ECO_NET"]), os.environ["PENGUIN_ECO_EXT"])
    else:
        run()
