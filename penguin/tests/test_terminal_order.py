# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise terminal order with routed TR-1um layouts and official strict LVS."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import schematic as sch, schematic_spice as spice, signoff, static_bind, ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package), str(package / "xschem"), str(package / "tests")]
import channels
import audit
import examples
import shards
from static_mos_fixture import hand_mos
import together

root = Path(tempfile.mkdtemp(prefix="terminal-order-", dir=os.environ["PENGUIN_RESULTS"]))
sources = examples.make(root)
checks, done, started = together.Verifications(), [], 0


def routed(source):
    ed = ui.panel.generate(source)
    channels.place_and_route(ui.panel)
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    return layout, ed.project


def rows(text, cell):
    return sorted(tuple(spice.split(row)[0][1:]) for row in spice._circuits(text)[cell][2])


def check(case, layout, project, expected=None, then=None):
    """then(extracted) runs after the case has passed. The layout may change as soon as this returns."""
    global started
    started += 1
    cell = project["cell"]
    revision = verify.revision(layout.cell(cell))

    def judge(result):
        run = Path(result["directory"])
        extracted = (run / "layout.extracted").read_text()
        actual = rows(extracted, cell)
        print(case, actual, result["port_error"], flush=True)
        assert actual == (expected or rows(project["spice"], cell)), case
        audit.check(root, case, run, revision)
        if then:
            then(extracted)
        done.append(case)
    checks.run(layout.cell(cell), project, root, judge)


def reject(project, extracted):
    try:
        signoff.compare(project, sch.process.SPICE_TERMINALS, project["spice"], extracted)
    except ValueError as exc:
        assert "external pin" in str(exc) or "expected ports" in str(exc), exc
    else:
        raise AssertionError(extracted)


def unbound(top, project, extracted):
    """Without the reviewed binding the order proves nothing (#410). The submitted GDS has to reject it."""
    assert signoff.compare(project, sch.process.SPICE_TERMINALS, project["spice"], extracted) == []
    gds = root / "unbound.gds"
    verify.write_snapshot(top, gds)
    try:
        verify._check_terminals(gds, project, [])
    except ValueError as exc:
        assert "missing fixed master correspondence" in str(exc), exc
    else:
        raise AssertionError("Hand-drawn devices accepted without a binding")


def reviewed(extracted, layout, project, fixed, points):
    unbound(layout.cell(project["cell"]), project, extracted)
    # Reversing only one reviewed instance cannot change the other device.
    for uid in points:
        reject(dict(fixed, fixed_terminals={**fixed["fixed_terminals"], uid: False}), extracted)
    for wrong in ("Y A GND GND", "A GND Y GND", "GND A Y VDD"):
        reject(fixed, extracted.replace("GND A Y GND", wrong))


# Fail-closed contract on reversed_static_order: only MOS m=1 with nf in 1..3.
for bad in (
    {"model": "NMOS", "nf": 0, "m": 1},
    {"model": "NMOS", "nf": 4, "m": 1},
    {"model": "PMOS", "nf": True, "m": 1},
    {"model": "NMOS", "nf": 1, "m": 2},
    {"model": "PMOS", "nf": 2, "m": True},
    {"model": "F_RR", "nf": 1, "m": 1},
    {"model": "F_RS", "nf": 1, "m": 1},
    {"model": "F_CSIO", "nf": 1, "m": 1},
    {"model": "DN", "nf": 1, "m": 1},
    {"model": "DP", "nf": 1, "m": 1},
    {"model": "NMOSE", "nf": 1, "m": 1},
    {"model": "UNKNOWN", "nf": 1, "m": 1},
):
    try:
        sch.process.reversed_static_order(bad)
    except ValueError as exc:
        assert "Unsupported reversed static terminal assignment" in str(exc), (bad, exc)
    else:
        raise AssertionError(f"Accepted unsupported reversed order: {bad}")
for nf in (1, 2, 3):
    for model in ("NMOS", "PMOS"):
        assert sch.process.reversed_static_order({"model": model, "nf": nf, "m": 1}) == ("S", "G", "D", "BG")


