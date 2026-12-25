# SPDX-License-Identifier: GPL-3.0-or-later
"""Recover a hand-trimmed fixed master with all prior bindings stripped."""
import json
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import eco, editor, schematic as sch, streams, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
import private_copy
import static_link

dock = ui.panel
UID = "pg1:M1:0"
LEAF = "ImportedLeaf"
P, B, R = pya.Point, pya.Box, pya.Region


def shapes(cell, layer="M1"):
    return cell.shapes(cell.layout().find_layer(*editor.LAYERS[layer]))


def state(ed):
    ly = ed.top.layout()
    return sorted((cell.name, sorted(cell.properties().items()),
                   sorted((str(i.cell_inst), sorted(i.properties().items())) for i in cell.each_inst()),
                   sorted((li, str(s), sorted(s.properties().items()))
                          for li in ly.layer_indices() for s in cell.shapes(li).each()))
                  for cell in ly.each_cell())


def fixture(source, directory):
    ed = dock.generate(source)
    channels.place_and_route(dock)
    private_copy.make(ed, UID)
    local = sch._instances(ed.top, ed.project)[UID].cell
    before = R(shapes(local))
    ed.view.transaction("Bevel the drain and extend one source finger")
    metal = shapes(local)
    drain = next(s for s in metal.each() if s.bbox().contains(P()))
    b = drain.box
    drain.delete()
    metal.insert(pya.Polygon([P(b.left, b.bottom+100), P(b.left, b.top), P(b.right, b.top),
                              P(b.right, b.bottom), P(b.left+100, b.bottom)]))
    metal.insert(B(3100, -4800, 4900, 0))
    ed.view.commit()
    assert not ed.rejected and not ed.issues, (ed.rejected, ed.issues)
    edited = R(shapes(local)).merged()
    assert (before - edited).area() == 5000 and not (edited - before).is_empty()
    original = directory / "original.gds"
    dock.save(original)

    ly = pya.Layout()
    ly.read(str(original))
    top = ly.top_cell()
    project = sch.load(streams.sidecar(original), top)
    pins = sch.anchors(top, project)
    for uid, inst in sch._instances(top, project).items():
        leaf = inst.cell
        leaf.flatten(False)
        leaf.name = LEAF if uid == UID else "OtherLeaf"
        inst.clear_properties()
        leaf.clear_properties()
    top.clear_properties()
    for cell in (top, ly.cell(LEAF), ly.cell("OtherLeaf")):
        for li in ly.layer_indices():
            for s in list(cell.shapes(li).each()):
                s.clear_properties()
    for ext in ("gds", "oas"):
        top.write(str(directory / ("raw." + ext)))
    return pins, edited


def attach(path):
    cv = dock.window.load_layout(str(path), 1)
    dock.buttons["Attach"].click()
    ed = dock.require()
    assert ed.top == cv.cell, dock.status.text
    return ed


def review(raw, source):
    ed = attach(raw)
    assert ed.project is None and all(not i.properties() for i in ed.top.each_inst())
    return ed, paired(ed, source)


def paired(ed, source, swap=False):
    d = static_link.Review(ed, source)
    d.pair({uid: next(pose for name, pose in d.keys if (name == LEAF) == ((uid == UID) != swap))
            for uid, _, _ in d.rows})
    return d


def unchanged(ed, d, reason, **approved):
    before = state(ed)
    refusal = d.bind(**approved)
    assert reason in refusal, (reason, refusal)
    assert not ed.project and state(ed) == before and not ed.view.is_transacting()
    assert ed.projects == {None: None}


