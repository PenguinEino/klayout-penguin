#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Collect what every package of KLayout Penguin holds besides KLayout itself, see README.md.

    python3 penguin/package/collect.py OUT [--pdk DIR_OR_TAR_GZ] [--commit SHA] [--version TEXT]

OUT becomes the folder "klayout-penguin" of a package. Only the standard library of Python 3.9 is used.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
PDK_PARTS = ("LICENSE", "README.md", "ERRATA.md", "libs.tech", "libs.ref/tr1um_os_sc_11t/xschem")
OWN = ("LICENSE", "COPYRIGHT", "NOTICE.md", "LICENSES/*.txt", "penguin/start.py", "penguin/python/penguin/*.py",
       "penguin/python/penguin/icons/*.png", "penguin/python/penguin/practice/*", "penguin/xschem/*.tcl", "penguin/package/smoke.py",
       "penguin/package/examples/*")
# A file with the place of someone's checkout must not reach the users.
PRIVATE = re.compile(rb"/Users/[a-z]|/home/[a-z]|/nix/store/[0-9a-z]{32}|/private/tmp/|[A-Z]:\\Users\\")


def public(data, name):
    if match := PRIVATE.search(data):
        raise SystemExit(f"{name} names a private place: {match[0].decode()}…")


def public_notices(text):
    """Keep the same notices when building from a checkout or the published sources."""
    kept, inside = [], False
    for line in text.splitlines(keepends=True):
        marker = re.fullmatch(r"\s*<!--\s*(/?)internal\s*-->\s*", line)
        if marker:
            if bool(marker[1]) != inside:
                raise SystemExit("Unpaired internal marker in THIRD_PARTY.md")
            inside = not inside
        elif not inside:
            kept.append(line)
    if inside:
        raise SystemExit("Unclosed internal section in THIRD_PARTY.md")
    return "".join(kept)


def locked():
    """The PDK that the Nix environments and the test machine use."""
    nodes = json.loads((ROOT / "penguin/nix/flake.lock").read_text(encoding="utf-8"))["nodes"]
    return nodes["tr1um"]["locked"]


def download(lock):
    url = f"https://codeload.github.com/{lock['owner']}/{lock['repo']}/tar.gz/{lock['rev']}"
    print("Fetching", url, flush=True)
    with urllib.request.urlopen(url, timeout=120) as answer:
        return answer.read()


# A tree is {name: subtree}, (executable, bytes) for a file, or a str for the target of a link.

def from_tar(data):
    tree = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive:
            parts = PurePosixPath(member.name).parts[1:]  # GitHub puts everything into one folder.
            if not parts:
                continue
            folder = tree
            for part in parts[:-1]:
                folder = folder.setdefault(part, {})
            if member.isdir():
                folder.setdefault(parts[-1], {})
            elif member.issym():
                folder[parts[-1]] = member.linkname
            elif member.isfile():
                folder[parts[-1]] = bool(member.mode & 0o100), archive.extractfile(member).read()
            else:
                raise ValueError(f"Unexpected entry {member.name}")
    return tree


def from_folder(path):
    if path.is_symlink():
        return os.readlink(path)
    if path.is_dir():
        return {child.name: from_folder(child) for child in path.iterdir()}
    return bool(path.stat().st_mode & 0o100), path.read_bytes()


def nar_hash(tree):
    """The hash that flake.lock records: SHA-256 of the archive format of Nix."""
    state = hashlib.sha256()

    def put(*items):
        for item in items:
            data = item if isinstance(item, bytes) else item.encode()
            state.update(len(data).to_bytes(8, "little") + data + bytes(-len(data) % 8))

    def node(entry):
        put("(", "type")
        if isinstance(entry, dict):
            put("directory")
            for name in sorted(entry, key=str.encode):
                put("entry", "(", "name", name, "node")
                node(entry[name])
                put(")")
        elif isinstance(entry, str):
            put("symlink", "target", entry)
        else:
            executable, data = entry
            put("regular", *(("executable", "") if executable else ()), "contents", data)
        put(")")

    put("nix-archive-1")
    node(tree)
    return "sha256-" + base64.b64encode(state.digest()).decode()


