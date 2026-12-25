# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared-definition private net ECO via Update and two fresh stream signoffs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import pya
from penguin import editor, manual, schematic, streams, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package), str(package / "xschem"), str(package / "tests")]
import channels
import draw
import examples
import audit
import shards
import together
from test_eco_net import review as rename_port
from test_eco_net import P, B, aliases, apply, dock, history, seed, settle, state, window


def fixture(root, mirror=False):
    # Pair and Twin have identical interfaces, layouts and local MID spelling,
    # but only Pair is updated. MID is also the connection from x1 to x2.
    paths = examples.make(root)
    lib = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
    for name in ("Pair", "Twin"):
        (root / (name + ".sym")).write_bytes((lib / "INV_X1.sym").read_bytes())
        (root / (name + ".sch")).write_bytes(Path(paths["hierarchy"]).read_bytes())
    sheet = examples._Sheet({"A": "ipin", "Y": "opin", "VDD": "iopin", "GND": "iopin"})
    sheet.inverter(0, "x1", ["VDD", "A", "MID", "GND"])
    sheet.inverter(400, "x2", ["VDD", "MID", "NEXT", "GND"], 2)
    sheet.inverter(800, "x3", ["VDD", "NEXT", "Y", "GND"])
    source = Path(sheet.write(root / "Parent.sch"))
    text = source.read_text().replace("INV_X1.sym", "./Pair.sym", 2).replace("INV_X1.sym", "./Twin.sym")
    if mirror:
        text = text.replace("400 0 2 0", "400 0 2 1")
        for x in (370, 420, 300):
            text = text.replace(f"sym}} {x} ", f"sym}} {800-x} ")
    source.write_text(text)
    ed = dock.generate(source)
    dock.call(channels.place_and_route, dock)
    settle()
    assert not ed.issues and not ed.base.flightlines(), dock.status.text
    inst = schematic._instances(ed.top, ed.project)
    assert inst["pg1:x1:block"].cell == inst["pg1:x2:block"].cell
    pose = inst["pg1:x2:block"].trans
    assert pose.is_mirror() == mirror and pose.angle == (0 if mirror else 2), pose
    return ed, root / "Pair.sch"


def review(child, new="RENAMED"):
    if new:
        child.write_text(child.read_text().replace("lab=MID}", "lab=" + new + "}"))
    dock.buttons["Update"].click()
    r = dock.eco
    assert r.dialog.isVisible() and r.changes, dock.status.text
    return r


def check(ed, output='Y'):
    assert ed.project == schematic.read(ed.project["source"])
    assert not ed.issues and not ed.base.flightlines(), ed.issues
    assert set(ed.base._groups) == {"A", "Y", "VDD", "GND", "NEXT", "MID",
                                    "x1/RENAMED", "x2/RENAMED", "x3/MID"}
    schematic.validate_reference(ed.project)
    text = ed.project["spice"]
    assert ".subckt Parent VDD A GND Y\nx1 VDD A MID GND Pair\nx2 VDD MID NEXT GND Pair\n" in text
    for name, net in (("Pair", "RENAMED"), ("Twin", "MID")):
        port = output if name == "Pair" else "Y"
        assert (f".subckt {name} VDD A {port} GND\nx1 VDD A {net} GND INV_X1\n"
                f"x2 VDD {net} {port} GND INV_X1\n.ends") in text


def assert_tags(ed, name, expected):
    sub = ed.top.layout().cell(name)
    assert {editor.tag(s, editor.NET) for _, shapes in editor.layers(sub, editor.LAYERS)
            for s in shapes.each() if editor.tag(s, editor.NET)} >= set(expected)


def boundary(root):
    ed, child = fixture(root / "boundary")
    # Root M1 overlapping the child's internal landing exposes it as an extra
    # extracted pin even though the conductor union is exactly the same.
    for name in ("x1", "x2"):
        p, = (a.point for a in ed.base.anchors if a.label == name + "/x1/port.Y")
        pts = [p + pya.Vector(dx, 0) for dx in (-500, 500)]
        draw.wire(ed, name + "/MID", "M1", pts, 1800)
    assert_tags(ed, "Parent", {"x1/MID", "x2/MID"})
    before, initial = state(ed), ed.base
    apply(review(child))
    aliases(ed, initial, {"x1/MID": "x1/RENAMED", "x2/MID": "x2/RENAMED"})
    history(ed, before)
    assert_tags(ed, "Parent", {"x1/RENAMED", "x2/RENAMED"})
    check(ed)
    path = root / "boundary" / "overlap.gds"
    dock.save(path)
    window.close_current_view()
    settle()
    window.load_layout(str(path), 1)
    settle()
    dock.buttons["Attach"].click()
    settle()
    ed = dock.require()
    check(ed)
    assert_tags(ed, "Parent", {"x1/RENAMED", "x2/RENAMED"})
    job = verify.run(ed.top, ed.project, root / "boundary")
    assert job["drc_count"] == 0 and job["deck_lvs_match"] is True
    assert job["lvs_match"] is False and job["port_error"].startswith("Pair: expected ports ")
    assert "$" in job["port_error"] and "extracted" in job["port_error"]
    print("child-eco.boundary DRC=0 deck match, added formal blocked PASS", job["port_error"], flush=True)


