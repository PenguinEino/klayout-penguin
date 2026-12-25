# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed masters of older versions on untagged, transformed, shared static leaves."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import eco, editor, manual, probe, schematic as sch, static_bind, streams, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
import static_link

dock = ui.panel


def untagged(source, path, labeled=False):
    ed = dock.generate(source)
    channels.place_and_route(dock)
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    top = layout.cell(ed.top.name)
    # Rotate, reflect and translate the entire routed design. Capture the
    # ground truth before deleting every property and the generated names.
    top.transform(pya.Trans(1, True, -60000, 120000))
    pins = sch.anchors(top, ed.project)
    poses = {uid: str(inst.cplx_trans) for uid, inst in sch._instances(top, ed.project).items()}
    assert len(poses) == 2 and len({i.cell_index for i in top.each_inst()}) == 1
    master = next(top.each_inst()).cell
    master.flatten(False)
    master.name = "ExternalMaster"
    if labeled:
        labels = master.shapes(layout.layer(*sch._PIN))
        points = sch.process.points(ed.project["devices"][0], layout.dbu)
        for pin, point in points.items():
            labels.insert(pya.Text(pin.split("[")[0], pya.Trans(point - pya.Point())))
    else:
        # The deck reads this label as OUT, and so does the correspondence.
        next(s for s in top.shapes(layout.layer(*sch._PIN)).each() if s.is_text() and s.text_string == "OUT").text_string = "out"
    for cell in (top, master):
        cell.clear_properties()
        for inst in list(cell.each_inst()):
            inst.clear_properties()
        for li in layout.layer_indices():
            for shape in list(cell.shapes(li).each()):
                shape.clear_properties()
    top.write(str(path))
    return pins, poses


def state(ed, properties=True):
    layout = ed.top.layout()
    def props(obj):
        return sorted(obj.properties().items()) if properties else []
    return sorted((cell.name, props(cell),
                   sorted((str(i.cell_inst), props(i)) for i in cell.each_inst()),
                   sorted((li, str(s).split(" props=")[0], props(s))
                          for li in layout.layer_indices() for s in cell.shapes(li).each()))
                  for cell in layout.each_cell())


def attach(path):
    cv = dock.window.load_layout(str(path), 1)
    dock.buttons["Attach"].click()
    ed = dock.require()
    assert ed.top == cv.cell, dock.status.text
    return ed


def review(path, source):
    ed = attach(path)
    assert ed.project is None
    return ed, static_link.Review(ed, source)


def reject(ed, d, reason):
    before, project = state(ed), ed.project
    refusal = d.bind()
    assert reason in refusal, (reason, refusal)
    assert state(ed) == before and ed.project == project and not ed.view.is_transacting()
    return refusal


def check_labels(ed, pins, labeled):
    expected = sorted((pin.split(".")[1].split("[")[0], net, str(point))
                      for net, _, point, pin, _ in pins if not pin.startswith("port.")) if labeled else []
    actual = sorted((a.label[6:], a.net, str(a.point)) for a in editor.anchors(ed.top, ed.project)
                    if a.label.startswith("label."))
    assert actual == expected, (actual, expected)


