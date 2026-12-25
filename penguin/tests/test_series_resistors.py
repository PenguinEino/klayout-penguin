# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify combined resistors with routed TR-1um layouts and the official LVS deck."""
import os
from pathlib import Path
import sys
import tempfile

import pya
from penguin import schematic as sch, ui, verify
from penguin.physical import Physical

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package), str(package / "xschem")]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import audit
import examples
import shards
import together

checks, done = together.Verifications(), []
root = Path(tempfile.mkdtemp(prefix="series-resistors-", dir=os.environ["PENGUIN_RESULTS"]))
examples.make(root)


def routed(name, ports, resistors, inverters=()):
    sheet = examples._Sheet(dict.fromkeys(ports.split(), "iopin"))
    for i, (top, bottom, length) in enumerate(resistors):
        sheet.part("RS", 240 * i, f"R{i + 1}", f"model=F_RS w=4u l={length}u", top, bottom)
    for i, nets in enumerate(inverters):
        sheet.inverter(240 * len(resistors) + 420 * i, f"x{i + 1}", nets.split())
    ed = ui.panel.generate(sheet.write(root / f"{name}.sch"))
    channels.place_and_route(ui.panel)
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    return layout, ed.project


def check(case, layout, project, deck=True, error=""):
    top = layout.cell(project["cell"])
    revision = verify.revision(top)

    def judge(result):
        print(case, result["deck_lvs_match"], result["port_error"], flush=True)
        assert result["deck_lvs_match"] is deck, case
        assert result["lvs_match"] is (deck and not error) and error in result["port_error"], case
        if result["lvs_match"]:
            audit.check(root, case, Path(result["directory"]), revision)
        done.append(case)
    checks.run(top, project, root, judge)


def swapped(layout, project):
    """Exchange the IN and OUT pads together with their labels."""
    layout = layout.dup()
    ids = {sch._uid(p["name"], "port"): p["net"] for p in project["ports"]}
    first, second = (uid for uid, net in ids.items() if net in ("IN", "OUT"))
    other = {first: second, second: first}
    top = layout.cell(project["cell"])
    for index in layout.layer_indexes():
        for shape in list(top.shapes(index).each()):
            uid = other.get(shape.property(sch._ID))
            if uid:
                shape.set_property(sch._ID, uid)
                if shape.is_text():
                    shape.text_string = ids[uid]
    return layout


def tracks(layout, project, net):
    shapes = layout.cell(project["cell"]).shapes(layout.layer(20, 0))
    return [s for s in shapes.each() if "penguin:" + net in s.properties().values()]


def pieces(layout, project, net):
    top = layout.cell(project["cell"])
    return [s for i in layout.layer_indexes() for s in top.shapes(i).each()
            if "penguin:" + net in s.properties().values()]


def clusters(layout, project, middle="MID"):
    top = layout.cell(project["cell"])
    found = sch.anchors(top, project)
    state = Physical(top, found)
    return {label: state._cluster(layer, point) for net, layer, point, label, _ in found if net == middle}


def series():
    # Issue #200. The deck reports one 40 µm resistor between IN and OUT.
    layout, project = routed("Series", "IN OUT", [("IN", "MID", 20), ("MID", "OUT", 20)])
    check("series", layout, project)
    check("series, swapped pads", swapped(layout, project), project, error="external pin connections differ")
    cut = layout.dup()
    for shape in tracks(cut, project, "MID"):
        shape.delete()
    check("series, open middle", cut, project, deck=False)


def mixed():
    # With mixed directions the extracted order proves nothing. The GDS check must.
    layout, project = routed("Mixed", "IN OUT", [("IN", "MID", 20), ("OUT", "MID", 30)])
    check("mixed", layout, project)
    check("mixed, swapped pads", swapped(layout, project), project, error="SHORT")


def series_parallel():
    layout, project = routed("SeriesParallel", "IN OUT", [("IN", "A", 20), ("A", "OUT", 20), ("OUT", "IN", 40)])
    check("series parallel", layout, project)


def children():
    # The deck combines across a net that also reaches child pins, so it cannot see
    # the middle node shorted to a net between two children.
    layout, project = routed("Children", "IN OUT A Y VDD GND", [("IN", "MID", 20), ("MID", "OUT", 20)],
                             ["VDD A LINK GND", "VDD LINK Y GND"])
    check("children", layout, project)
    left = layout.cell(project["cell"]).bbox().left - 10000
    ends = [tracks(layout, project, net)[0].bbox() for net in ("MID", "LINK")]
    shapes = layout.cell(project["cell"]).shapes(layout.layer(20, 0))
    for box in ends:
        shapes.insert(pya.Box(left, box.bottom, box.right, box.top))
    shapes.insert(pya.Box(left, min(b.bottom for b in ends), left + 3400, max(b.top for b in ends)))
    check("children, middle shorted", layout, project, error="SHORT")


