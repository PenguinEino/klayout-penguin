#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the Windows package from what build.sh and lock.py --unpack left.

    pack.py BUILD MSYS2 OUT [--pdk DIR_OR_TAR_GZ] [--commit SHA] [--version TEXT]

BUILD is the folder of build.sh, MSYS2 the folder of lock.py. OUT gets the folder "KLayout Penguin", and a .zip of it.
Every DLL in it has to come from KLayout or from a package whose license
is known, or belong to Windows. If not, this stops. Only the standard library of Python 3.10 is used.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile

HERE = Path(__file__).absolute().parent
sys.path.insert(0, str(HERE.parent))
import collect

NAME = "KLayout Penguin"
PREFIX = "mingw-w64-ucrt-x86_64-"
# What Windows 10 itself has. Anything else that is needed and not in the packages is an error.
SYSTEM = set("""advapi32 authz bcrypt comctl32 comdlg32 crypt32 d3d11 d3d12 d3d9 dbghelp dnsapi dwmapi dwrite dxgi gdi32
imagehlp imm32 iphlpapi kernel32 mpr ncrypt netapi32 ntdll ole32 oleaut32 propsys psapi rpcrt4 secur32 setupapi shcore
shell32 shlwapi user32 userenv usp10 uxtheme version winhttp winmm ws2_32 wtsapi32""".split())
QT_PLUGINS = ("platforms/qwindows.dll", "platforms/qoffscreen.dll", "styles/qmodernwindowsstyle.dll",
              "imageformats/qgif.dll", "imageformats/qico.dll", "imageformats/qjpeg.dll", "tls/qschannelbackend.dll")
# Without tests, installers and own windows. The modules need Tcl/Tk or ncurses, or are only there for tests.
PYTHON_WITHOUT = ("config-*", "ensurepip", "idlelib", "site-packages/*", "tkinter", "turtle.py", "turtledemo", "test",
                  # Build-time snapshot with the builder's userbase. At runtime sysconfig imports _sysconfigdata__win32_.py.
                  "_sysconfig_vars__win32_.json",
                  "__pycache__", "**/__pycache__", "curses", "_pyrepl", "pydoc_data", "venv", "EXTERNALLY-MANAGED",
                  *(f"lib-dynload/{name}.*" for name in ("_tkinter", "_curses", "_curses_panel", "_dbm", "_gdbm",
                    "readline", "_test*", "_xx*", "xx*", "_ctypes_test")))
RUBY_WITHOUT = ("bundler*", "irb*", "rdoc*", "mkmf.rb")
# PythonInterpreter imports pya from pymod. The built-in qt_helper macro also imports klayout.QtCore.
KLAYOUT_MODULES = ("tl", "db", "pya", "lay", "lib", "rdb", "pex")
QT_MODULES = ("QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtPrintSupport", "QtXml", "QtCore5Compat")
PYMOD = ("pymod/pya/__init__.py", "pymod/klayout/__init__.py", "pymod/klayout/db/pcell_declaration_helper.py",
         *(f"pymod/klayout/{module}/__init__.py" for module in KLAYOUT_MODULES),
         *(f"pymod/klayout/{module}core.pyd" for module in KLAYOUT_MODULES),
         *(f"pymod/klayout/{module}.pyd" for module in QT_MODULES))
# Where MSYS2 names no license, or that of a whole project instead of the DLL here, or leaves out the text.
# A text from the source of the same version has its SHA-256, so that a new version in packages.lock stops here.
LICENSES = {
    "bzip2": ("bzip2-1.0.6", []),
    "gettext-runtime": ("LGPL-2.1-or-later", []),  # libintl
    "gmp": ("LGPL-3.0-or-later OR GPL-2.0-or-later", ["ucrt64/share/licenses/qt6-base/LGPL-3.0-only.txt",
                                                      "ucrt64/share/licenses/qt6-base/GPL-3.0-only.txt"]),
    "icu": ("Unicode-3.0 AND others", ["ucrt64/share/icu/{version}/LICENSE"]),
    "libgit2": ("GPL-2.0-only WITH a linking exception", [
        "https://raw.githubusercontent.com/libgit2/libgit2/v{version}/COPYING "
        "e0938121c0554985fe17196ac38fc590d149268e9c46e0c0e7a2eae1354fae71"]),
    "libb2": ("CC0-1.0", []),
    "libiconv": ("LGPL-2.1-or-later", []),
    "libjpeg-turbo": ("IJG AND BSD-3-Clause", []),
    "libpng": ("libpng-2.0", []),
    "libyaml": ("MIT", [
        "https://raw.githubusercontent.com/yaml/libyaml/{version}/License "
        "c40112449f254b9753045925248313e9270efa36d226b22d82d4cc6c43c57f29"]),
    "ruby": ("Ruby OR BSD-2-Clause, AND others", []),
    "sqlite3": ("Public domain", []),
    "xz": ("0BSD", []),  # liblzma
}