def exercise(folder, source, raw, pins, poses, labeled):
    original = raw.read_bytes()
    ed, d = review(raw, source)
    initial, geometry = state(ed), state(ed, False)
    assert "REF" in {label.text_string for label, _ in d.ports.values()}
    reject(ed, d, "Pair every")
    d.mapping = dict.fromkeys(poses, d.keys[0])
    reject(ed, d, "exactly once")
    d.pair(poses, swap=True)
    # Both assignments have the right dimensions, terminal count and master.
    # Detect the swapped D terminals electrically, after staging the tags.
    refusal = reject(ed, d, "Short")
    assert "REF" in refusal and "OUT" in refusal, refusal
    assert ed.top.property(editor.REVISION) is None
    d = static_link.Review(ed, source)
    d.pair(poses)
    text = source.read_text()
    source.write_text(text + "\n")
    reject(ed, d, "Schematic changed")
    source.write_text(text)
    ed.view.transaction("Edit during review")
    metal = ed.top.shapes(ed.top.layout().find_layer(*sch._M1))
    pad = next(s.box for s in metal.each() if s.is_box())
    metal.insert(pad.enlarged(-100))
    ed.view.commit()
    assert not ed.rejected and state(ed) != initial
    reject(ed, d, "Layout changed")
    dock.window.cm_undo()
    dock.tick()
    assert state(ed) == initial
    d = static_link.Review(ed, source)
    d.pair(poses)
    class Veto(pya.EditorCheck):
        def validate(self, description):
            return False

    veto = Veto()
    veto.watch(ed.top.layout())
    try:
        reject(ed, d, "rejected")
        assert ed.projects == {None: None} and state(ed) == initial
    finally:
        veto.detach()
    d = static_link.Review(ed, source)
    d.pair(poses)
    reason = d.bind()
    assert ed.project and not ed.issues and not dock.report, (reason, dock.status.text, ed.issues)
    assert state(ed, False) == geometry and sch.anchors(ed.top, ed.project) == pins
    check_labels(ed, pins, labeled)
    linked = state(ed)
    if labeled:
        # The approved local D on each occurrence is not a top-level net.
        point = pya.Point(-300000, 300000)
        for mode in editor.MODES:
            ed.mode = mode
            ed.view.transaction("Paste top-level D and isolated pad")
            ed.top.shapes(ed.top.layout().layer(*sch._M1)).insert(pya.Box(point, point).enlarged(3000))
            ed.top.shapes(ed.top.layout().layer(*sch._PIN)).insert(pya.Text("D", pya.Trans(point - pya.Point())))
            ed.view.commit()
            assert ed.guard.vetoed and "D is not a schematic net" in ed.rejected, ed.rejected
            assert state(ed) == linked
            check_labels(ed, pins, labeled)
            dock.tick()
        ed.mode = "Enforce"
    dock.call(probe.choose, dock, ["M2.D", "M2.G"])
    dock.pins.search.text = "M2.D"
    dock.pins.items.currentRow = 0
    dock.pins.button.click()
    assert dock.net.currentText == "OUT" and len(dock.focus) == 1
    dock.pins.dialog.hide()
    ed.bridge = sch.Bridge(ed.project)
    dock.report = {"drc_count": 0, "lvs_match": True, "port_error": ""}  # Stale.
    dock.window.cm_undo()
    dock.tick()
    assert not ed.project and not ed.bridge and not dock.report and state(ed) == initial
    dock.window.cm_redo()
    dock.tick()
    assert ed.project and state(ed) == linked and sch.anchors(ed.top, ed.project) == pins

    check_labels(ed, pins, labeled)
    # Native property-only damage must roll back even when conductors match.
    ed.view.transaction("Break fixed correspondence")
    next(ed.top.each_inst()).delete_property(static_bind.FIXED)
    ed.view.commit()
    assert "fixed master" in ed.rejected and state(ed) == linked, ed.rejected
    dock.tick()
    for layer in (sch._PIN, sch._M1):
        ed.view.transaction("Move only one half of a port")
        shapes = ed.top.shapes(ed.top.layout().find_layer(*layer))
        next(s for s in shapes.each() if s.property(sch._ID)).transform(pya.Trans(100, 0))
        ed.view.commit()
        assert "centered" in ed.rejected and state(ed) == linked, ed.rejected
        dock.tick()
    for ext in ("gds", "oas"):
        path = folder / (raw.stem + "-linked." + ext)
        dock.save(path)
        assert streams.sidecar(path).exists() and raw.read_bytes() == original
        ed = attach(path)
        assert ed.project and sch.anchors(ed.top, ed.project) == pins
        check_labels(ed, pins, labeled)
        assert not ed.issues and set(ed.project["fixed_masters"].values()) == {"ExternalMaster"}
        output = Path(os.environ.get("PENGUIN_RESULTS", folder)) / "static-bind"
        result = verify.run(ed.top, ed.project, output)
        print("Existing mirror", path.name, result["directory"], result["drc_count"], result["lvs_match"])
        assert result["drc_count"] == 0 and result["lvs_match"]
    before = state(ed)
    for change, reason in ((text.replace("6.8u", "8.0u", 1), "fixed layout"),
                           (text.replace("name=p5 lab=REF", "name=p5 lab=OUT"), "Short")):
        source.write_text(change)
        incoming = sch.read(source)
        try:
            ed.update(incoming, [c.id for c in eco.diff(ed.project, incoming)])
        except ValueError as exc:
            assert reason in str(exc), exc
        else:
            raise AssertionError("Destructive or conflicting ECO accepted")
        assert state(ed) == before and ed.project["fixed_masters"]
    source.write_text(text.replace("name=M2 ", "name=M9 "))
    incoming = sch.read(source)
    aliases = {(ed.top.name, "M2"): "M9"}
    changes = eco.diff(ed.project, incoming, aliases)
    dock.update(incoming, [c.id for c in changes], aliases)
    assert ed.project["fixed_masters"]["pg1:M9:0"] == "ExternalMaster"
    assert sch.anchors(ed.top, ed.project) == [(n, l, p, label.replace("M2.", "M9."), other) for n, l, p, label, other in pins]
    source.write_text(text)


