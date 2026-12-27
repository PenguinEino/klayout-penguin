# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows packaging with import lists in place of PE binaries."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "package/windows"))
import pack


class WindowsPackage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        msys = root / "msys"
        (msys / "ucrt64/bin").mkdir(parents=True)
        (msys / "owners.json").write_text('{"ucrt64/bin/runtime.dll": "runtime"}')
        self.package = pack.Package(root / "build", msys, root / "out")
        reader = mock.patch.object(pack, "imported", lambda path: path.read_text().split())
        reader.start()
        self.addCleanup(reader.stop)

    def put(self, name, imports=""):
        source = self.package.build / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(imports)
        self.package.put(source, Path(name))

    def test_python_build_paths(self):
        python = self.package.msys / "ucrt64/lib/python3.14"
        python.mkdir(parents=True)
        snapshot = "_sysconfig_vars__win32_.json"
        data = "_sysconfigdata__win32_.py"
        (python / data).write_text("build_time_vars = {}")
        for name in (snapshot, "other.json"):
            (python / name).write_text(Path.home().as_posix(), encoding="utf-8")
        target = Path("klayout-penguin/python/lib", python.name)
        self.package.tree(python, target, pack.PYTHON_WITHOUT)
        self.assertFalse((self.package.top / target / snapshot).exists())
        self.assertTrue((self.package.top / target / data).is_file())
        self.assertEqual(pack.private(self.package), [str(target / "other.json")])

    def test_loaded_db_plugins(self):
        self.put("db_plugins/pcb.dll", "runtime.dll")
        self.put("db_plugins/gds2.dll")
        self.put("lay_plugins/pcb_ui.dll", "PCB.DLL")
        self.put("lay_plugins/gds2_ui.dll", "gds2.dll")
        (self.package.msys / "ucrt64/bin/runtime.dll").write_text("kernel32.dll")
        self.package.libraries()
        self.assertEqual(self.package.programs[Path("runtime.dll")], ("runtime", "ucrt64/bin/runtime.dll"))
        self.assertFalse((self.package.top / "pcb.dll").exists())

    def test_missing_plugin(self):
        self.put("plugins/platforms/pcb.dll")
        self.put("lay_plugins/pcb_ui.dll", "pcb.dll")
        with self.assertRaisesRegex(SystemExit, "pcb_ui.dll needs pcb.dll"):
            self.package.libraries()

    def test_executable_cannot_use_plugin(self):
        self.put("db_plugins/pcb.dll")
        self.put("klayout.exe", "pcb.dll")
        with self.assertRaisesRegex(SystemExit, "klayout.exe needs pcb.dll"):
            self.package.libraries()

    def test_windows_stack_trace_libraries(self):
        self.put("klayout_lay.dll", "DbgHelp.dll PSAPI.DLL")
        self.package.libraries()
        self.assertEqual(set(self.package.programs), {Path("klayout_lay.dll")})

    def test_all_unresolved_imports(self):
        self.put("klayout_lay.dll", "dbghelp_extra.dll runtime.dll psapi2.dll")
        (self.package.msys / "ucrt64/bin/runtime.dll").write_text("unknown.dll")
        with self.assertRaises(SystemExit) as error:
            self.package.libraries()
        self.assertIn("klayout_lay.dll needs dbghelp_extra.dll", str(error.exception))
        self.assertIn("klayout_lay.dll needs psapi2.dll", str(error.exception))
        self.assertIn("runtime.dll needs unknown.dll", str(error.exception))

    def test_unknown_dependency(self):
        self.put("db_plugins/pcb.dll", "unknown.dll")
        self.put("lay_plugins/pcb_ui.dll", "pcb.dll")
        with self.assertRaisesRegex(SystemExit, "pcb.dll needs unknown.dll"):
            self.package.libraries()


if not unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(WindowsPackage)).wasSuccessful():
    raise RuntimeError("Windows package tests failed")