def positive(directory, source, ext, pins, edited):
    raw = directory / ("raw." + ext)
    ed, d = review(raw, source)
    before = state(ed)
    unchanged(ed, d, "Review modified M1")
    unchanged(ed, d, LEAF)
    # An approval covers only the pairs that it was given for.
    approval, d = d.approval, paired(ed, source, swap=True)
    d.approval = approval
    unchanged(ed, d, "Review modified M1", metal=True)
    unchanged(ed, d, "Short", metal=True)
    d = paired(ed, source)
    unchanged(ed, d, "Review modified M1")
    reason = d.bind(metal=True)
    assert ed.project and set(ed.project["fixed_metal"]) == {UID}, reason
    digest = ed.project["fixed_metal"][UID]
    assert not ed.issues and sch.anchors(ed.top, ed.project) == pins
    assert (R(shapes(ed.top.layout().cell(LEAF))) ^ edited).is_empty()
    linked = state(ed)
    dock.window.cm_undo()
    dock.tick()
    assert not ed.project and state(ed) == before
    dock.window.cm_redo()
    dock.tick()
    assert ed.project and state(ed) == linked

    path = directory / ("linked." + ext)
    dock.save(path)
    ed = attach(path)
    assert ed.project["fixed_metal"] == {UID: digest}
    assert sch.anchors(ed.top, ed.project) == pins
    leaf = ed.top.layout().cell(LEAF)
    assert (R(shapes(leaf)) ^ edited).is_empty()
    # Even another electrically valid stub length needs new approval.
    linked = state(ed)
    ed.view.transaction("Change approved metal")
    shapes(leaf).insert(B(3100, -5000, 4900, 0))
    ed.view.commit()
    assert "metal changed" in ed.rejected and state(ed) == linked, ed.rejected
    dock.tick()
    sidecar = streams.sidecar(path)
    missing = json.loads(sidecar.read_text())
    del missing["fixed_metal"]
    stripped = directory / "stripped.json"
    stripped.write_text(json.dumps(missing))
    detached = pya.Layout()
    detached.read(str(path))
    for binding in (stripped, sidecar):
        if binding == sidecar:
            shapes(detached.cell(LEAF)).insert(B(3100, -5000, 4900, 0))
        try:
            sch.load(binding, detached.top_cell())
        except ValueError as exc:
            assert "metal changed" in str(exc), exc
        else:
            raise AssertionError("Accepted an unapproved drawing")
    if ext == "oas":
        result = verify.run(ed.top, ed.project, Path(os.environ.get("PENGUIN_RESULTS", directory)) / "static-drawing")
        print("Hand-edited mirror", result["directory"], result["drc_count"], result["lvs_match"])
        assert not result["drc_count"] and result["lvs_match"]
        text = source.read_text()
        source.write_text(text.replace("6.8u", "8.0u", 1))
        updated = sch.read(source)
        try:
            ed.update(updated, [c.id for c in eco.diff(ed.project, updated)])
        except ValueError as exc:
            assert "fixed layout" in str(exc) and state(ed) == linked
        else:
            raise AssertionError("Regenerated the imported cell")
        source.write_text(text.replace("name=M1 ", "name=M8 "))
        updated = sch.read(source)
        aliases = {(ed.top.name, "M1"): "M8"}
        dock.update(updated, [c.id for c in eco.diff(ed.project, updated, aliases)], aliases)
        assert ed.project["fixed_metal"] == {"pg1:M8:0": digest}
        assert (R(shapes(leaf)) ^ edited).is_empty()
        source.write_text(text)


def combined(directory, source, pins, edited):
    # Keep the device bevel and stub. Independently bevel a top-level pad.
    ly = pya.Layout()
    ly.read(str(directory / "raw.gds"))
    top = ly.top_cell()
    pin = next(pt for net, _, pt, label, _ in pins if label == "port.REF")
    metal = shapes(top)
    pad = next(s for s in metal.each() if s.is_box() and s.box.center() == pin)
    b = pad.box
    pad.delete()
    metal.insert(pya.Polygon([P(b.left, b.bottom+100), P(b.left, b.top), P(b.right, b.top),
                              P(b.right, b.bottom), P(b.left+100, b.bottom)]))
    expected = R(metal).merged()
    path = directory / "both.gds"
    top.write(str(path))
    ed, d = review(path, source)
    assert {label.text_string for label, pad in d.ports.values() if pad is None} == {"REF"}
    unchanged(ed, d, "Review modified M1")
    unchanged(ed, d, "nonstandard port", metal=True)
    unchanged(ed, d, "Review modified M1", ports=True)
    reason = d.bind(metal=True, ports=True)
    assert ed.project and not ed.issues, (reason, ed.issues)
    path = directory / "both-linked.oas"
    dock.save(path)
    ed = attach(path)
    assert set(ed.project["fixed_metal"]) == {UID} and set(ed.project["fixed_ports"]) == {"REF"}
    assert sch.anchors(ed.top, ed.project) == pins
    assert (R(shapes(ed.top)) ^ expected).is_empty()
    assert (R(shapes(ed.top.layout().cell(LEAF))) ^ edited).is_empty()
    result = verify.run(ed.top, ed.project, Path(os.environ.get("PENGUIN_RESULTS", directory)) / "static-combined")
    print("Hand-edited mirror and port", result["directory"], result["drc_count"], result["lvs_match"])
    assert not result["drc_count"] and result["lvs_match"]


def negative(directory, source):
    for case, reason in (("active", "exactly match"), ("contact", "exactly match"),
                         ("bridge", "island"), ("extra", "island"), ("partial", "CO cut"),
                         ("landing", "landing"), ("misleading", "correspondence")):
        ly = pya.Layout()
        ly.read(str(directory / "raw.gds"))
        cell = ly.cell(LEAF)
        metal = shapes(cell)
        if case == "active":
            shapes(cell, "AN").clear()
        elif case == "contact":
            next(shapes(cell, "CO").each()).delete()
        elif case == "extra":
            metal.insert(B(9000, 0, 11000, 2000))
        elif case in ("bridge", "misleading"):
            # The second variant restores the original island count with
            # unrelated metal. All nominal landing points remain occupied.
            metal.insert(B(-4000, -900, 0, 900))
            if case == "misleading":
                metal.insert(B(9000, 0, 11000, 2000))
        else:
            hole = B(-100, -100, 100, 100) if case == "landing" else B(300, -400, 600, 400)
            remaining = R(metal) - R(hole)
            metal.clear()
            metal.insert(remaining)
        path = directory / (case + ".gds")
        ly.top_cell().write(str(path))
        ed, d = review(path, source)
        unchanged(ed, d, reason)


with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    source = Path(examples.make(tmp)["mirror"])
    pins, edited = fixture(source, directory)
    negative(directory, source)
    combined(directory, source, pins, edited)
    for extension in ("gds", "oas"):
        positive(directory, source, extension, pins, edited)
print("Static drawing · explicit approval, cuts, islands, identity, undo, ECO, GDS/OAS and strict signoff PASS")