def switch(cell):
    dock.scope.currentText = cell
    dock.buttons["Edit cell"].click()
    settle()
    ed = dock.require()
    assert ed.top.name == cell
    return ed


def metadata(root):
    parent, child = fixture(root / "metadata", True)
    ed = switch("Pair")
    q = P(80000, 250000)
    layer = ed.top.shapes(ed.top.layout().layer(*editor.LAYERS["M1"]))
    labels = ed.top.shapes(ed.top.layout().layer(*editor.LABELS["M1"]))
    top_m1 = parent.top.shapes(parent.top.layout().layer(*editor.LAYERS["M1"]))

    def imported():
        # A shared master can already contain a Bind assignment. New
        # assignments from this design are made at the top occurrence.
        layer.insert(B(75000, 245000, 85000, 255000))
        label = labels.insert(pya.Text("MID", pya.Trans(q.x, q.y)))
        label.set_property(manual.MANUAL, manual.PREFIX + "MID")
        top_m1.insert(B(75000, 425000, 85000, 435000))

    seed(switch("Parent"), imported)
    draw.bind(parent, "M1", P(80000, 430000), "x2/MID")
    ed = switch("Pair")
    draw.wire(ed, "MID", "M1", [q, q + pya.Vector(15000, 0)], 1800)
    draw.box(ed, "MID", "M1", P(110000, 245000), P(130000, 265000))
    buried = B(115000, 250000, 121000, 256000)
    seed(switch("Parent"), lambda: layer.insert(buried))
    parent = switch("Parent")
    draw.box(parent, "x1/MID", "M1", P(130000, 420000), P(170000, 450000))
    before, initial = state(parent), parent.base
    source = Path(parent.project["source"])
    source.write_text(source.read_text().replace("lab=NEXT}", "lab=NEXT2}"))
    r = review(child)
    apply(r, lambda c: c.cell == "Pair")
    assert parent.project["pending"]
    aliases(parent, initial, {"x1/MID": "x1/RENAMED", "x2/MID": "x2/RENAMED"})
    history(parent, before)
    apply(r)
    aliases(parent, initial, {"x1/MID": "x1/RENAMED", "x2/MID": "x2/RENAMED", "NEXT": "NEXT2"})
    assert parent.project == schematic.read(source)
    for ext in ("gds", "oas"):
        path = root / ("metadata." + ext)
        dock.save(path)
        ly = pya.Layout()
        ly.read(str(path))
        project = schematic.load(streams.sidecar(path), ly.top_cell())
        assert project == parent.project
        state_after = editor.snapshot(ly.top_cell(), project)
        assert state_after.probe("M1", P(80000, 430000)) == {"x2/RENAMED"}
        assert state_after.probe("M1", P(140000, 430000)) == {"x1/RENAMED"}
        spec = schematic.child_project(project, "Pair")
        sub = ly.cell("Pair")
        local = editor.snapshot(sub, spec)
        assert [s.text_string for _, shapes in editor.layers(sub, editor.LABELS)
                for s in shapes.each() if manual.is_manual(s)] == ["RENAMED"]
        assert local.probe("M1", buried.center()) == {"RENAMED"}
        for name in ("x1", "x2"):
            inst = schematic._instances(ly.top_cell(), project)["pg1:" + name + ":block"]
            assert state_after.probe("M1", inst.trans * q) == {name + "/RENAMED"}
    print("Mirrored child label, wire, buried metal, pending and reload PASS", flush=True)


