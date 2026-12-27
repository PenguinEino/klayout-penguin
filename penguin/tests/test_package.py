# SPDX-License-Identifier: GPL-3.0-or-later
"""The parts that every package shares, and the check of a finished package, here in the build tree."""
# penguin: default mode
# penguin: default devices
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pya
from penguin import editor, programs, schematic, wording

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "penguin/tests"), str(ROOT / "penguin/xschem")]
import examples
import plain_circuits


def load(name):
    spec = importlib.util.spec_from_file_location("package_" + name, ROOT / f"penguin/package/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Package(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="package-", dir=os.environ.get("PENGUIN_RESULTS")))

    def test_smoke(self):
        """What the smoke test asks of a package holds in the build tree too."""
        self.assertTrue(load("smoke").checks(self.folder))

    def test_public_notices(self):
        notices = load("collect").public_notices
        begin, end = "<!-- internal -->\n", "<!-- /internal -->\n"
        section = begin + "internal record\n" + end
        self.assertEqual(notices("a\n" + section + "b\n" + section), "a\nb\n")
        self.assertEqual(notices("a\nb\n"), "a\nb\n")
        for broken in (begin, end, begin + section + end):
            with self.assertRaises(SystemExit):
                notices(broken)


    def test_example(self):
        """The example is the plain inverter of the drawing tests, without the marks of a schematic."""
        spec = schematic.read(examples.make(self.folder / "schematic")["inv"])
        layout, example = pya.Layout(), pya.Layout()
        top = layout.create_cell(spec["cell"])
        plain_circuits.place(top, spec)
        plain_circuits.finish(top, spec)
        example.read(str(ROOT / "penguin/package/examples/INV_X1.gds"))
        diff = pya.LayoutDiff()
        self.assertTrue(diff.compare(layout, example, pya.LayoutDiff.SmartCellMapping | pya.LayoutDiff.NoProperties
                                     | pya.LayoutDiff.NoLayerNames))
        self.assertIn(spec["spice"].strip(), (ROOT / "penguin/package/examples/INV_X1.spice").read_text())

    def test_without_xschem(self):
        """A package has no Xschem. The message names it, not a file or a Nix shell."""
        sheet = Path(os.environ["PDK_ROOT"], "TR-1um", editor.PROCESS.demo_schematic)
        with mock.patch.dict(os.environ, {"PENGUIN_KLAYOUT": "/opt/klayout", "PATH": str(self.folder)}), \
                mock.patch.object(programs, "_PLACES", ()):
            for language, words in (("ja", "Xschem が要ります"), ("en", "needs Xschem")):
                with mock.patch.object(wording, "language", language), self.assertRaisesRegex(ValueError, words):
                    schematic.read(sheet)

    def test_own_xschem(self):
        """Outside of the Nix shell Xschem gets the settings of the kit, but not the Python of the package."""
        tool = self.folder / "xschem"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        env = {"PENGUIN_KLAYOUT": "/opt/klayout", "PATH": str(self.folder), "PYTHONHOME": "/opt/python"}
        with mock.patch.dict(os.environ, env):
            command = programs.xschem(self.folder, "-x")
            self.assertEqual((command[0], command[1], command[-1]), (str(tool), "--rcfile", "-x"))
            self.assertTrue(Path(command[2]).is_file())
            self.assertFalse({"PYTHONHOME", "PENGUIN_KLAYOUT", "KLAYOUT_HOME"} & set(programs.xschem_environment()))
            (self.folder / "xschemrc").touch()
            self.assertEqual(programs.xschem(self.folder, "-x"), [str(tool), "-x"])
            self.assertEqual(programs.klayout(), "/opt/klayout")


if not unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(Package)).wasSuccessful():
    raise RuntimeError("Package tests failed")
