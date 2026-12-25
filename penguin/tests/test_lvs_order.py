# SPDX-License-Identifier: GPL-3.0-or-later
"""#472 The official deck may list the same nets, devices and blocks in another order. Nothing else may differ.

KLayout frees unused layers every 0.5 s, so on a busy machine the order changes for the same GDS. One test makes
the unmodified deck collect at random moments. The others exchange the records of one real report.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import channels
import examples
import together
from penguin import report_check, ui, verify
from penguin.tech import current

SPICE, LVS = "layout.extracted", "lvs.lvsdb"
COLLECT = """
$penguin_random = Random.new(%d)
module PenguinCollect
  def new(*args)
    GC.start if $penguin_random.rand < 0.15
    super
  end
end
RBA::Timer.singleton_class.prepend(PenguinCollect)
"""


def circuit(folder):
    """Nets without a label, devices of one kind with equal and other sizes, a combined resistor, and two blocks."""
    paths = examples.make(folder)
    sheet = examples._Sheet(dict(A="iopin", B="iopin", Y="iopin", VDD="iopin", GND="iopin"))
    sheet.nmos(0, 0, "M1", "A", "B", "N1")
    sheet.nmos(260, 0, "M2", "N1", "B", "N2")
    sheet.nmos(520, 0, "M3", "N2", "B", "GND", width="6.8u")
    sheet.part("RS", 800, "R1", "model=F_RS w=4u l=20u", "Y", "N3")
    sheet.part("RS", 1040, "R2", "model=F_RS w=4u l=20u", "N3", "VDD")
    sheet.inverter(1300, "x1", ["VDD", "A", "N4", "GND"])
    sheet.inverter(1700, "x2", ["VDD", "N4", "Y", "GND"])
    return sheet.write(Path(paths["inv"]).with_name("Order.sch"))


def exchange(lvs, spice, seed):
    """Another order and other numbers in both files, written without the code under test."""
    rng = random.Random(seed)
    sections = re.fullmatch(r"(?s)(.*?\nJ\(\n)(.*)(\n\)\nH\(\n.*\n\)\n)(Z\(\n.*)", lvs)
    head, layout, reference, pairs = sections.groups()

    def shuffled(text, kind):
        """(text, {old: new}) with the records of this kind in another order."""
        pattern = re.compile(rf"(?m)^  {kind}\((\d+)[^\n]*(?:\n   [^\n]*)*(?:\n  \)$)?")
        found = list(pattern.finditer(text))
        order = rng.sample(found, len(found))
        numbers = {m[1]: str(i) for i, m in enumerate(order, 1)}
        parts, end = [], 0
        for old, new in zip(found, order):
            parts += [text[end:old.start()], f"  {kind}({numbers[new[1]]}" + new[0][len(new[1]) + 4:]]
            end = old.end()
        return "".join(parts) + text[end:], numbers

    blocks = re.split(r"(?m)^(?= X\()", layout)
    for i, block in enumerate(blocks[1:], 1):
        cell = re.match(r" X\((\S+)", block)[1]
        block, nets = shuffled(block, "N")
        block = re.sub(r"(?m)^(  P\(|   T\(\S+ |   P\(\d+ )(\d+)(?=[ )])", lambda m: m[1] + nets[m[2]], block)
        block, devices = shuffled(block, "D")
        block, subcircuits = shuffled(block, "X")
        labels = {}

        def label(m):
            labels[m[2]] = str(100 + int(nets_back[m[1]]))
            return f"  N({m[1]} I(${labels[m[2]]})"
        nets_back = {v: v for v in nets.values()}
        blocks[i] = re.sub(r"(?m)^  N\((\d+) I\(\$(I?\d+)\)", label, block)

        def pair(m, numbers=dict(N=nets, D=devices, X=subcircuits)):
            return f"   {m[1]}({numbers[m[1]][m[2]]} "
        pairs = re.sub(rf"(?ms)^ X\({cell} .*?^ \)", lambda m: re.sub(r"(?m)^   ([NDX])\((\d+) ", pair, m[0]), pairs)

        def body(m):
            text = re.sub(r"\\\$(\d+)", lambda n: "\\$" + labels.get(n[1], n[1]), m[0])
            first, *records, last = re.split(r"(?m)^(?=\* (?:device|cell) instance|\.ENDS)", text)
            for k, record in enumerate(records):
                numbers = devices if record.startswith("* device") else subcircuits
                records[k] = re.sub(r"(instance |^\w+)\$(\d+)(?= )", lambda n: f"{n[1]}${numbers[n[2]]}", record,
                                    flags=re.M)
            return first + "".join(rng.sample(records, len(records))) + last
        spice = re.sub(rf"(?ms)^\.SUBCKT {cell} .*?^\.ENDS", body, spice)
    return head + "".join(blocks) + reference + pairs, spice


class Order(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="lvs-order-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
        ed = ui.panel.generate(circuit(cls.root / "sch"))
        channels.place_and_route(ui.panel)
        cls.project = ed.project
        report = verify.run(ed.top, ed.project, cls.root)
        assert report["lvs_match"] and not report["drc_count"], report
        cls.run_dir = Path(report["directory"])
        cls.files = {name: (cls.run_dir / name).read_text() for name in (SPICE, LVS)}
        cls.source = pya.Layout()
        cls.source.read(str(cls.run_dir / "layout.gds"))
        cls.original = report_check._extraction(cls.run_dir, cls.project["cell"], cls.source)

    def read(self, lvs, spice):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        (folder / LVS).write_text(lvs)
        (folder / SPICE).write_text(spice)
        return report_check._extraction(folder, self.project["cell"], self.source)

    def test_exchanged(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                lvs, spice = exchange(self.files[LVS], self.files[SPICE], seed)
                self.assertNotEqual((lvs, spice), (self.files[LVS], self.files[SPICE]))
                self.assertEqual(self.read(lvs, spice), self.original)

    def test_wrong(self):
        """Every other change is still found, also in a report with another order."""
        lvs, spice = exchange(self.files[LVS], self.files[SPICE], 5)
        self.assertEqual(self.read(lvs, spice), self.original)
        reference = lvs.index("\nH(\n")

        def refused(label, lvs, spice):
            with self.subTest(label):
                try:
                    self.assertNotEqual(self.read(lvs, spice), self.original)
                except (ValueError, KeyError, RuntimeError) as exc:
                    print("refused", label, exc, flush=True)

        # Every single reference to a net, one after the other, now names the next net.
        top = lvs.rindex("\n X(", 0, reference)
        count = len(re.findall(r"(?m)^  N\(", lvs[top:reference]))
        uses = [m for m in re.finditer(r"(?m)^(?:  P\(|   T\(\S+ |   P\(\d+ )(\d+)(?=[ )])", lvs)
                if top < m.start() < reference]
        self.assertGreater(len(uses), 20)
        for m in uses:
            changed = lvs[:m.start(1)] + str(int(m[1]) % count + 1) + lvs[m.end(1):]
            refused("use " + m[0].strip(), changed, spice)
        # Two pairs of the correspondence exchanged, for nets, devices and subcircuits.
        for kind in "NDX":
            a, b = list(re.finditer(rf"(?m)^   {kind}\((\d+) (\d+) 1\)$", lvs[reference:]))[-2:]
            changed = (lvs[:reference + a.start(2)] + b[2] + lvs[reference + a.end(2):reference + b.start(2)]
                       + a[2] + lvs[reference + b.end(2):])
            refused("pair " + kind, changed, spice)
        for label, old, new in (("place of a device", r"(?m)^   Y\((\S+) ", r"   Y(1\1 "),
                                ("width", r"E\(W 6.8\)", "E(W 3.4)"),
                                ("shape of a device", r"(?m)^   R\((\S+) \((-?\d+) ", r"   R(\1 (12345 "),
                                ("place of a block", r"(?m)^(  X\(\d+ \S+ Y\()", r"\g<1>1")):
            changed = re.sub(old, new, lvs, count=1)
            self.assertNotEqual(changed, lvs, label)
            refused(label, changed, spice)
        # The extracted SPICE alone: terminals, a width, a device twice or not at all.
        for m in re.finditer(r"(?m)^X\S+ (\S+) (\S+).*$", spice):
            if m[1] != m[2]:
                swapped = m[0].replace(f" {m[1]} {m[2]}", f" {m[2]} {m[1]}", 1)
                refused("SPICE " + m[0][:12], lvs, spice[:m.start()] + swapped + spice[m.end():])
            refused("SPICE twice", lvs, spice[:m.end()] + "\n" + m[0] + spice[m.end():])
            refused("SPICE without", lvs, spice[:m.start()] + spice[m.end() + 1:])

    def test_deck(self):
        """The unmodified deck, with layers freed at other moments. About a quarter of the runs bring another order."""
        tech = current()
        deck = Path(os.environ["PDK_ROOT"]) / tech.name / tech.lvs_deck
        executable = verify.verifier_identity()["executable"]

        def run(seed):
            folder = self.root / f"deck-{seed}"
            folder.mkdir()
            macro = folder / "collect.rb"
            macro.write_text(COLLECT % seed)
            command = [executable, "-b", "-rm", str(macro), "-r", str(deck)]
            for name, value in dict(input=self.run_dir / "layout.gds", top_cell=self.project["cell"],
                                    circuit=self.run_dir / "reference.spice", extracted=folder / SPICE,
                                    report=folder / LVS, **dict(tech.lvs_options)).items():
                command += ["-rd", f"{name}={value}"]
            result = subprocess.run(command, cwd=folder, env=verify.verifier_env(), timeout=120, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            return folder, result

        def places(text):
            return re.findall(r"(?m)^  (?:N\(\d+ I\(\S+|T\(\S+|D\(.*)|^   Y\(.*", text)

        moved = 0
        with ThreadPoolExecutor(together.LIMIT) as pool:
            for folder, result in pool.map(run, range(16)):
                self.assertEqual(result.returncode, 0, result.stdout[-2000:])
                self.assertTrue(tech.compare_lvs(result.stdout.splitlines()))
                now = report_check._extraction(folder, self.project["cell"], self.source)
                if now != self.original:
                    self.fail(report_check._difference(self.original, now))
                moved += places((folder / LVS).read_text()) != places(self.files[LVS])
        print(f"{moved} runs with another order", flush=True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Order)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("LVS order failed")
