# SPDX-License-Identifier: GPL-3.0-or-later
"""DRC and LVS as a user without Penguin runs them: Xschem's own netlist and the PDK decks.

Nothing here uses the exporter or the verifier of Penguin, only the tools of the PDK.
"""
from collections import Counter, namedtuple
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, streams, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

window = pya.MainWindow.instance()
DECKS = Path(os.environ["PDK_ROOT"]) / os.environ.get("PDK", "TR-1um") / "libs.tech/klayout/tech"
Result = namedtuple("Result", "drc lvs log netlist")


def counts(report):
    """The violations of each rule in a DRC report."""
    data = pya.ReportDatabase("")
    data.load(str(report))
    return Counter({c.path(): c.num_items() for c in data.each_category() if c.num_items()})


def netlist(sch, directory):
    """Simulation > LVS netlist in Xschem ('.subckt' for the top cell), then Netlist."""
    subprocess.run(["xschem", "-x", "-q", "-n", "-s", "-o", str(directory), "--tcl", "set lvs_netlist 1", str(sch)],
                   cwd=directory, check=True, capture_output=True, timeout=60)
    return directory / (Path(sch).stem + ".spice")


def check(sch, gds, cell, directory):
    """``lvs`` is None if the deck could not compare the circuits at all."""
    directory = Path(directory)
    directory.mkdir()
    source = netlist(sch, directory)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KLAYOUT", "PENGUIN", "DYLD_", "LD_"))}
    env["KLAYOUT_HOME"] = str(directory / "home")
    jobs = {}
    for name, args in (("drc", dict(report="drc.lyrdb")),
                       ("lvs", dict(circuit=source, extracted="extracted.cir", report="lvs.lvsdb"))):
        command = ["klayout", "-b", "-r", str(DECKS / name / f"run.{name}")]
        for key, value in dict(input=gds, top_cell=cell, **args).items():
            command += ["-rd", f"{key}={value if key in ('top_cell', 'input') else directory / value}"]
        with (directory / f"{name}.log").open("w") as log:
            jobs[name] = subprocess.Popen(command, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT)
    codes = {name: job.wait(120) for name, job in jobs.items()}
    if codes["drc"]:
        raise RuntimeError((directory / "drc.log").read_text()[-2000:])
    log = (directory / "lvs.log").read_text()
    lvs = True if "Congratulations" in log else False if "Netlists don't match" in log else None
    return Result(counts(directory / "drc.lyrdb"), lvs, log, source.read_text())


class PlainFlow(unittest.TestCase):
    """One GDS and one .sch, checked by Penguin and by the plain tools."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="plain-flow-", dir=os.environ.get("PENGUIN_RESULTS")))
        cls.files = {k: Path(v) for k, v in examples.make(cls.root / "schematic").items()}

    def tearDown(self):
        while window.current_view():
            window.close_current_view()

    def draw(self, sch, name, cut=False):
        spec = schematic.read(sch)
        cv = window.create_layout(editor.PROCESS.name, 1)
        layout = cv.layout()
        top = cv.cell = layout.create_cell(spec["cell"])
        schematic.apply(top, spec)
        ed = editor.Editor(window.current_view(), top, spec)
        self.addCleanup(ed.close)
        ed.set_protection(False)
        with ed.change("route"):
            channels.prepare(top, spec)
            channels.apply(top, spec, channels.plan(editor.snapshot(top, spec)))
        gds = self.root / f"{name}.gds"
        if cut:
            metal = top.shapes(layout.find_layer(*editor.LAYERS["M2"]))
            metal.erase(max(metal.each(), key=lambda s: s.bbox().width()))
            top.write(str(gds))
        else:
            streams.export(ed, str(gds))
        return top, spec, gds

    def compare(self, sch, name, cut=False):
        """Both flows on one drawing. DRC has to agree in every rule."""
        top, spec, gds = self.draw(sch, name, cut)
        report = verify.run(top, spec, self.root / f"penguin-{name}")
        plain = check(sch, gds, spec["cell"], self.root / f"plain-{name}")
        own = counts(Path(report["directory"]) / "drc.lyrdb")
        print(f"{name}: Penguin DRC {report['drc_count']} LVS {report['lvs_match']}, "
              f"plain DRC {plain.drc.total()} LVS {plain.lvs}", flush=True)
        self.assertEqual(own, plain.drc)
        self.assertEqual(report["drc_count"], plain.drc.total())
        self.assertEqual((bool(plain.drc), report["lvs_match"]), (cut, not cut))
        return report, plain

    def both(self, case):
        for cut in (False, True):
            with self.subTest(case=case, cut=cut):
                report, plain = self.compare(self.files[case], case + "-cut" * cut, cut)
                self.assertIs(plain.lvs, report["lvs_match"], plain.log[-1500:])


def main(case, *names):
    """Run the tests of ``case`` and compare these examples."""
    for name in names:
        setattr(case, "test_" + name, lambda self, name=name: self.both(name))
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(case)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Plain flow failed")