def controls(root):
    ed, child = fixture(root / "controls")
    original = child.read_text()
    # Join MID to an existing formal or split off just the x2.A pin.
    for pattern in ("lab=MID}", "name=p6 lab=MID}"):
        child.write_text(original.replace(pattern, pattern.replace("MID", "A")))
        r = review(child, new=None)
        apply(r, error="Short:")
        r.dialog.reject()
        child.write_text(original)
    # A local alias cannot shadow a projected child name after the edit.
    source = Path(ed.project["source"])
    parent_source = source.read_text()
    source.write_text(parent_source.replace("lab=NEXT}", "lab=x2/RENAMED}"))
    child.write_text(original.replace("lab=MID}", "lab=RENAMED}"))
    before = state(ed)
    dock.buttons["Update"].click()
    settle()
    assert "ambiguous hierarchical net" in dock.status.text, dock.status.text
    assert state(ed) == before
    child.write_text(original)
    source.write_text(parent_source)
    r = review(child)
    child.write_text(original)
    apply(r, error="Reload")
    r.dialog.reject()

    ly = ed.top.layout()
    pair = ly.cell("Pair")
    other = ly.create_cell("Other")
    extra = pya.CellInstArray(pair.cell_index(), pya.Trans(1250000, 0))
    far = pya.Trans(1250000, 250000)

    def label(cell, name):
        cell.shapes(ly.layer(*editor.LABELS["M2"])).insert(pya.Text(name, far))

    for add, error in ((lambda: other.insert(extra), "shared outside"),
                       (lambda: ed.top.insert(extra), "unlinked use"),
                       (lambda: label(ed.top, "x2/RENAMED"), "already in use"),
                       (lambda: label(pair, "RENAMED"), "already in use"),
                       (lambda: label(pair, "MID"), "external label")):
        seed(ed, add)
        r = review(child)
        apply(r, error=error)
        r.dialog.reject()
        child.write_text(original)
        window.cm_undo()
        settle()
        assert not ed.issues, ed.issues
    # An unrelated master with an extra user need not prevent this rename.
    seed(ed, lambda: other.insert(pya.CellInstArray(ly.cell("Twin").cell_index(), far)))
    initial = ed.base
    apply(review(child, "bus/ONE"))
    aliases(ed, initial, {"x1/MID": "x1/bus/ONE", "x2/MID": "x2/bus/ONE"})
    print("Split, join, stale review, unlinked/external use, collision, legal slash and untouched Twin PASS", flush=True)


def select_port(r):
    preview, = [r.items.item(i).text for i, c in enumerate(r.changes) if c.kind == "port"]
    for part in ("Pair / Y → OUT", "tagged wires", "labels",
                 "x1 ", "x2 ", "keep Parent/MID", "keep Parent/NEXT"):
        assert part in preview, preview
    assert "x3 " not in preview
    r.related.click()
    selected = [c for i, c in enumerate(r.changes) if r.items.item(i).isSelected()]
    assert sorted(c.kind for c in selected) == ["formal", "formal", "pin", "port"]
    return preview


def port_controls(root):
    ed, child = fixture(root / "ports", True)
    source = Path(ed.project["source"])
    original = source.read_text()
    symbol = child.with_suffix(".sym")
    schematic_bytes, symbol_bytes = child.read_bytes(), symbol.read_bytes()
    source.write_text(original.replace("p3 lab=MID}", "p3 lab=NEXT}").replace("p7 lab=NEXT}", "p7 lab=MID}"))
    r = rename_port(child, ("Y", "OUT"))
    apply(r, error="rewire")
    r.dialog.reject()
    source.write_text(original)
    r = review(child, None)
    apply(r, lambda c: c.cell == "Pair", "select all related")
    apply(r, lambda c: c.kind == "formal", "select all related")
    child.write_text(child.read_text() + "\n")
    apply(r, error="Reload")
    r.dialog.reject()
    ly = ed.top.layout()
    pair = ly.cell("Pair")
    extra = pya.CellInstArray(pair.cell_index(), pya.Trans(1250000, 0))
    labels = pair.shapes(ly.layer(*editor.LABELS["M1"]))
    other = ly.create_cell("Other")
    for add, error in ((lambda: other.insert(extra), "shared outside"),
                       (lambda: ed.top.insert(extra), "unlinked use"),
                       (lambda: labels.insert(pya.Text("OUT", pya.Trans(0, 250000))), "already in use")):
        seed(ed, add)
        r = review(child, None)
        apply(r, error=error)
        r.dialog.reject()
        window.cm_undo()
        settle()
    # A stale layout invalidates the preview even when the project is unchanged.
    r = review(child, None)
    seed(ed, lambda: labels.insert(pya.Text("OUT", pya.Trans(0, 250000))))
    apply(r, error="Layout changed")
    r.dialog.reject()
    window.cm_undo()
    settle()
    # An independent private rename stays pending. Verify local metadata
    # and both mirrored occurrences without changing the parent actuals.
    child.write_bytes(schematic_bytes)
    symbol.write_bytes(symbol_bytes)
    def imported():
        pair.shapes(ly.layer(*editor.LAYERS["M1"])).insert(B(75000, 245000, 85000, 255000))
        label = labels.insert(pya.Text("Y", pya.Trans(80000, 250000)))
        label.set_property(manual.MANUAL, manual.PREFIX + "Y")

    seed(ed, imported)
    local = switch("Pair")
    draw.box(local, "Y", "M1", P(110000, 245000), P(130000, 265000))
    ed = switch("Parent")
    before, initial = state(ed), ed.base
    child.write_text(child.read_text().replace("lab=MID}", "lab=LATER}"))
    r = rename_port(child, ("Y", "OUT"))
    preview = select_port(r)
    assert "2 labels" in preview, preview
    r.button.click()
    settle()
    assert ed.project.get("pending") and len(r.changes) == 2, r.hint.text
    assert [s.text_string for s in labels.each(pya.Shapes.STexts) if manual.is_manual(s)] == ["OUT"]
    aliases(ed, initial, {})
    history(ed, before)
    r.dialog.reject()
    print("Mirrored port group, deferred private net, rewire, stale and unlinked controls PASS", flush=True)