def conflicts(folder, source, raw, poses, pins):
    pts = {label: point for _, _, point, label, _ in pins}
    for case in ("bridge", "wrong-island", "parent-label", "manual"):
        layout = pya.Layout()
        layout.read(str(raw))
        top = layout.top_cell()
        leaf = next(top.each_inst()).cell
        if case == "bridge":
            # Join the two distinct drains with actual top metal.
            top.shapes(layout.layer(*sch._M1)).insert(pya.Path([pts["M1.D"], pts["M2.D"]], 2000))
        elif case == "manual":
            labels = leaf.shapes(layout.layer(*sch._PIN))
            drain = next(s for s in labels.each() if s.text_string == "D")
            drain.set_property(manual.MANUAL, manual.PREFIX + "D")
        elif case == "wrong-island":
            labels = leaf.shapes(layout.layer(*sch._PIN))
            gate = next(s.text.trans for s in labels.each() if s.text_string == "G")
            labels.insert(pya.Text("D", gate))
        else:
            top.shapes(layout.layer(*sch._PIN)).insert(pya.Text("D", pya.Trans(pts["M2.D"] - pya.Point())))
        path = folder / (case + ".gds")
        top.write(str(path))
        ed, d = review(path, source)
        d.pair(poses)
        if case == "manual":
            reject(ed, d, "conflicting binding")
            continue
        refusal = reject(ed, d, "Short")
        assert ("OUT" if case != "wrong-island" else "REF") in refusal, refusal
        assert ("REF" if case == "bridge" else "D") in refusal, refusal


def invalid(folder, source, raw, poses):
    for case, reason in (("missing", "Expected 2"), ("duplicate", "ambiguous"),
                         ("port", "exact top-level label"), ("cut", "exactly match"),
                         ("array", "static leaves"), ("loose", "Loose")):
        layout = pya.Layout()
        layout.read(str(raw))
        top = layout.top_cell()
        a, b = list(top.each_inst())
        if case == "missing":
            b.delete()
        elif case == "duplicate":
            b.trans = a.trans
        elif case == "port":
            labels = top.shapes(layout.find_layer(*sch._PIN))
            labels.insert(next(labels.each()).text.transformed(pya.Trans(100, 0)))
        elif case == "cut":
            next(a.cell.shapes(layout.find_layer(*editor.LAYERS["CO"])).each()).delete()
        elif case == "array":
            b.delete()
            top.insert(pya.CellInstArray(a.cell_index, pya.Trans(), pya.Vector(50000, 0), pya.Vector(), 2, 1))
        else:
            top.shapes(layout.find_layer(*editor.LAYERS["AN"])).insert(pya.Box(0, 0, 2000, 2000))
        path = folder / (case + (".gds" if case == "duplicate" else ".oas"))
        top.write(str(path))
        try:
            ed, d = review(path, source)
            assert case == "cut", case
            d.pair(poses)
            reject(ed, d, reason)
        except ValueError as exc:
            assert case != "cut" and reason in str(exc), (case, exc)
            ed = dock.require()
        assert not ed.project and not ed.view.is_transacting()


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    source = Path(examples.make(tmp)["mirror"])
    for labeled in (True, False):
        raw = folder / ("labeled.gds" if labeled else "untagged.gds")
        pins, poses = untagged(source, raw, labeled)
        if labeled:
            conflicts(folder, source, raw, poses, pins)
        exercise(folder, source, raw, pins, poses, labeled)
        if not labeled:
            invalid(folder, source, raw, poses)

print("Fixed masters · explicit shared master pairs, transforms, rollback, undo/redo, ECO, streams and signoff PASS")