def imported(path):
    """The DLLs that a program names, also those that it loads on their first use."""
    data = path.read_bytes()
    if data[:2] != b"MZ":
        raise SystemExit(f"{path.name} is not a Windows program")
    pe = struct.unpack_from("<I", data, 60)[0]
    sections, size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    if data[pe:pe + 6] != b"PE\0\0\x64\x86" or struct.unpack_from("<H", data, pe + 24)[0] != 0x20b:
        raise SystemExit(f"{path.name} is not an x64 program")
    table = [struct.unpack_from("<IIII", data, pe + 24 + size + 40 * i + 8) for i in range(sections)]

    def at(rva):
        return next(rva - start + raw for virtual, start, length, raw in table if start <= rva < start + length)

    names = []
    for entry, step, field in ((1, 20, 12), (13, 32, 4)):
        rva = struct.unpack_from("<I", data, pe + 24 + 112 + 8 * entry)[0]
        while rva and (name := struct.unpack_from("<I", data, at(rva) + field)[0]):
            begin = at(name)
            names.append(data[begin:data.index(b"\0", begin)].decode())
            rva += step
    return names


def graphical(path):
    data = path.read_bytes()
    return struct.unpack_from("<H", data, struct.unpack_from("<I", data, 60)[0] + 24 + 68)[0] == 2


def is_program(path):
    return path.suffix.lower() in (".dll", ".exe", ".pyd", ".so")


class Package:
    def __init__(self, build, msys, top):
        self.build, self.msys, self.top = build, msys, top
        self.owners = json.loads((msys / "owners.json").read_text(encoding="utf-8"))
        rows = json.loads((HERE / "packages.lock").read_text(encoding="utf-8"))
        self.repository = rows["repository"]
        self.packages = {row["name"]: row for row in rows["packages"]}
        self.programs = {}  # file in the package -> (package of MSYS2 or None for KLayout, name there)

    def put(self, source, target):
        """A file of KLayout, or one of MSYS2, which its package is recorded for."""
        out = self.top / target
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, out)
        if is_program(source):
            inside = source.relative_to(self.msys).as_posix() if self.msys in source.parents else None
            self.programs[Path(target)] = (self.owners[inside] if inside else None), inside

    def tree(self, source, target, without):
        skipped = {path for pattern in without for path in source.glob(pattern)}

        def copy(folder):
            for path in sorted(folder.iterdir()):
                if path not in skipped:
                    copy(path) if path.is_dir() else self.put(path, target / path.relative_to(source))
        copy(source)

    def libraries(self):
        """Bring missing runtime DLLs beside the executable."""
        there = {path.name.lower(): path for path in (self.msys / "ucrt64/bin").glob("*.dll")}
        have = {path.name.lower() for path in self.programs if path.parent == Path(".")}
        # ApplicationBase::init_app loads db_plugins with LoadLibraryW before loading lay_plugins.
        db_plugins = {path.name.lower() for path in self.programs if path.parent == Path("db_plugins")}
        queue = list(self.programs)
        missing = set()
        while queue:
            path = queue.pop()
            for name in map(str.lower, imported(self.top / path)):
                if path.parent == Path("lay_plugins") and name in db_plugins:
                    continue
                if name in have or name.startswith(("api-ms-win-", "ext-ms-win-")) or name == "winspool.drv" \
                        or name.removesuffix(".dll") in SYSTEM:
                    continue
                if name not in there:
                    missing.add(f"{path} needs {name}")
                    continue
                have.add(name)
                self.put(there[name], Path(there[name].name))
                queue.append(Path(there[name].name))
        if missing:
            raise SystemExit("Unresolved DLL imports:\n" + "\n".join(sorted(missing)))


def python_bindings(package):
    for name in PYMOD:
        source = package.build / name
        if not source.is_file():
            raise SystemExit(f"Missing KLayout Python binding {name}")
        package.put(source, Path(name))