def write(root):
    ed, child = fixture(root)
    before, initial = state(ed), ed.base
    r = review(child)
    assert len(r.changes) == 2 and all(c.cell == "Pair" for c in r.changes)
    apply(r, lambda c: c.name == "x1", "select all related")
    apply(r)
    history(ed, before)
    aliases(ed, initial, {"x1/MID": "x1/RENAMED", "x2/MID": "x2/RENAMED"})
    check(ed)
    before, initial = state(ed), ed.base
    r = rename_port(child, ("Y", "OUT"))
    print(select_port(r), flush=True)
    r.button.click()
    settle()
    assert not r.dialog.isVisible(), r.hint.text
    history(ed, before)
    aliases(ed, initial, {})
    check(ed, "OUT")
    assert state(ed)[0]["Twin"] == before[0]["Twin"]
    assert state(ed)[0]["Parent"][1:] == before[0]["Parent"][1:]
    for ext in ("gds", "oas"):
        dock.save(root / ("parent." + ext))
    print("Shared private MID, parent MID, Twin and partial selection, Undo and Redo PASS", flush=True)


def reopen(root, ext):
    path = root / ("parent." + ext)
    cv = window.load_layout(str(path), 1)
    settle()
    dock.buttons["Attach"].click()
    settle()
    ed = dock.require()
    assert ed.top == cv.cell and ed.project == schematic.load(streams.sidecar(path), ed.top)
    check(ed, "OUT")
    revision = verify.revision(ed.top)
    job = verify.run(ed.top, ed.project, root / ext)
    run = Path(job["directory"])
    proof = audit.check(root, "child-eco." + ext, run, revision, sidecar=streams.sidecar(path))
    assert verify.revision(ed.top) == revision and (run / "reference.spice").read_text() == ed.project["spice"]
    proof.update(pid=os.getpid(), files={p.name: verify.digest(p) for p in (path, streams.sidecar(path))})
    (root / ext / "checked.json").write_text(json.dumps(proof, indent=2) + "\n")


def run():
    root = Path(tempfile.mkdtemp(prefix="child-eco-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
    print("Shared ECO evidence", root, flush=True)
    for scene in shards.part((port_controls, controls, metadata, boundary, restarts)):
        scene(root)


def restarts(root):
    write(root)
    rows = []
    before = {ext: {p.name: verify.digest(p) for p in (path, streams.sidecar(path))}
              for ext in ("gds", "oas") for path in [root / ("parent." + ext)]}

    def restart(ext):
        home = root / ("home-" + ext)
        home.mkdir()
        env = dict(os.environ, KLAYOUT_HOME=str(home), PENGUIN_HOME=str(home), QT_QPA_PLATFORM="offscreen",
                   PENGUIN_CHILD_ECO=str(root), PENGUIN_ECO_EXT=ext)
        subprocess.run(["klayout", "-e", "-nc", "-z", "-rm", str(package / "start.py"),
                        "-r", str(Path(__file__).resolve())], check=True, timeout=240, env=env)

    def judge(_, ext):
        path, hashes = root / ("parent." + ext), before[ext]
        proof = json.loads((root / ext / "checked.json").read_text())
        assert proof["pid"] != os.getpid() and proof["files"] == hashes
        report = audit.one((root / ext).glob("verification-*"))
        row = audit.check(root, "child-eco." + ext, report, proof["layout_sha256"], sidecar=streams.sidecar(path))
        assert all(proof[k] == v for k, v in row.items())
        rows.append(proof)

    together.in_order(restart, [("gds",), ("oas",)], judge)
    assert rows[0]["pid"] != rows[1]["pid"]
    (root / "child-eco-results.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    window.resize(1520, 1000)
    window.show()
    settle()
    if "PENGUIN_CHILD_ECO" in os.environ:
        reopen(Path(os.environ["PENGUIN_CHILD_ECO"]), os.environ["PENGUIN_ECO_EXT"])
    else:
        run()