def divider():
    # Issue #204. The middle node of a divider drives a child input. The deck's
    # output has lost that connection, so it still matches when the node is open or
    # reaches the wrong child. Only the check of the submitted GDS can tell.
    layout, project = routed("Divider", "Y VDD GND", [("VDD", "MID", 20), ("MID", "GND", 20)], ["VDD MID Y GND"])
    check("divider", layout, project)

    opened = set()
    for index in range(len(pieces(layout, project, "MID"))):
        cut = layout.dup()
        pieces(cut, project, "MID")[index].delete()
        nodes = clusters(cut, project)
        first, second = nodes["R1.MINUS"], nodes["R2.PLUS"]
        side = "child" if first == second != nodes["x1/port.A"] else "resistor" if first != second else None
        if side and side not in opened:
            opened.add(side)
            # An open between the resistors stops the deck from combining them.
            # The extraction drops the port of a child cell that nothing drives.
            check(f"divider, {side} open", cut, project, deck=side == "child",
                  error="expected ports" if side == "child" else "")
    assert opened == {"child", "resistor"}, opened


def dividers():
    lengths = [("VDD", "M1", 20), ("M1", "GND", 20), ("VDD", "M2", 20), ("M2", "GND", 40)]
    pair = "Y1 Y2 VDD GND"
    layout, project = routed("Dividers", pair, lengths, ["VDD M1 Y1 GND", "VDD M2 Y2 GND"])
    check("two dividers", layout, project)
    # The other instance keeps the child's port, which leaves only the GDS check.
    for index in range(len(pieces(layout, project, "M1"))):
        cut = layout.dup()
        pieces(cut, project, "M1")[index].delete()
        nodes = clusters(cut, project, "M1")
        if nodes["R1.MINUS"] == nodes["R2.PLUS"] != nodes["x1/port.A"]:
            check("two dividers, child open", cut, project, error="OPEN")
            break
    else:
        raise AssertionError("No child branch to cut")
    crossed, _ = routed("Crossed", pair, lengths, ["VDD M2 Y1 GND", "VDD M1 Y2 GND"])
    crossed.cell("Crossed").name = project["cell"]
    check("two dividers, exchanged inputs", crossed, project, error="SHORT")
    bridge = layout.dup()
    top = bridge.cell(project["cell"])
    left = top.bbox().left - 10000
    ends = [tracks(bridge, project, net)[0].bbox() for net in ("M1", "M2")]
    for box in ends:
        top.shapes(bridge.layer(20, 0)).insert(pya.Box(left, box.bottom, box.right, box.top))
    top.shapes(bridge.layer(20, 0)).insert(
        pya.Box(left, min(b.bottom for b in ends), left + 3400, max(b.top for b in ends)))
    check("two dividers, middles shorted", bridge, project, deck=False)


def nested_divider():
    # The same divider inside a child, whose own middle node is out of the parent's sight.
    symbol = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell/INV_X1.sym"
    (root / "Attenuator.sym").write_bytes(symbol.read_bytes())
    sheet = examples._Sheet({"VDD": "iopin", "A": "ipin", "Y": "opin", "GND": "iopin"})
    sheet.part("RS", 0, "R1", "model=F_RS w=4u l=20u", "A", "MID")
    sheet.part("RS", 240, "R2", "model=F_RS w=4u l=20u", "MID", "GND")
    sheet.inverter(480, "x1", ["VDD", "MID", "Y", "GND"])
    sheet.write(root / "Attenuator.sch")
    sheet = examples._Sheet({"VDD": "iopin", "IN": "ipin", "OUT": "opin", "GND": "iopin"})
    sheet.inverter(0, "x1", ["VDD", "IN", "OUT", "GND"])
    source = Path(sheet.write(root / "Nested.sch"))
    source.write_text(source.read_text().replace("INV_X1.sym", "Attenuator.sym"))
    ed = ui.panel.generate(str(source))
    channels.place_and_route(ui.panel)
    layout = pya.Layout()
    layout.assign(ed.top.layout())
    check("nested divider", layout, ed.project)
    inner = dict(cell="Attenuator")
    for index in range(len(pieces(layout, inner, "MID"))):
        cut = layout.dup()
        pieces(cut, inner, "MID")[index].delete()
        child = ed.project["blocks"][0]["project"]
        nodes = clusters(cut, child)
        if nodes["R1.MINUS"] == nodes["R2.PLUS"] != nodes["x1/port.A"]:
            check("nested divider, child open", cut, ed.project, error="expected ports")
            break
    else:
        raise AssertionError("No child branch to cut")


# Each with the number of its checks.
SCENES = {series: 3, mixed: 2, series_parallel: 1, children: 2, divider: 3, dividers: 4, nested_divider: 2}
assert sum(SCENES.values()) == 17
for scene in shards.part(SCENES):
    done.clear()
    scene()
    checks.finish()
    assert len(done) == SCENES[scene], done