def assemble(package):
    build, ucrt = package.build, package.msys / "ucrt64"
    package.put(build / "klayout.exe", Path(NAME + ".exe"))
    if not graphical(package.top / (NAME + ".exe")):
        raise SystemExit("klayout.exe is not a GUI executable")
    for pattern in ("klayout_*.dll", "db_plugins/*.dll", "lay_plugins/*.dll"):
        found = sorted(build.glob(pattern))
        if not found:
            raise SystemExit(f"No {pattern} in {build}")
        for path in found:
            package.put(path, path.relative_to(build))
    python_bindings(package)
    for name in QT_PLUGINS:
        package.put(ucrt / "share/qt6/plugins" / name, Path("plugins", name))
    (package.top / "qt.conf").write_text("[Paths]\nPrefix = .\nPlugins = plugins\n", encoding="utf-8")
    python, = (ucrt / "lib").glob("python3.*")
    package.tree(python, Path("klayout-penguin/python/lib", python.name), PYTHON_WITHOUT)
    ruby, = (ucrt / "lib/ruby").glob("[0-9]*")
    ruby_dir = Path("lib/ruby", ruby.name)
    package.tree(ruby, ruby_dir, RUBY_WITHOUT)
    # The LVS deck uses Gem::Version. The EXE lives beside the DLLs, not in MSYS2's bin/.
    config, = (package.top / ruby_dir).glob("*/rbconfig.rb")
    for file in ("rubygems.rb", "rubygems/version.rb"):
        if not (package.top / ruby_dir / file).is_file():
            raise SystemExit(f"Missing RubyGems file {file}")
    paths = [ruby_dir, config.parent.relative_to(package.top)]
    (package.top / ".ruby-paths.txt").write_text(
        "[" + ", ".join(f"combine(inst_path, '{p.as_posix()}')" for p in paths) + "]\n", encoding="utf-8")
    package.libraries()


def qt_parts(package, out):
    """The licenses of the Qt files, and of what others wrote in them, from the SBOM files that Qt ships."""
    wanted = {name for owner, name in package.programs.values() if owner and owner.startswith(PREFIX + "qt6-")}
    texts = {}
    for document in sorted((package.msys / "ucrt64/share/qt6/sbom").glob("*.spdx")):
        text = document.read_text(encoding="utf-8")
        depends, queue = {}, set()
        for one, other in re.findall(r"^Relationship: (\S+) DEPENDS_ON (\S+)", text, re.M):
            depends.setdefault(one, set()).add(other)
        for block in re.split(r"\n(?=FileName: )", text)[1:]:
            name = "ucrt64/" + re.match(r"FileName: \./(.+)", block)[1]
            if name in wanted:
                license = re.search(r"^LicenseConcluded: (.+)", block, re.M)[1]
                if "LGPL-3.0-only" not in license:
                    raise SystemExit(f"{name} of Qt is not under the LGPL: {license}")
                wanted.remove(name)
                queue.add(re.search(r"^Relationship: (\S+) CONTAINS ", block, re.M)[1])
        seen = set()
        while queue:
            one = queue.pop()
            seen.add(one)
            queue |= depends.get(one, set()) - seen
        for block in re.split(r"\n(?=PackageName: )", text)[1:]:
            if "qt_attribution.json" in block and re.search(r"^SPDXID: (\S+)", block, re.M)[1] in seen:
                note = dict(re.findall(r"^ +([A-Z][A-Za-z ]+): (.*)$", block, re.M))
                field = dict(re.findall(r"^(Package\w+): (.*)$", block, re.M))
                title = note.get("Name", field["PackageName"])
                copyright = re.search(r"^PackageCopyrightText: (?:<text>)?(.*?)(?:</text>)?\n(?=[A-Z]\w+: )", block, re.M | re.S)
                texts[title] = (f"{title}\n{note.get('Qt usage', '')}\nLicense: {field['PackageLicenseConcluded']}\n"
                                f"From: {field['PackageDownloadLocation']}\n\n{copyright[1] if copyright else ''}\n")
    if wanted:
        raise SystemExit(f"The SBOM of Qt does not know {sorted(wanted)}")
    line = "\n" + "=" * 100 + "\n"
    (out / "third-party.txt").write_text(
        "Parts by others inside of the Qt libraries of this package, from the SBOM files of Qt.\n"
        "The texts of the licenses are in the files beside this one.\n"
        + line + line.join(texts[title] for title in sorted(texts, key=str.lower)), encoding="utf-8")
    print(len(texts), "parts by others in Qt")


