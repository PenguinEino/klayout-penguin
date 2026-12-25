# SPDX-License-Identifier: GPL-3.0-or-later
"""Create editable Xschem examples in a fresh directory in the TR-1um shell."""
import os
from pathlib import Path
import shutil


_HEADER = """v {xschem version=3.4.7 file_version=1.2}
G {}
K {}
V {}
S {}
E {}
"""


class _Sheet:
    def __init__(self, ports):
        self.lines = [_HEADER]
        self.ports = dict(ports)
        self.number = 0

    def _terminal(self, x, y, name):
        self.number += 1
        symbol = self.ports.pop(name, "lab_pin")
        self.lines.append(f"C {{devices/{symbol}.sym}} {x} {y} 0 0 {{name=p{self.number} lab={name}}}\n")

    def nmos(self, x, y, name, drain, gate, source, *, width="3.4u", fingers=1):
        self.lines.append(f"C {{MN.sym}} {x} {y} 0 0 {{name={name} model=NMOS w={width} "
                          f"l=1u nf={fingers} m=1 spiceprefix=X}}\n")
        self._terminal(x, y, gate)
        self._terminal(x + 40, y - 30, drain)
        self._terminal(x + 40, y + 30, source)
        self._terminal(x + 40, y, "GND")

    def pmos(self, x, y, name, drain, gate, source, *, width):
        self.lines.append(f"C {{MP.sym}} {x} {y} 0 0 {{name={name} model=PMOS w={width} l=1u nf=1 m=1 spiceprefix=X}}\n")
        self._terminal(x, y, gate)
        self._terminal(x + 40, y + 30, drain)
        self._terminal(x + 40, y - 30, source)
        self._terminal(x + 40, y, "VDD")

    def part(self, symbol, x, name, params, top, bottom, other=None):
        self.lines.append(f"C {{{symbol}.sym}} {x} 0 0 0 {{name={name} {params} m=1}}\n")
        self._terminal(x, 0, top)
        self._terminal(x, 60, bottom)
        if other:
            self._terminal(x + (-20 if symbol == "CSIO" else 20), 30, other)

    def inverter(self, x, name, ports, rotation=0):
        self.lines.append(f"C {{INV_X1.sym}} {x} 0 {rotation} 0 {{name={name}}}\n")
        for net, (dx, dy) in zip(ports, [(30, -40), (-20, 0), (100, 0), (30, 40)]):
            for _ in range(rotation):
                dx, dy = -dy, dx
            self._terminal(x + dx, dy, net)

    def write(self, path):
        if self.ports:
            raise ValueError(f"Unplaced ports: {self.ports}")
        with path.open("x") as stream:
            stream.writelines(self.lines)
        return str(path)


def make(directory):
    """Return {kind: absolute_path}. Existing schematics are never overwritten."""
    root = Path(directory).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    library = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell"
    paths = {}
    for key, cell in (("inv", "INV_X1"), ("nand", "NAND2")):
        path = root / f"{cell}.sch"
        with (library / path.name).open("rb") as src, path.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        paths[key] = str(path)

    mirror = _Sheet({"REF": "iopin", "OUT": "iopin", "GND": "iopin"})
    mirror.nmos(0, 0, "M1", "REF", "REF", "GND", width="6.8u", fingers=2)
    mirror.nmos(260, 0, "M2", "OUT", "REF", "GND", width="6.8u", fingers=2)
    paths["mirror"] = mirror.write(root / "CurrentMirror.sch")

    pair = _Sheet({"INP": "ipin", "INN": "ipin", "BIAS": "ipin", "OUTP": "iopin",
                   "OUTN": "iopin", "GND": "iopin"})
    pair.nmos(0, 0, "M1", "OUTP", "INP", "TAIL")
    pair.nmos(260, 0, "M2", "OUTN", "INN", "TAIL")
    pair.nmos(130, 160, "M3", "TAIL", "BIAS", "GND", width="6.8u")
    paths["differential"] = pair.write(root / "DifferentialPair.sch")

    network = _Sheet({"IN": "iopin", "OUT": "iopin", "GND": "iopin", "VDD": "iopin"})
    network.part("RS", 0, "R1", "model=F_RS w=4u l=20u", "IN", "OUT")
    network.part("CSIO", 240, "C1", "model=F_CSIO x=28.5u y=28.5u", "OUT", "VDD", "GND")
    network.part("DN", 480, "D1", "model=DN w=3.6u l=3.6u", "OUT", "GND")
    network.part("DP", 720, "D2", "model=DP w=3.6u l=3.6u", "VDD", "OUT")
    paths["passive"] = network.write(root / "ProtectedFilter.sch")

    buffer = _Sheet({"A": "ipin", "Y": "opin", "GND": "iopin", "VDD": "iopin"})
    buffer.inverter(0, "x1", ["VDD", "A", "MID", "GND"])
    buffer.inverter(420, "x2", ["VDD", "MID", "Y", "GND"], rotation=2)
    paths["hierarchy"] = buffer.write(root / "InverterChain.sch")

    array = _Sheet({"A[1:0]": "ipin", "Y[1:0]": "opin", "VDD": "iopin", "GND": "iopin"})
    array.inverter(0, "x1[1:0]", ["VDD", "A[1:0]", "Y[1:0]", "GND"])
    paths["array"] = array.write(root / "InverterArray.sch")
    return paths


def make_small(directory):
    """The parts of ``passive`` in three small circuits, as make() does. That one feeds the audit with a fixed list."""
    root = Path(directory).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    paths = {}
    # Xschem 3.4.7 cannot compute the values of D and C, so they are written out.
    diode = "w=3.6u l=3.6u a=12.96p p=14.4u a_ratio=1 p_ratio=1"
    rc = _Sheet({"IN": "iopin", "OUT": "iopin", "GND": "iopin"})
    rc.part("RS", 0, "R1", "model=F_RS w=4u l=20u", "IN", "OUT")
    rc.part("CSIO", 240, "C1", "model=F_CSIO x=28.5u y=28.5u a=812.25p p=114u c=487.35f", "OUT", "GND", "GND")
    rc.part("DN", 480, "D1", "model=DN " + diode, "OUT", "GND")
    paths["lowpass"] = rc.write(root / "LowPass.sch")

    stage = _Sheet({"IN": "ipin", "OUT": "opin", "VDD": "iopin", "GND": "iopin"})
    stage.part("RR", 0, "R1", "model=F_RR w=4u l=30u", "VDD", "OUT", "VDD")
    stage.nmos(240, 0, "M1", "OUT", "IN", "GND", width="6.8u", fingers=2)
    stage.part("DN", 480, "D1", "model=DN " + diode, "IN", "GND")
    paths["amplifier"] = stage.write(root / "ResistorLoad.sch")

    entry = _Sheet({"PAD": "iopin", "Y": "opin", "VDD": "iopin", "GND": "iopin"})
    entry.part("DN", 0, "D1", "model=DN " + diode, "PAD", "GND")
    entry.part("DP", 240, "D2", "model=DP " + diode, "VDD", "PAD")
    entry.part("RS", 480, "R1", "model=F_RS w=4u l=20u", "PAD", "A")
    entry.nmos(720, 0, "M1", "Y", "A", "GND")
    entry.pmos(960, 0, "M2", "Y", "A", "VDD", width="6.8u")
    paths["input"] = entry.write(root / "ProtectedInput.sch")
    return paths


if __name__ == "__main__":
    import sys
    for key, path in make(sys.argv[1]).items():
        print(key, path)
