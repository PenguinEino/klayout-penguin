#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose the MSYS2 packages of one day, and write their names and hashes to packages.lock.

    lock.py 2026-10-19 [ruby=3.4.9-1 ...]     # writes packages.lock beside this file
    lock.py --unpack <folder>                 # checks the hashes and unpacks the locked packages

MSYS2 keeps every old package, but its index names only the newest. The packages of one day fit together,
because MSYS2 rebuilds what depends on a changed library. Needs tar and zstd, no MSYS2.
PENGUIN_MSYS_MIRROR names a faster place for the same files, such as https://<mirror>/msys2/mingw/ucrt64/.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
import urllib.request

REPO = "https://repo.msys2.org/mingw/ucrt64/"
PREFIX = "mingw-w64-ucrt-x86_64-"
# What building and packing need. Everything else follows from their dependencies.
ROOTS = ("gcc", "ccache", "make", "qt6-base", "qt6-5compat", "python", "ruby", "libgit2", "zlib")
MIRROR = os.environ.get("PENGUIN_MSYS_MIRROR", REPO)
HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("PENGUIN_MSYS_CACHE", Path.home() / ".cache/klayout-penguin/msys2"))


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "package-lock"}), timeout=120) as reply:
        return reply.read()


def package(file, sha256=None):
    path = CACHE / file
    if not path.is_file():
        CACHE.mkdir(parents=True, exist_ok=True)
        staged = path.with_name(path.name + f".{os.getpid()}.part")
        staged.write_bytes(fetch(MIRROR + urllib.parse.quote(file)))
        staged.replace(path)
    found = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha256 and found != sha256:
        sys.exit(f"{file}: expected {sha256}, found {found}")
    return path, found


def tar(path, *args):
    if os.name == "nt":  # The tar of Windows reads zstd itself. Not the one of Git, which may come first in PATH.
        program = Path(os.environ["SystemRoot"]) / "System32/tar.exe"
        return subprocess.run([str(program), args[0], str(path), *args[1:]], check=True, stdout=subprocess.PIPE).stdout
    # Not tar --zstd: the tar of macOS leaves its zstd too early and then reports an error.
    data = subprocess.run(["zstd", "-dcq", str(path)], check=True, stdout=subprocess.PIPE).stdout
    return subprocess.run(["tar", args[0], "-", *args[1:]], check=True, input=data, stdout=subprocess.PIPE).stdout


def info(path):
    text = tar(path, "-xOf", ".PKGINFO").decode()
    fields = {}
    for line in text.splitlines():
        key, found, value = line.partition(" = ")
        if found and not line.startswith("#"):
            fields.setdefault(key, []).append(value)
    return fields


def bare(name):
    return re.split("[<>=]", name)[0]


def choose(day, wanted):
    """name -> file of the newest upload not after that day."""
    rows = re.findall(r'href="([^"]+\.pkg\.tar\.zst)".*?(\d\d-\w{3}-\d{4} \d\d:\d\d)', fetch(REPO).decode())
    chosen = {}
    for link, date in rows:
        file = urllib.parse.unquote(link)
        name, version, release, _ = file.rsplit("-", 3)
        at = datetime.strptime(date, "%d-%b-%Y %H:%M")
        short = name.removeprefix(PREFIX)
        if short in wanted:
            if wanted[short] != f"{version}-{release}":
                continue
        elif at.date() > day:
            continue
        if name not in chosen or at > chosen[name][0]:
            chosen[name] = at, file
    return {name: file for name, (_, file) in chosen.items()}


def lock(day, wanted):
    files = choose(day, wanted)
    found, provided = {}, {}
    pending = [PREFIX + r for r in ROOTS]
    with ThreadPoolExecutor(8) as pool:
        while pending:
            names = sorted({n for n in pending if n not in found and n not in provided})
            absent = [n for n in names if n not in files]
            names = [n for n in names if n in files]
            pending = []
            for name, (path, sha) in zip(names, pool.map(lambda n: package(files[n]), names)):
                fields = info(path)
                found[name] = dict(name=name, file=files[name], sha256=sha, version=fields["pkgver"][0],
                                   license=fields.get("license", []), url=fields.get("url", [""])[0],
                                   base=fields.get("pkgbase", [name])[0])
                provided.update((bare(p), name) for p in fields.get("provides", ()))
                pending += [bare(d) for d in fields.get("depend", ())]
            for name in absent:  # A virtual package, which another one of the set may provide.
                if name not in provided:
                    if not names:
                        sys.exit(f"Nothing provides {name}. Add its provider to ROOTS.")
                    pending.append(name)
    data = dict(repository=REPO, day=str(day), packages=[found[n] for n in sorted(found)])
    (HERE / "packages.lock").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(len(found), "packages")


def unpack(folder):
    """The files of MSYS2 without pacman. owners.json tells which package a file came from."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = json.loads((HERE / "packages.lock").read_text(encoding="utf-8"))["packages"]

    def one(row):
        path, _ = package(row["file"], row["sha256"])
        tar(path, "-xf", "-C", str(folder), "--exclude", ".[A-Z]*")  # Not the records of pacman.
        return [n for n in tar(path, "-tf").decode().splitlines() if n.startswith("ucrt64/") and not n.endswith("/")]

    with ThreadPoolExecutor(8) as pool:
        owners = {name: row["name"] for row, names in zip(rows, pool.map(one, rows)) for name in names}
    (folder / "owners.json").write_text(json.dumps(owners), encoding="utf-8")
    print(len(rows), "packages,", len(owners), "files in", folder)


if __name__ == "__main__":
    if sys.argv[1] == "--unpack":
        unpack(Path(sys.argv[2]))
    else:
        lock(datetime.strptime(sys.argv[1], "%Y-%m-%d").date(), dict(a.split("=") for a in sys.argv[2:]))
