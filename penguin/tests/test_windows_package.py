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

    def test_python_bindings(self):
        root = self.package.build / "pymod"
        wrappers = ("pya/__init__.py", "klayout/__init__.py", "klayout/pya/__init__.py", "klayout/tl/__init__.py",
                    "klayout/db/__init__.py", "klayout/db/pcell_declaration_helper.py", "klayout/lay/__init__.py",
                    "klayout/lib/__init__.py", "klayout/rdb/__init__.py", "klayout/pex/__init__.py")
        extensions = ("tlcore", "dbcore", "pyacore", "laycore", "libcore", "rdbcore", "pexcore",
                      "QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtPrintSupport", "QtXml", "QtCore5Compat")
        for name in wrappers:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(name)
        for name in extensions:
            (root / "klayout" / (name + ".pyd")).write_text("runtime.dll")
        (root / "pya/Makefile").touch()
        (self.package.msys / "ucrt64/bin/runtime.dll").write_text("kernel32.dll")
        pack.python_bindings(self.package)
        self.package.libraries()
        out = self.package.top / "pymod"
        for name in wrappers:
            self.assertEqual((out / name).read_text(), name)
        self.assertFalse((out / "pya/Makefile").exists())
        for name in extensions:
            self.assertEqual(self.package.programs[Path(f"pymod/klayout/{name}.pyd")], (None, None))
        self.assertTrue((self.package.top / "runtime.dll").is_file())
        for name in ("pya/__init__.py", "klayout/db/pcell_declaration_helper.py", "klayout/pyacore.pyd",
                     "klayout/QtCore.pyd", "klayout/lay/__init__.py"):
            source = root / name
            source.unlink()
            with self.assertRaisesRegex(SystemExit, name):
                pack.python_bindings(self.package)
            source.touch()

    def test_ruby_syntax_suggest(self):
        ruby = self.package.msys / "ucrt64/lib/ruby/3.4.0"
        (ruby / "syntax_suggest").mkdir(parents=True)
        (ruby / "syntax_suggest.rb").touch()
        (ruby / "syntax_suggest/core_ext.rb").touch()
        self.package.tree(ruby, Path("ruby"), pack.RUBY_WITHOUT)
        self.assertTrue((self.package.top / "ruby/syntax_suggest.rb").is_file())
        self.assertTrue((self.package.top / "ruby/syntax_suggest/core_ext.rb").is_file())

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
