# SPDX-License-Identifier: GPL-3.0-or-later
"""A beginner draws five circuits on an empty layout, changes each one, and signs it off.

One circuit is one test, so several KLayouts share them. See rough_hand.py for the hand.
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import panel
from rough_hand import RoughHand

D = pya.DPoint


class Inverter(RoughHand):
    example = "inv"

    def test_draw(self):
        at = self.at
        self.zoom(-45, -30, 70, 70)
        self.carry(M7=(10, 32), M2=(10, 4))
        self.ports(A=(-8, 16), Y=(25, 16), VDD=(8, 52), GND=(8, -10))
        self.zoom(-15, -18, 35, 60)
        self.shift("M2", self.unit("M7").dtrans.disp.x - self.unit("M2").dtrans.disp.x, 0)
        # The gate with its contact, the well and the taps
        g = at("M2.G")
        self.wire(g, at("M7.G"), layer="GC")
        self.rect((g.x - 3, 15), (g.x, 17.6), "GC")
        contact = self.cell("cont_g", g.x - 1.7, 16.3)
        p, n = self.unit("M7").dbbox(), self.unit("M2").dbbox()
        self.rect((p.left - 14, p.bottom - 7), (p.right + 7, p.top + 7), "WN")
        well = self.cell("cont_n", p.left - 5, p.center().y)
        bulk = self.cell("cont_p", n.left - 5, n.center().y)
        # The wires
        self.wire(at("port.A"), contact)
        self.wire(at("M7.D"), at("M2.D"))
        self.wire(at("port.Y"), (at("M2.D").x, at("port.Y").y))
        vdd, ground = at("port.VDD"), at("port.GND")
        self.wire(vdd, (vdd.x, at("M7.S").y + 3))
        self.wire(at("M7.S"), well)
        self.wire(ground, (ground.x, at("M2.S").y))
        self.wire(at("M2.S"), bulk)
        self.shot("wired")
        self.assertFalse(self.open_nets())
        # The NMOS steps up. Its old wires are in the way.
        self.wipe((at("M2.D").x, 12))
        self.shift("M2", 0, 1.5)
        self.wipe((ground.x, -5), (3.9, bulk.y))
        self.wire(ground, (ground.x, at("M2.S").y))
        self.wire(at("M2.S"), (bulk.x, at("M2.S").y), bulk)
        self.wire(at("M7.D"), at("M2.D"))
        drawn = self.revision
        self.undo(3)
        self.redo(3)
        self.assertEqual(self.revision, drawn)
        self.finish()


class Nand(RoughHand):
    example = "nand"

    def test_draw(self):
        at = self.at
        self.zoom(-45, -40, 90, 70)
        self.carry(M3=(0, 0), M2=(22, 2), M7=(1, 32), M1=(24, 31))
        self.ports(A=(-14, 14), B=(26, 8), Y=(34, 15), VDD=(5, 52), GND=(-2, -14))
        self.zoom(-24, -20, 42, 58)
        a, b = self.unit("M3").dtrans.disp, self.unit("M2").dtrans.disp
        self.shift("M2", a.x + 12 - b.x, a.y - b.y)
        for p, n in (("M7", "M3"), ("M1", "M2")):
            q, r = self.unit(p).dtrans.disp, self.unit(n).dtrans.disp
            self.shift(p, r.x - q.x, 30 - q.y)
        # The gates with their contacts, the well and the taps
        contacts = []
        for low, high in (("M3.G", "M7.G"), ("M2.G", "M1.G")):
            g = at(low)
            self.wire(g, at(high), layer="GC")
            self.rect((g.x - 3, 12.7), (g.x, 15.3), "GC")
            contacts.append(self.cell("cont_g", g.x - 1.7, 14))
        p, q, n = (self.unit(m).dbbox() for m in ("M7", "M1", "M3"))
        self.rect((p.left - 14, p.bottom - 7), (q.right + 7, q.top + 7), "WN")
        well = self.cell("cont_n", p.left - 5, p.center().y)
        bulk = self.cell("cont_p", n.left - 5, n.center().y)
        # The wires
        self.wire(at("M3.D"), at("M2.S"))
        self.wire(bulk, at("M3.S"))
        self.wire(at("port.GND"), (at("port.GND").x, at("M3.S").y))
        self.wire(well, at("M7.S"))
        vdd = at("port.VDD")
        self.wire(at("M7.S"), (at("M7.S").x, vdd.y - 5), (at("M1.S").x, vdd.y - 5), at("M1.S"))
        self.wire(vdd, (vdd.x, vdd.y - 5))
        self.wire(at("port.A"), contacts[0])
        self.wire(at("M2.D"), at("M1.D"))
        self.wire(at("port.Y"), (at("M2.D").x, at("port.Y").y))
        self.wire(at("M7.D"), (at("M7.D").x, 20), (at("M1.D").x, 20))
        # B crosses the output on M2.
        b, c = at("port.B"), contacts[1]
        self.wire(b, "V", (20.5, b.y), "V", (c.x - 1, b.y), (c.x - 1, c.y), c)
        self.shot("wired")
        self.assertFalse(self.open_nets())
        # Erased by mistake
        drawn = self.revision
        self.wipe((at("M2.D").x + 3, b.y))
        self.assertTrue(self.open_nets())
        self.undo()
        self.assertEqual(self.revision, drawn)
        self.finish()


class Mirror(RoughHand):
    example = "mirror"

    def test_draw(self):
        at = self.at
        self.zoom(-45, -40, 70, 50)
        self.carry(M1=(0, 0, "F"), M2=(25, 1))
        self.ports(REF=(-14, 13), OUT=(30, 18), GND=(8, -16))
        self.zoom(-20, -22, 38, 24)
        self.beside("M2", "M1")
        # One bar of poly above all gates
        gates = sorted((at(n) for n in ("M1.G", "M1.G[1]", "M2.G", "M2.G[1]")), key=lambda p: p.x)
        top = max(self.unit(n).dbbox().top for n in ("M1", "M2"))
        self.rect((gates[0].x - 1, top + 1.5), (gates[-1].x + .5, top + 4.5), "GC")
        for g in gates:
            self.wire(g, (g.x, top + 3), layer="GC")
        contact = self.cell("cont_g", gates[0].x + 1.5, top + 3.2)
        # The reference is the diode.
        ref, out, port = at("M1.D"), at("M2.D"), at("port.OUT")
        self.wire(ref, (ref.x, top + 3), contact)
        self.wire(at("port.REF"), (ref.x, at("port.REF").y), (ref.x, top + 3))
        self.wire(out, (out.x, port.y), port)
        sources = [at(n) for n in ("M1.S", "M1.S[1]", "M2.S", "M2.S[1]")]
        left, right = min(p.x for p in sources), max(p.x for p in sources)
        self.wire((left - 3, -8), (right + 3, -8))
        for p in sources:
            self.wire(p, (p.x, -8))
        self.wire(at("port.GND"), (at("port.GND").x, -8))
        self.cell("cont_p", left, -8)
        self.shot("wired")
        self.assertFalse(self.open_nets())
        # M2 moves 2 to the right. Its old wires go, and new ones come.
        g = at("M2.G")
        self.shift("M2", 2, 0, grab=D(g.x + .7, out.y + 1.55))
        self.wipe((out.x, out.y + 9), *((p.x, -4) for p in sources[2:]), *((p.x, top + .6) for p in gates[2:]))
        last = at("M2.G[1]")
        self.rect((last.x - 2.2, top + 3.5), (last.x + .5, self.unit("M2").dbbox().top - .3), "GC")
        self.wire(at("M2.G"), (at("M2.G").x, top + 3), layer="GC")
        self.wire(at("M2.D"), (at("M2.D").x, port.y), port)
        for n in ("M2.S", "M2.S[1]"):
            self.wire(at(n), (at(n).x, -8))
        self.finish()


class Differential(RoughHand):
    example = "differential"

    def test_draw(self):
        at = self.at
        self.zoom(-60, -45, 80, 60)
        self.carry(M1=(0, 20, "F"), M2=(14, 21), M3=(8, -6))
        self.ports(INP=(-14, 32), INN=(30, 32), OUTP=(-16, 20), OUTN=(32, 20), BIAS=(-8, 6), GND=(0, -20))
        self.zoom(-24, -26, 40, 40)
        self.beside("M2", "M1")
        contacts = {}
        for name, side in (("M1", 0), ("M2", 0), ("M3", -1.7)):
            g, top = at(name + ".G"), self.unit(name).dbbox().top
            self.wire(g, (g.x, top + 2), layer="GC")
            contacts[name] = self.cell("cont_g", g.x + side, top + 2.1)
        bulk = self.cell("cont_p", 14, -18)
        for port, name in (("INP", "M1"), ("INN", "M2")):
            self.wire(at("port." + port), (contacts[name].x, at("port." + port).y), contacts[name])
        self.wire(at("port.OUTP"), at("M1.D"))
        self.wire(at("port.OUTN"), at("M2.D"))
        self.wire(at("M1.S"), at("M2.S"))
        tail, drain, source = at("M2.S"), at("M3.D"), at("M3.S")
        # Right of the middle of the drain. The contact of BIAS is so near that in the middle a wire has only
        # 1.3 left to it, and M1.S1 needs 1.4. The preview stops such a wire there, as the official deck wants.
        self.wire(tail, (tail.x, 10), (drain.x + .5, 10), (drain.x + .5, drain.y))
        self.wire(at("port.BIAS"), contacts["M3"])
        self.wire(source, (source.x, -18), bulk)
        self.wire(at("port.GND"), (source.x, -18))
        self.shot("wired")
        self.assertFalse(self.open_nets())
        # M3 moves down. The wire of the tail comes again, and the gate gets longer.
        self.wipe(((tail.x + drain.x) / 2, 10))
        self.shift("M3", 0, -2, miss=0)
        drain = at("M3.D")
        self.wire(tail, (tail.x, 8), (drain.x + .5, 8), (drain.x + .5, drain.y))
        g = at("M3.G")
        self.wire(g, (g.x, self.unit("M3").dbbox().top + 4.2), layer="GC")
        self.finish()


class Hierarchy(RoughHand):
    example = "hierarchy"

    def edit(self, cell):
        panel.scope.currentText = cell
        panel.buttons["Edit cell"].click()
        self.pause(.1)
        self.assertEqual(self.top.name, cell)
        self.last = None

    def test_draw(self):
        at = self.at
        self.zoom(-80, -70, 190, 130)
        self.carry(x1=(0, 0), x2=(60, 2, "R", "R"))
        # The pad of Y lies on the first inverter, in the way of its wires.
        self.ports(Y=(100, 40))
        # The inverter, once for both
        self.edit("INV_X1")
        self.zoom(-40, -30, 45, 60)
        self.shift("M7", self.unit("M2").dtrans.disp.x - self.unit("M7").dtrans.disp.x, 0)
        g, h = at("M2.G"), at("M7.G")
        self.ports(A=(g.x - 14, 16), Y=(g.x + 14, 16), VDD=(g.x - 2, h.y + 22), GND=(g.x - 2, g.y - 14))
        self.zoom(g.x - 24, g.y - 20, g.x + 26, h.y + 28)
        middle = (g.y + h.y) / 2
        self.wire(g, h, layer="GC")
        self.rect((g.x - 3, middle - 1.3), (g.x, middle + 1.3), "GC")
        contact = self.cell("cont_g", g.x - 1.7, middle)
        p, n = self.unit("M7").dbbox(), self.unit("M2").dbbox()
        self.rect((p.left - 14, p.bottom - 7), (p.right + 7, p.top + 7), "WN")
        well = self.cell("cont_n", p.left - 5, p.center().y)
        bulk = self.cell("cont_p", n.left - 5, n.center().y)
        self.wire(at("port.A"), contact)
        self.wire(at("M7.D"), at("M2.D"))
        self.wire(at("port.Y"), (at("M2.D").x, at("port.Y").y))
        self.wire(well, at("M7.S"))
        self.wire(bulk, at("M2.S"))
        self.wire(at("port.VDD"), (at("port.VDD").x, at("M7.S").y + 3))
        self.wire(at("port.GND"), (at("port.GND").x, at("M2.S").y))
        self.shot("child")
        self.assertFalse(self.open_nets())
        # The blocks beside each other, as close as the wells allow
        self.edit(self.ed.top.name)
        self.view.zoom_fit()
        a, b = self.unit("x1").dbbox(), self.unit("x2").dbbox()
        self.shift("x2", a.right + 3 - b.left, a.bottom - b.bottom)
        for step in (3.4, .4, .4):
            if any(v.rule.startswith("WN") for v in panel.require().issues):
                box = self.unit("x2").dbbox()
                self.shift("x2", step, 0, grab=D(box.right - 1, box.center().y))
        for name, near, dx, dy in (("A", "x1/port.A", -12, 0), ("Y", "x2/port.Y", 12, 0),
                                   ("VDD", "x1/port.VDD", -6, 10), ("GND", "x1/port.GND", -6, -10)):
            to, old = at(near) + pya.DVector(dx, dy), at("port." + name)
            view = self.view.box() + pya.DBox(to, to).enlarged(5, 5) + pya.DBox(old, old).enlarged(5, 5)
            self.zoom(view.left, view.bottom, view.right, view.top)
            self.ports(**{name: (to.x, to.y)})
        self.view.zoom_fit()
        self.pause()
        self.wire(at("x1/port.Y"), at("x2/port.A"))
        self.wire(at("port.A"), at("x1/port.A"))
        self.wire(at("port.Y"), at("x2/port.Y"))
        for name in ("VDD", "GND"):
            p, q, r = (at(s + "port." + name) for s in ("", "x1/", "x2/"))
            self.wire(p, (q.x, p.y), q)
            self.wire((q.x, p.y), (r.x, p.y), r)
        self.finish()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Drawing with a rough hand failed")
