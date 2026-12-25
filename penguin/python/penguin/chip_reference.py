# SPDX-License-Identifier: GPL-3.0-or-later
"""The schematic of a framed chip, as the reference of the official LVS deck.

Penguin cannot edit the ESD devices of the PDK frames, so such a sheet is not a
Penguin project. This only writes the netlist that Xschem exports for LVS, with
the expressions evaluated. The deck alone decides whether it matches.
"""
from pathlib import Path
import subprocess
import tempfile

from . import programs, schematic_spice as spice, steady_export
from .wording import say


def beside(ed):
    """The sheet named after the top cell, in the folder of the layout."""
    name = ed.view.active_cellview().filename()
    path = Path(name).parent / (ed.top.name + ".sch") if name else None
    return path if path and path.is_file() else None


def _export(source):
    with tempfile.TemporaryDirectory(prefix="penguin-chip-") as folder:
        result = subprocess.run(programs.xschem(source.parent, "-x", "-q", "-n", "-s", "-o", folder,
                                                "--tcl", "set lvs_netlist 1", str(source)),
                                cwd=source.parent, env=programs.xschem_environment(),
                                capture_output=True, text=True, timeout=45)
        output = Path(folder) / (source.stem + ".spice")
        # 10 reports ERC remarks, such as the open inputs of an unused pad. The netlist is complete.
        if result.returncode not in (0, 10) or not output.is_file():
            raise ValueError(say(f"Xschem が {source.name} を書き出せませんでした: ", f"Xschem failed on {source.name}: ")
                             + (result.stderr + result.stdout)[-300:])
        text = output.read_text(encoding="utf-8")
        return text, spice.sources(text)


def flatten(text, top, models):
    """Numbers instead of expressions. Refuse everything the deck would skip or misread."""
    if "IS MISSING" in text:
        raise ValueError(say("記号のファイルが見つからない部品があります", "The symbol file of a part is missing"))
    defs, outside = spice.parse(text)
    unread = [line for line in outside if not spice.is_global(line)]
    if unread:
        raise ValueError(say(f"対応していない行: {unread[0]}", f"unsupported line: {unread[0]}"))
    if top not in defs:
        raise ValueError(say(f"回路図に {top} がありません", f"The schematic has no {top}"))
    lines = []
    for name, (ports, defaults, rows) in defs.items():
        if defaults:
            raise ValueError(say(f"{name}: 寸法を引数で受け取るブロックには対応していません",
                                 f"{name}: blocks with parameters are not supported"))
        params = {}
        for row in rows:
            pos, args = spice.split(row)
            if pos[0].lower() == ".param":
                params.update(args)
        lines.append(" ".join([".subckt", name, *ports]))
        used = set()
        for row in rows:
            pos, args = spice.split(row)
            if pos[0].lower() == ".param":
                continue
            if pos[0].casefold() in used:
                raise ValueError(say(f"{name}: 名前 {pos[0]} の部品が 2 つあります", f"{name}: two parts named {pos[0]}"))
            used.add(pos[0].casefold())
            block = pos[-1] in defs
            if (pos[0].startswith(".") or not block and pos[-1].upper() not in models
                    or block and (args or len(pos) - 2 != len(defs[pos[-1]][0]))):
                raise ValueError(say(f"{name}/{pos[0]}: 対応していない素子 {pos[-1]}",
                                     f"{name}/{pos[0]}: unsupported device {pos[-1]}"))
            lines.append(" ".join(pos + [f"{k}={spice.number(v, params):.14g}" for k, v in args.items()]))
        lines.append(".ends")
    return "\n".join([*lines, *outside]) + "\n"


def read(source, top, models):
    """(netlist, {file it came from: hash})"""
    source = Path(source).resolve(strict=True)
    text, files = steady_export.run(source, lambda: _export(source))
    return flatten(text, top, models), {f: sha for f, sha in files.items() if sha}


def missing_ports(reference, extracted, top):
    """A pin that the extraction dropped. The deck may still call this a match."""
    found = {name.casefold() for name in spice._circuits(extracted).get(top, ((),))[0]}
    return sorted(name for name in spice._circuits(reference)[top][0] if name.casefold() not in found)