def reviewed_reverse():
    """Mirror the geometry in local coordinates, compensating at the placement.

    The routed top stays identical. The left diffusion in each master is now D.
    """
    source = Path(sources["inv"])
    small = root / "StaticInv.sch"
    small.write_text(source.read_text().replace("10.2u", "3.4u"))
    layout, project = routed(str(small))
    top = layout.cell(project["cell"])
    instances = sch._instances(top, project)
    for uid, device, _ in sch._devices(project):
        inst = instances[uid]
        leaf = hand_mos(layout, device["model"])
        leaf.transform(pya.Trans.M90)
        inst.cell_index = leaf.cell_index()
        inst.trans = inst.trans * pya.Trans.M90
        static_bind.assign(inst, uid)
    modified, points = static_bind._modified(project, instances, instances)
    assert points.keys() == instances.keys()
    fixed = dict(project, fixed_masters={uid: inst.cell.name for uid, inst in instances.items()},
                 fixed_metal=modified, fixed_terminals={uid: True for uid in points})


    check("reviewed reverse", layout, fixed,
          [("GND", "A", "Y", "GND", "NMOS"), ("VDD", "A", "Y", "VDD", "PMOS")],
          # The layout is held here, because the names outside move on to the next one.
          lambda extracted: reviewed(extracted, layout, project, fixed, points))

    # Correct SPICE cannot authorize a stale source/drain binding in the GDS.
    gds = root / "stale.gds"
    verify.write_snapshot(top, gds)
    try:
        verify._check_terminals(gds, dict(fixed, fixed_terminals=dict.fromkeys(points, False)), [])
    except ValueError as exc:
        assert "Fixed terminal metal changed" in str(exc), exc
    else:
        raise AssertionError("Stale static terminal binding accepted")


for scene in shards.part((reviewed_reverse,)):
    scene()

# Multi-finger legal reverse=True (nf=2: D,S,D[1]; nf=3: D,S,D[1],S[1]).
for nf in shards.part((2, 3)):
    w = f"{3.4 * nf:g}u"
    route_sheet = examples._Sheet(dict(A="iopin", Y="iopin", VDD="iopin", GND="iopin"))
    route_sheet.nmos(0, 0, "M2", "GND", "A", "Y", width=w, fingers=nf)
    route_sheet.lines.append(f"C {{MP.sym}} 260 0 0 0 {{name=M7 model=PMOS w={w} l=1u nf={nf} m=1 spiceprefix=X}}\n")
    route_sheet._terminal(260, 0, "A")
    route_sheet._terminal(300, -30, "VDD")
    route_sheet._terminal(300, 30, "Y")
    route_sheet._terminal(300, 0, "VDD")
    route_sch = route_sheet.write(root / f"RevRoute{nf}.sch")

    ref_sheet = examples._Sheet(dict(A="iopin", Y="iopin", VDD="iopin", GND="iopin"))
    ref_sheet.nmos(0, 0, "M2", "Y", "A", "GND", width=w, fingers=nf)
    ref_sheet.lines.append(f"C {{MP.sym}} 260 0 0 0 {{name=M7 model=PMOS w={w} l=1u nf={nf} m=1 spiceprefix=X}}\n")
    ref_sheet._terminal(260, 0, "A")
    ref_sheet._terminal(300, -30, "Y")
    ref_sheet._terminal(300, 30, "VDD")
    ref_sheet._terminal(300, 0, "VDD")
    ref_proj = sch.read(ref_sheet.write(root / f"RevRef{nf}.sch"))

    nf_layout, route_proj = routed(route_sch)
    nf_top = nf_layout.cell(route_proj["cell"])
    nf_top.name = ref_proj["cell"]
    route_insts = sch._instances(nf_top, route_proj)
    by_name = {d["name"]: uid for uid, d, _ in sch._devices(ref_proj)}
    nf_instances = {}
    for r_uid, r_dev, _ in sch._devices(route_proj):
        uid = by_name[r_dev["name"]]
        inst = route_insts[r_uid]
        inst.cell_index = hand_mos(nf_layout, r_dev["model"], nf=nf).cell_index()
        inst.clear_properties()
        static_bind.assign(inst, uid)
        nf_instances[uid] = inst
    port_map = {sch._uid(p["name"], "port"): sch._uid(next(q["name"] for q in ref_proj["ports"] if q["net"] == p["net"]), "port")
                for p in route_proj["ports"]}
    for li in nf_layout.layer_indices():
        for shape in list(nf_top.shapes(li).each()):
            old_id = shape.property(sch._ID)
            if old_id in port_map:
                shape.set_property(sch._ID, port_map[old_id])
    # Ref sheet uses MP.sym (D=Y, S=VDD) and MN.sym (D=Y, S=GND); Route sheet swaps both D/S.
    # For nf=2 and nf=3, TR-1um extracts leftmost diffusion (D) as S: (S, G, D, BG).
    nf_mod, nf_pts = static_bind._modified(ref_proj, nf_instances, nf_instances)
    nf_fixed = dict(ref_proj, fixed_masters={uid: inst.cell.name for uid, inst in nf_instances.items()},
                    fixed_metal=nf_mod, fixed_terminals={uid: True for uid in nf_pts})
    # Parallel m>1 cannot be reversed even when fixed_terminals marks uid=True.
    m2_uid = next(uid for uid, d, _ in sch._devices(ref_proj) if d["name"] == "M2")
    m2_uid1 = sch._uid("M2", 1)
    m2_fixed = dict(nf_fixed,
                    devices=[dict(d, m=2) if d["name"] == "M2" else d for d in ref_proj["devices"]],
                    fixed_masters={**nf_fixed["fixed_masters"], m2_uid1: nf_fixed["fixed_masters"][m2_uid]},
                    spice="\n".join(line.replace("m=1", "m=2") if line.startswith("MM2 ") else line
                                    for line in ref_proj["spice"].splitlines()) + "\n")

    def reviewed_row(extracted, layout=nf_layout, project=ref_proj, fixed=nf_fixed, points=nf_pts, parallel=m2_fixed):
        reviewed(extracted, layout, project, fixed, points)
        reject(parallel, extracted)

    check(f"reviewed reverse nf={nf}", nf_layout, nf_fixed,
          [("GND", "A", "Y", "GND", "NMOS"), ("Y", "A", "VDD", "VDD", "PMOS")], reviewed_row)
    nf_gds = root / f"stale_nf{nf}.gds"
    verify.write_snapshot(nf_top, nf_gds)
    try:
        verify._check_terminals(nf_gds, dict(nf_fixed, fixed_terminals=dict.fromkeys(nf_pts, False)), [])
    except ValueError as exc:
        assert "Fixed terminal metal changed" in str(exc), exc
    else:
        raise AssertionError(f"Stale static nf={nf} terminal binding accepted")

