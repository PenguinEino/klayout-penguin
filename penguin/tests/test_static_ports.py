# SPDX-License-Identifier: GPL-3.0-or-later
"""Irregular port bindings on an untagged current mirror, with real decks."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import eco, manual, schematic as sch, static_ports, streams, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples
import static_link


dock = ui.panel
assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
B, P, T = pya.Box, pya.Point, pya.Trans


def shapes(top, layer=sch._M1):
    return top.shapes(top.layout().find_layer(*layer))


def labels(top):
    return {s.text_string: s for s in shapes(top, sch._PIN).each() if s.is_text()}


def make(source, path):
    ed = dock.generate(source)
    channels.place_and_route(dock)
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    top = layout.cell(ed.top.name)
    project = ed.project
    poses = {uid: str(i.cplx_trans) for uid, i in sch._instances(top, project).items()}
    metal = shapes(top)
    ports = sch._ports(top, project)
    # Shape three different pads below the stems. GND is exactly on the
    # seam of two abutting boxes below all channel-routing metal.
    for uid, label in ports.items():
        next(s for s in metal.each() if s.property(sch._ID) == uid).delete()
        x, y = label.text.trans.disp.x, label.text.trans.disp.y
        assert y == 0 and layout.dbu == .001
        if label.text_string == "REF":
            metal.insert(pya.Polygon([P(x-3000, -3000), P(x-3000, -1000), P(x-1500, -1000),
                                      P(x-1500, 1500), P(x+1500, 1500), P(x+1500, -3000)]))
            label.transform(T(-200, -200))
        elif label.text_string == "OUT":
            metal.insert(pya.Path([P(x, -2500), P(x, 1500)], 3000))
        else:
            metal.insert(B(x-1500, -2500, x, 1500))
            metal.insert(B(x, -2500, x+1500, 1500))
            label.transform(T(0, -1400))
            sample = pya.Region(B(x-1, -1401, x+1, -1399))
            assert not any((sample - pya.Region(s.polygon)).is_empty() for s in metal.each())
    master = next(top.each_inst()).cell
    master.flatten(False)
    master.name = "MirrorUnit"
    for cell in (top, master):
        cell.clear_properties()
        for inst in list(cell.each_inst()):
            inst.clear_properties()
        for li in layout.layer_indices():
            for shape in list(cell.shapes(li).each()):
                shape.clear_properties()
    top.write(str(path))
    return project, poses


def state(ed, properties=True):
    def props(obj):
        return sorted(obj.properties().items()) if properties else []
    return sorted((c.name, props(c),
                   sorted((str(i.cell_inst), props(i)) for i in c.each_inst()),
                   sorted((li, str(s).split(" props=")[0], props(s))
                          for li in ed.top.layout().layer_indices() for s in c.shapes(li).each()))
                  for c in ed.top.layout().each_cell())


def fails(reason, fn, *args):
    try:
        fn(*args)
    except ValueError as exc:
        assert reason in str(exc), (reason, exc)
    else:
        raise AssertionError("Expected refusal for " + reason)


def invalid(raw, project):
    for case, reason in (("duplicate", "exact top-level"), ("manual", "found 0"),
                         ("marker", "property 127"), ("edge", "inside"), ("hole", "inside"),
                         ("child", "inside"), ("ambiguous", "centered")):
        layout = pya.Layout()
        layout.read(str(raw))
        top = layout.top_cell()
        ref = labels(top)["REF"]
        p = ref.text.trans.disp.to_p()
        if case == "duplicate":
            extra = shapes(top, sch._PIN).insert(ref.text.transformed(T(100, 0)))
            fails(reason, static_ports.ports, top, project)
            extra.set_property(manual.MANUAL, manual.PREFIX + "REF")
            assert len(static_ports.ports(top, project)) == 3
            extra.set_property(static_ports.LANDING, "invalid")
            fails("Conflicting", static_ports.ports, top, project)
            continue
        if case == "manual":
            ref.set_property(manual.MANUAL, manual.PREFIX + "REF")
        elif case == "marker":
            ref.set_property(static_ports.LANDING, "external")
        elif case == "edge":
            ref.transform(T(1700, 0))
        elif case == "hole":
            # Move to metal clear of all other instances and all routing.
            ref.transform(T(0, -20000))
            hole = B(p, p).moved(0, -20000)
            cut = pya.Region(hole.enlarged(4000)) - pya.Region(hole.enlarged(1000))
            shapes(top).insert(cut)
        elif case == "child":
            inst = next(top.each_inst())
            inst.trans = T(-200000, 0)
            point = inst.trans * next(shapes(inst.cell).each()).bbox().center()
            assert not any(shapes(top).each_touching(B(point, point)))
            ref.transform(T(point - p))
        else:
            for _ in range(2):
                shapes(top).insert(B(p, p).enlarged(1500))
        fails(reason, static_ports.ports, top, project)


def deck(top, project, output, expected):
    r = verify.run(top, project, output)
    print(output.name, r["directory"], r["drc_count"], r["lvs_match"])
    assert r["drc_count"] == 0 and r["lvs_match"] is expected


def attach(path):
    cv = dock.window.load_layout(str(path), 1)
    dock.buttons["Attach"].click()
    ed = dock.require()
    assert ed.top == cv.cell, dock.status.text
    return ed


def bind(raw, source, poses, swap=False):
    ed = attach(raw)
    initial, geometry = state(ed), state(ed, False)
    d = static_link.Review(ed, source)
    assert len(d.ports) == 3 and all(pad is None for _, pad in d.ports.values())
    d.pair(poses)
    reason = d.bind()
    assert "Confirm" in reason and not ed.project and state(ed) == initial, reason
    if swap:
        reason = d.bind(ports=True)
        assert "Short" in reason and "OUT" in reason and "REF" in reason, reason
        assert not ed.project and state(ed) == initial and not ed.view.is_transacting()
        return ed
    # Change an actual pad outline during review, keeping the same labels.
    ed.view.transaction("Extend the reviewed port")
    x = labels(ed.top)["OUT"].text.trans.disp.x
    shapes(ed.top).insert(B(x-1500, -4500, x+1500, -2000))
    ed.view.commit()
    assert not ed.rejected and state(ed) != initial, ed.rejected
    edited = state(ed)
    reason = d.bind(ports=True)
    assert "Layout changed" in reason and not ed.project and state(ed) == edited, reason
    dock.window.cm_undo()
    dock.tick()
    assert state(ed) == initial
    d = static_link.Review(ed, source)
    d.pair(poses)
    reason = d.bind(ports=True)
    assert ed.project and not ed.issues, (reason, dock.status.text, ed.issues)
    assert set(ed.project["fixed_ports"]) == {"REF", "GND", "OUT"}
    assert all(not s.properties() for s in shapes(ed.top).each())
    for label in labels(ed.top).values():
        assert set(label.properties()) == {sch._ID, static_ports.LANDING}
    assert state(ed, False) == geometry
    linked = state(ed)
    dock.window.cm_undo()
    dock.tick()
    assert not ed.project and state(ed) == initial
    dock.window.cm_redo()
    dock.tick()
    assert ed.project and state(ed) == linked
    return ed


def edits(ed):
    linked = state(ed)
    for case, reason in (("slide", "fixed landing"), ("uid", "marker"),
                         ("identity", "identity"), ("manual", "Conflicting"), ("loss", "lost metal")):
        ed.view.transaction(case)
        ref = labels(ed.top)["REF"]
        if case == "slide":
            ref.transform(T(100, 0))
        elif case == "uid":
            ref.delete_property(sch._ID)
        elif case == "identity":
            ref.delete_property(static_ports.LANDING)
        elif case == "manual":
            ref.set_property(manual.MANUAL, manual.PREFIX + "REF")
        else:
            # Narrow the path on both sides while keeping its label supported.
            path = next(s for s in shapes(ed.top).each() if s.is_path())
            path.path_width = 2600
        ed.view.commit()
        assert reason in ed.rejected and state(ed) == linked, (case, ed.rejected)
        dock.tick()
    # Retessellation and route extensions keep the reviewed local mask.
    ed.view.transaction("Merge adjacent boxes and extend a port")
    m = shapes(ed.top)
    x = labels(ed.top)["GND"].text.trans.disp.x
    halves = [s for s in m.each() if s.bbox().bottom == -2500 and s.is_box() and s.bbox().width() == 1500]
    assert len(halves) == 2
    for s in halves:
        s.delete()
    m.insert(B(x-1500, -2500, x+1500, 1500))
    x = labels(ed.top)["OUT"].text.trans.disp.x
    m.insert(B(x-1500, -4500, x+1500, -2000))
    ed.view.commit()
    assert not ed.rejected and state(ed) != linked, ed.rejected
    dock.tick()
    assert not ed.issues
    dock.window.cm_undo()
    dock.tick()
    assert state(ed) == linked


def correspondence(folder, ed):
    pins = sch.anchors(ed.top, ed.project)
    for ext in ("gds", "oas"):
        path = folder / ("linked." + ext)
        dock.save(path)
        ed = attach(path)
        assert ed.project and not ed.issues and sch.anchors(ed.top, ed.project) == pins
        original = json.loads(streams.sidecar(path).read_text())
        # A matching, untouched sidecar cannot authorize a damaged stream.
        clone = pya.Layout()
        clone.read(str(path))
        top = clone.top_cell()
        ref = labels(top)["REF"]
        ref.transform(T(100, 0))
        fails("fixed landing", sch.load, streams.sidecar(path), top)
        ref.transform(T(-100, 0))
        line = next(s for s in shapes(top).each() if s.is_path())
        line.delete()
        fails("lost metal", sch.load, streams.sidecar(path), top)
        for case, reason in (("remove", "marker"), ("empty", "correspondence"),
                             ("point", "identity"), ("shape", "identity"),
                             ("unknown", "invalid fixed landing"), ("schema", "invalid fixed landing")):
            changed = deepcopy(original)
            record = changed["fixed_ports"]["REF"]
            if case == "remove":
                del changed["fixed_ports"]
            elif case == "empty":
                changed["fixed_ports"] = {}
            elif case == "point":
                # Still a legal location on the same conductor.
                record["point"][0] -= 100
                record["footprint"] = str(pya.Polygon(B(-1000, -900, 500, 500)))
            elif case == "shape":
                record["footprint"] = str(pya.Polygon(B(-1000, -900, 500, 500)))
            elif case == "unknown":
                record["layer"] = "M2"
            else:
                record["point"] = [1.5, 0]
            bad = folder / "tampered.json"
            bad.write_text(json.dumps(changed))
            fails(reason, sch.load, bad, ed.top)
    return ed


def rename(ed, source):
    text = source.read_text()
    before = state(ed)
    pins = sch.anchors(ed.top, ed.project)
    records = deepcopy(ed.project["fixed_ports"])
    source.write_text(text.replace("name=p1 lab=REF", "name=p11 lab=REF"))
    incoming = sch.read(source)
    aliases = {(ed.top.name, "p1"): "p11"}
    changes = eco.diff(ed.project, incoming, aliases)
    dock.update(incoming, [c.id for c in changes], aliases)
    assert labels(ed.top)["REF"].property(sch._ID) == sch._uid("p11", "port")
    after = state(ed)
    assert after != before and ed.project["fixed_ports"] == records
    assert sch.anchors(ed.top, ed.project) == pins
    dock.window.cm_undo()
    dock.tick()
    assert state(ed) == before and ed.project["fixed_ports"] == records
    dock.window.cm_redo()
    dock.tick()
    assert state(ed) == after and ed.project["fixed_ports"] == records


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    source = Path(examples.make(tmp)["mirror"])
    raw = folder / "raw.gds"
    output = Path(os.environ.get("PENGUIN_RESULTS", folder)) / "static-ports"
    project, poses = make(source, raw)
    original = raw.read_bytes()
    invalid(raw, project)
    ed = bind(raw, source, poses)
    edits(ed)
    ed = correspondence(folder, ed)
    deck(ed.top, ed.project, output / "legal", True)
    swapped = folder / "swapped.gds"
    clone = pya.Layout()
    clone.read(str(raw))
    ports = labels(clone.top_cell())
    ports["REF"].text_string, ports["OUT"].text_string = "OUT", "REF"
    clone.top_cell().write(str(swapped))
    wrong = bind(swapped, source, poses, swap=True)
    deck(wrong.top, project, output / "swapped", False)
    assert raw.read_bytes() == original
    rename(attach(folder / "linked.oas"), source)

print("Reviewed existing port landings, native edits, ECO, reopened streams and swapped control PASS")