def licenses(package, share):
    used = {}
    for path, (owner, _) in package.programs.items():
        used.setdefault(owner, []).append(path)
    ours, table = used.pop(None), []
    sources, unknown = {}, []
    for owner, paths in used.items():
        row, name = package.packages[owner], owner.removeprefix(PREFIX)
        version, base = row["version"], row["base"]
        out = share / "LICENSES" / name
        out.mkdir(parents=True)
        license, extra = LICENSES.get(name, (" AND ".join(x.removeprefix("spdx:") for x in row["license"]), []))
        if name.startswith("qt6-"):
            license = "LGPL-3.0-only"
        # Packages that are made together often keep the text in only one of them.
        together = {n for n, other in package.packages.items() if other["base"] == base}
        texts = [n for n, by in package.owners.items() if n.startswith("ucrt64/share/licenses/") and by == owner] or \
                [n for n, by in package.owners.items() if n.startswith("ucrt64/share/licenses/") and by in together]
        for text in texts:
            if "Commercial" not in text and not text.endswith(".inc"):
                shutil.copyfile(package.msys / text, out / Path(text).name)
        for text in extra:
            text = text.format(version=version.rsplit("-", 1)[0])
            if text.startswith("https://"):
                url, sha256 = text.split()
                with urllib.request.urlopen(url, timeout=120) as answer:
                    data = answer.read()
                if hashlib.sha256(data).hexdigest() != sha256:
                    raise SystemExit(f"{url} is not the text that was read for {name}")
            else:
                url, data = text, (package.msys / text).read_bytes()
            (out / Path(url).with_suffix(".txt").name).write_bytes(data)
        if name == "qt6-base":
            qt_parts(package, out)
        if not license or "custom" in license.lower() or not any(out.iterdir()):
            unknown.append(f"{name} {version}: {license!r}, for {paths[0].name}")
        table.append((name, version, license, paths))
        sources[f"{base}-{version}"] = f"{package.repository.rsplit('/', 2)[0]}/sources/{base}-{version}.src.tar.zst"
    if unknown:
        raise SystemExit("No license or no text of it:\n" + "\n".join(unknown))
    # LStream links both runtimes statically, so neither appears in the DLL imports.
    runtime = collect.ROOT / "src/plugins/streamers/lstream/runtime"
    notice = (runtime / "capnp/LICENSE").read_bytes()
    if not notice.strip() or notice != (runtime / "kj/LICENSE").read_bytes():
        raise SystemExit("Review the licenses of Cap'n Proto and KJ before packaging LStream")
    (share / "LICENSES/CapnProto-KJ.txt").write_bytes(notice)
    lines = ["| 部品 | ライセンス | ファイル |", "| --- | --- | --- |",
             f"| KLayout Penguin | GPL-3.0-or-later | {len(ours)} 個（`{NAME}.exe`、`klayout_*.dll`、`db_plugins`、`lay_plugins`、`pymod`） |",
             "| Cap'n Proto と KJ | [MIT](LICENSES/CapnProto-KJ.txt) | `db_plugins` の LStream に静的リンク |"]
    for name, version, license, paths in sorted(table):
        shown = "、".join(f"`{p.as_posix()}`" for p in sorted(paths)) if len(paths) <= 4 else \
            f"{len(paths)} 個（`{Path(os.path.commonpath(paths)).as_posix()}` の中）"
        lines.append(f"| {name} {version} | {license} | {shown} |")
    (share / "LIBRARIES.md").write_text("""# 同梱したライブラリ

ライセンスの全文は `LICENSES` にあります。MSYS2 の部品は、同梱したファイルから一覧を作り、部品ごとにフォルダーを分けました。

""" + "\n".join(lines) + """

Qt は変更せずに、LGPL の 3 版で使っています。別の DLL なので、同じ版の Qt に差し替えられます。Qt の中に入っているほかの人の部品は `LICENSES/qt6-base/third-party.txt` にあります。GPL だけで配られている Qt の部品は入っていません。

## 元にした物

公開ソースのコミットを指定した場合は `VERSION` に記録します。ほかの物は MSYS2 のパッケージから取り、変更していません。ソースと作り方は次の所にあります。

""" + "\n".join(f"- <{url}>" for _, url in sorted(sources.items())) + "\n", encoding="utf-8")


def private(package):
    """No file may tell by whom it was built. The makers of the ready parts left their own folders in them."""
    names = {str(Path.home()), Path.home().as_posix()}
    repository = os.environ.get("GITHUB_REPOSITORY", "").split("/")[-1]
    if repository.endswith("-private"):
        names.add(repository)
    home = b"|".join(re.escape(name.encode(enc)) for name in names for enc in ("utf-8", "utf-16-le"))
    bad = []
    for file in package.top.rglob("*"):
        if not file.is_file():
            continue
        path = file.relative_to(package.top)
        data = file.read_bytes()
        if re.search(home, data):
            bad.append(str(path))
            continue
        # The manual of KLayout has examples with folders of its author.
        if (path in package.programs and not package.programs[path][0] and path.name != "klayout_doc.dll"
                and collect.PRIVATE.search(data)):
            bad.append(str(path))
    return bad