sheet = examples._Sheet(dict(A="iopin", B="iopin", VDD="iopin"))
sheet.part("RR", 0, "R1", "model=F_RR w=4u l=13u", "A", "B", "VDD")
sources["rr"] = sheet.write(root / "DiffRes.sch")
for key in shards.part(("inv", "mirror", "passive", "rr")):
    layout, project = routed(sources[key])
    normal = []
    check(key, layout, project, then=normal.append)
    layout.cell(project["cell"]).transform(pya.Trans.M90)
    check(key + " M90", layout, project)
    if key not in ("passive", "rr"):
        continue
    checks.finish()
    normal, = normal
    if key == "passive":
        reject(project, normal.replace("OUT VDD GND F_CSIO", "VDD OUT GND F_CSIO"))
        reject(project, normal.replace("IN OUT F_RS", "OUT IN F_RS"))
        reject(project, normal.replace("GND OUT DN", "OUT GND DN"))
    if key == "rr":
        reject(project, normal.replace("A B VDD F_RR", "B A VDD F_RR"))
        reject(project, normal.replace("A B VDD F_RR", "A VDD B F_RR"))
        reject(project, normal.replace("DiffRes A B VDD", "DiffRes A VDD"))


def reverse_assignments():
    """Reverse electrical assignments independently of mirroring the placement."""
    sheet = examples._Sheet(dict(IN="iopin", OUT="iopin", VDD="iopin", GND="iopin"))
    sheet.part("RS", 0, "R1", "model=F_RS w=4u l=20u", "OUT", "IN")
    sheet.part("CSIO", 240, "C1", "model=F_CSIO x=28.5u y=28.5u", "VDD", "OUT", "GND")
    layout, project = routed(sheet.write(root / "Reversed.sch"))
    check("reverse RS and CSIO", layout, project,
          [("OUT", "IN", "F_RS"), ("VDD", "OUT", "GND", "F_CSIO")])
    top = layout.cell(project["cell"])
    # A label swap must not become legal by reversing a symmetric resistor.
    labels = {label.text_string: label for label in sch._ports(top, project).values()}
    labels["OUT"].text_string = "VDD"
    labels["VDD"].text_string = "OUT"
    checks.finish()
    result = verify.run(top, project, root)
    print("swapped external ports", result["directory"], result["deck_lvs_match"], flush=True)
    assert result["drc_count"] == 0 and not result["lvs_match"]


for scene in shards.part((reverse_assignments,)):
    scene()
checks.finish()
assert len(done) == started, done
