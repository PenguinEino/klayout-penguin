# SPDX-License-Identifier: GPL-3.0-or-later
"""An inverter wired to four pads of an official TR-1um frame, with its schematic."""
import os
from pathlib import Path

import pya

PDK = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech"
NAME = "tr_1um_inverter"
# From the pins of the inverter to the M1 fingers of the pads P6, P7, VSS and VDD.
WIRES = {"A": ((-50, -30), (-50, -34), (-700, -34), (-700, -600), (-925, -600)),
         "Y": ((-43.6, -30), (-43.6, -40), (-600, -40), (-600, -925)),
         "GND": ((-37.2, -30), (-37.2, -46), (-170, -46), (-170, -925)),
         "VDD": ((-30.8, -30), (-30.8, -36), (170, -36), (170, 925))}
# The pads of the digital frame have their pin beside the pins of the driver.
DIGITAL = dict(WIRES, A=((-50, -30), (-50, -34), (-700, -34), (-700, -530), (-925, -530)),
               Y=((-43.6, -30), (-43.6, -40), (-530, -40), (-530, -925)))
PADS = {"A": "P6", "Y": "P7", "GND": "VSS", "VDD": "VDD"}
_kept = []  # A cell does not keep its layout alive.


def _library(path):
    layout = pya.Layout()
    layout.read(str(path))
    return layout


FRAMES = _library(PDK / "klayout/libraries/TR-1um_frame_25x25.gds")
INVERTER = _library(Path(__file__).resolve().parent / "inverter.gds")


def layout(name=NAME, frame="OSS_FRAME", cut=(), labels=None, inverter="INV_X1", bare=()):
    """cut leaves a gap in the wires of these ports. bare ones only have the last piece at the pad.
    labels renames the ports."""
    result = pya.Layout()
    _kept.append(result)
    result.dbu = .001
    top = result.create_cell(name)
    for source, cell, called, where in ((FRAMES, frame, frame, pya.Trans()),
                                        (INVERTER, "INV_X1", inverter, pya.Trans(-50000, -30000))):
        copy = result.create_cell(called)
        copy.copy_tree(source.cell(cell))
        top.insert(pya.CellInstArray(copy.cell_index(), where))
    metal, pins = result.layer(13, 0), result.layer(48, 0)
    for port, points in (DIGITAL if frame == "OSS_FRAME_GIO" else WIRES).items():
        path = pya.DPath([pya.DPoint(*p) for p in (points[-2:] if port in bare else points)], 3, 1.5, 1.5)
        wire = pya.Region(path.to_itype(result.dbu).polygon())
        if port in cut:
            x, y = points[2]
            y += 100 if points[3][1] > y else -100
            wire -= pya.Region(pya.DBox(x - 5, y - 5, x + 5, y + 5).to_itype(result.dbu))
        top.shapes(metal).insert(wire)
        at = pya.DPoint(*points[-1])
        top.shapes(pins).insert(pya.DText((labels or {}).get(port, port), at.x, at.y))
    return result, top


def global_inverter(folder, name="INV_G", hidden=("VDD",), kept=()):
    """INV_X1 under another name. Its hidden supplies are .GLOBAL nets without a pin, the kept ones have both."""
    source = PDK / "xschem/TR-1um_5_stdcell"
    sheet = (source / "INV_X1.sch").read_text(encoding="utf-8")
    for net, pin, place in (("VDD", "p4", "100 -270 3 0"), ("GND", "p3", "100 -50 1 0")):
        line = f"C {{devices/iopin.sym}} {place} {{name={pin} lab={net}}}"
        assert sheet.count(line) == 1
        label = f"C {{devices/{net.lower()}.sym}} {place[:-3]}0 0 {{name=g{pin} lab={net}}}"
        if net in hidden or net in kept:
            sheet = sheet.replace(line, label if net in hidden else line + "\n" + label)
    (folder / f"{name}.sch").write_text(sheet, encoding="utf-8")
    symbol = (source / "INV_X1.sym").read_text(encoding="utf-8").splitlines(keepends=True)
    (folder / f"{name}.sym").write_text(
        "".join(line for line in symbol if not any("name=" + net in line for net in hidden)), encoding="utf-8")


def schematic(path, pads=None, frame="OSS_FRAME", extra=(), inverter="INV_X1"):
    """The top sheet as a user draws it: the symbol of the frame and the circuit, joined by labels."""
    if inverter == "INV_G":
        global_inverter(Path(path).parent)
    pads = dict(PADS, **(pads or {}))
    lines = ["v {xschem version=3.4.7 file_version=1.2}\n"] + [k + " {}\n" for k in "GKVSE"]
    count = 0

    def terminal(symbol, x, y, net):
        nonlocal count
        count += 1
        lines.append(f"C {{devices/{symbol}.sym}} {x} {y} 0 0 {{name=p{count} lab={net}}}\n")

    lines.append(f"C {{{frame}.sym}} 0 0 0 0 {{name=x1}}\n")
    sides = {name: (x, y) for x, names in ((-60, ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "VSS")),
                                           (60, ("VDD", "P15", "P14", "P13", "P12", "P11", "P10", "P9")))
             for name, y in zip(names, range(-70, 80, 20))}
    for port, pad in pads.items():
        terminal("ipin" if port == "A" else "opin" if port == "Y" else "iopin", *sides[pad], port)
    lines.append(f"C {{{inverter}.sym}} 400 0 0 0 {{name=x2}}\n")
    for net, x, y in (("VDD", 430, -40), ("A", 380, 0), ("Y", 500, 0), ("GND", 430, 40)):
        terminal("lab_pin", x, y, net)
    lines.extend(extra)
    Path(path).write_text("".join(lines), encoding="utf-8")
    return path