README = """KLayout Penguin {version}  (Windows 10 / 11, 64-bit)

ZIP 全体を展開し、「KLayout Penguin.exe」をダブルクリックします。署名はありません。
File → New Layout で新しい図を作ると、保存する前から TR-1um の吸着と DRC が使えます。
Python、Ruby、TR-1um の PDK は同梱しています。サンプルは klayout-penguin/penguin/package/examples/INV_X1.gds です。

Extract the entire ZIP and double-click "KLayout Penguin.exe". This build is unsigned.
Use File → New Layout for TR-1um snapping and DRC before saving. Python, Ruby and the TR-1um PDK are included.
The example is in klayout-penguin/penguin/package/examples/INV_X1.gds.

このフォルダーは好きな所に置けますが、使い始めた後は動かさないでください。
設定は、ユーザーのフォルダーの .klayout-penguin に入ります。ほかの KLayout の設定やファイルの関連付けは変えません。
Put this folder anywhere, but leave it there once you use it. The settings are in .klayout-penguin in your user folder.
The settings of another KLayout and the file associations stay as they are.

回路図（.sch）を読むには、Xschem が別に要ります。
Reading schematics (.sch) needs Xschem, which is not included.

ライセンス / Licenses:  klayout-penguin (LICENSE, THIRD_PARTY.md, LIBRARIES.md, LICENSES)
"""


def archive(top, target):
    """The same files give the same .zip."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for path in sorted(p for p in top.rglob("*") if p.is_file()):
            entry = zipfile.ZipInfo(path.relative_to(top.parent).as_posix(), (2026, 1, 1, 0, 0, 0))
            entry.compress_type, entry.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            out.writestr(entry, path.read_bytes())


def build_id(build):
    """Identify a trial without embedding the revision of a local checkout."""
    state = hashlib.sha256()
    for root, patterns in ((build, ("klayout.exe", "klayout_*.dll", "db_plugins/*.dll", "lay_plugins/*.dll", *PYMOD)),
                           (collect.ROOT, (*collect.OWN, "penguin/nix/flake.lock", "penguin/package/windows/packages.lock"))):
        for pattern in patterns:
            for path in sorted(p for p in root.glob(pattern) if p.is_file()):
                state.update(path.relative_to(root).as_posix().encode() + b"\0")
                state.update(hashlib.sha256(path.read_bytes()).digest())
    return state.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("build", type=Path)
    parser.add_argument("msys", type=Path)
    parser.add_argument("out", type=Path, help="a folder that does not exist yet")
    parser.add_argument("--commit", help="commit of the public sources, otherwise record a build ID")
    parser.add_argument("--version")
    parser.add_argument("--pdk", type=Path, help="use the original GitHub tar.gz on Windows to preserve modes and links")
    args = parser.parse_args()
    if args.commit and not re.fullmatch(r"[0-9a-fA-F]{7,40}", args.commit):
        parser.error("--commit must be a public commit SHA")
    more = ["--commit", args.commit] if args.commit else ["--build-id", build_id(args.build)]
    if args.version:
        if not re.fullmatch(r"[a-zA-Z0-9_.+-]+", args.version):
            parser.error("Use a file name without spaces as the version")
        more.extend(["--version", args.version])
    if args.pdk:
        more.extend(["--pdk", str(args.pdk)])
    out = args.out.resolve()
    top = out / NAME
    share = top / "klayout-penguin"
    out.mkdir(parents=True)
    top.mkdir()
    subprocess.run([sys.executable, str(HERE.parent / "collect.py"), str(share), *more], check=True)
    version = (share / "VERSION").read_text(encoding="utf-8").split("\n")[0].rsplit(" ", 1)[1]
    package = Package(args.build.resolve(strict=True), args.msys.resolve(strict=True), top)
    assemble(package)
    licenses(package, share)
    (top / "README.txt").write_text(README.format(version=version), encoding="utf-8-sig", newline="\r\n")
    if bad := private(package):
        raise SystemExit("Private places:\n" + "\n".join(bad))
    longest = max((p.relative_to(top).as_posix() for p in top.rglob("*")), key=len)
    print(f"{len(package.programs)} programs and libraries, longest name {len(longest)}: {longest}")
    name = f"klayout-penguin-{version}-windows-x64"
    archive(top, out / f"{name}.zip")
    for path in sorted(out.glob("klayout-penguin-*")):
        print(f"{path.stat().st_size / 1e6:.1f} MB  {path.name}")


if __name__ == "__main__":
    main()