def find(tree, path):
    """(place, entry) after links."""
    entry = tree
    for i, part in enumerate(path):
        entry = entry[part]
        if isinstance(entry, str):
            place = list(path[:i])
            for step in entry.split("/"):
                place = place[:-1] if step == ".." else [*place, step]
            return find(tree, (*place, *path[i + 1:]))
    return tuple(path), entry


def write_tree(tree, path, out):
    """Links become copies, because neither a zip nor every Windows account can hold a link."""
    path, entry = find(tree, path)
    if isinstance(entry, dict):
        out.mkdir(parents=True)
        for child in sorted(entry):
            write_tree(tree, (*path, child), out / child)
    else:
        public(entry[1], "/".join(path))
        out.write_bytes(entry[1])


def pdk(source, out):
    lock = locked()
    if source is None:
        tree = from_tar(download(lock))
    elif source.is_dir():
        tree = from_folder(source.resolve())
    else:
        tree = from_tar(source.read_bytes())
    found = nar_hash(tree)
    if found != lock["narHash"]:
        raise SystemExit(f"This is not TR-1um {lock['rev']}: {found} instead of {lock['narHash']}")
    out.mkdir(parents=True)
    for name in PDK_PARTS:
        write_tree(tree, name.split("/"), out / name)
    return lock


def git(*args):
    try:
        return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def own_files(out):
    for pattern in OWN:
        found = sorted(p for p in ROOT.glob(pattern) if p.is_file())
        if not found:
            raise SystemExit(f"Missing {pattern}")
        for path in found:
            data = path.read_bytes()
            public(data, path.relative_to(ROOT))
            target = out / path.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path, help="a folder that does not exist yet")
    parser.add_argument("--pdk", type=Path, help="TR-1um as a folder or a .tar.gz of GitHub, instead of a download")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--build-id", help="fingerprint of a trial build in place of the Git revision")
    source.add_argument("--commit", help="commit of these sources, where git cannot tell")
    parser.add_argument("--version", help="version of the package, else the date and the commit")
    args = parser.parse_args()
    if args.build_id:
        origin_line = f"build {args.build_id}"
        version = args.version or f"trial-{args.build_id[:12]}"
    else:
        commit = args.commit or git("rev-parse", "HEAD")
        if not commit:
            parser.error("Not a git checkout. Give --commit")
        changed = "" if args.commit else git("status", "--porcelain", "--untracked-files=no") and "+changes"
        date = (git("show", "-s", "--format=%cd", "--date=format:%Y.%m.%d", commit) or "0") if not args.version else ""
        version = args.version or f"{date}-{commit[:9]}{changed}"
        origin_line = f"commit {commit}{changed}"
    out = args.out.resolve()
    out.mkdir(parents=True)
    own_files(out)
    lock = pdk(args.pdk, out / "pdk" / "TR-1um")
    klayout = re.search(r'^KLAYOUT_VERSION="(.+)"', (ROOT / "version.sh").read_text(encoding="utf-8"), re.M)[1]
    origin = f"https://github.com/{lock['owner']}/{lock['repo']}"
    text = public_notices((ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8"))
    public(text.encode(), "THIRD_PARTY.md")
    (out / "THIRD_PARTY.md").write_text(text.rstrip() + f"""

## この配布物だけに入っている物

- `pdk/TR-1um`: [OpenSUSI TR-1um の PDK]({origin})、コミット `{lock['rev']}` の {"、".join(f"`{p}`" for p in PDK_PARTS)}。内容は変えていません（別名のリンクだけは写しにしました）。ライセンスは Apache-2.0 で、全文は `pdk/TR-1um/LICENSE` にあります。
- KLayout と一緒に動くライブラリ（Qt、Python、Ruby など）の一覧とライセンスは、`LICENSES` にあります。

上の表のファイル名は、KLayout Penguin のソースの中の場所です。配布物には、使う物だけが入っています。
""", encoding="utf-8")
    (out / "VERSION").write_text(f"KLayout Penguin {version}\n{origin_line}\nKLayout {klayout}\n"
                                 f"TR-1um {lock['rev']}\n", encoding="utf-8")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"KLayout Penguin {version}: {size / 1e6:.1f} MB in {out}")


if __name__ == "__main__":
    sys.exit(main())
