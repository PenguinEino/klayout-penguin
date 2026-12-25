# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage and verify both project files before replacing an export."""
import errno
from pathlib import Path
import os
import re
import tempfile
from types import SimpleNamespace

from . import explain_layout, rebuild, schematic
from .tech import PDK_METADATA, current, pya
from .wording import say


_GENERATED = re.compile(r"_pg\d+_")  # Device cells that an earlier version made, and that nothing uses any more.


def sidecar(path):
    return Path(str(path) + ".penguin.json")


def _bindings(ed):
    """The digest and the positions for the sidecar, also of a layout that lacks some objects."""
    if explain_layout.Terminals(ed.top, ed.project).faults:
        return rebuild.complete(ed)
    return schematic._binding_digest(ed.top, ed.project), rebuild.record(ed)


def follow(path, project, places, live=None):
    """Write the sidecar beside a layout that KLayout saved itself.

    It describes the file, not the design on display, so that Attach finds what it
    expects. live is that design, if still open: another program can write the file too.
    """
    layout = pya.Layout()
    layout.read(str(path))
    top = layout.cell(project["cell"])
    if top is None or current(top).name != project["pdk"]:
        raise ValueError(say("保存したファイルに、回路図のトップセルか PDK の名前がありません",
                             "The saved file lacks the schematic's top cell or its PDK name"))
    digest, places = _bindings(SimpleNamespace(top=top, project=project, places=places, parent=None))
    if live is not None and _bindings(live)[0] != digest:
        raise ValueError(say("保存したファイルが、表示しているレイアウトと違います",
                             "The saved file differs from the layout on display"))
    schematic.save(sidecar(path), project, top, places, digest)


def left_out(ed):
    """Other top cells with shapes. An export has only the design, while File > Save writes them too."""
    return sorted(c.name for c in ed.top.layout().top_cells() if c.cell_index() != ed.top.cell_index()
                  and not c.is_proxy() and not c.bbox().empty() and not _GENERATED.search(c.name))


def export(ed, path):
    ed.fresh(allow_repair=ed.free)
    path = Path(path).expanduser().absolute()
    if path.suffix.lower() not in (".gds", ".oas"):
        raise ValueError(say("ファイル名の最後に .gds か .oas を付けてください",
                             "End the file name with .gds or .oas"))
    if not ed.project and sidecar(path).exists():
        raise ValueError("Choose a new filename. This layout has an existing schematic binding.")
    if ed.parent:
        raise ValueError("Export the top cell to preserve hierarchy and bindings")
    if path.parent.is_dir() and not os.access(path.parent, os.W_OK):  # Name the folder, not the one made in it.
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path.parent))
    with tempfile.TemporaryDirectory(prefix=".penguin-export-", dir=path.parent) as folder:
        staging = Path(folder) / path.name
        if ed.tech is current():
            ed.top.write(str(staging))
        else:
            # Preserve the process without changing the live layout or Undo history.
            trial = pya.Layout()
            trial.assign(ed.top.layout())
            trial.add_meta_info(pya.LayoutMetaInfo(PDK_METADATA, ed.tech.name, "", True))
            trial.cell(ed.top.cell_index()).write(str(staging))
            reopened = pya.Layout()
            reopened.read(str(staging))
            if current(reopened.top_cell()) is not ed.tech:
                raise ValueError("Export lost the design PDK")
        files = [(staging, path)]
        if ed.project:
            damaged = ed.free and bool(explain_layout.Terminals(ed.top, ed.project).faults)
            digest, places = rebuild.complete(ed) if damaged else (None, rebuild.record(ed))
            schematic.save(sidecar(staging), ed.project, ed.top, places, digest)
            # Catch lost stream properties, changed IDs, stale schematic or
            # serialization failure while the old design is still untouched.
            reopened = pya.Layout()
            reopened.read(str(staging))
            try:
                restored = schematic.load(sidecar(staging), reopened.top_cell())
            except (ValueError, RuntimeError) as exc:
                if not damaged:
                    raise
                restored, _ = rebuild.reopen(sidecar(staging), reopened.top_cell(), exc)
            if restored != ed.project:
                raise ValueError("Exported bindings changed during readback")
            files.append((sidecar(staging), sidecar(path)))
        ed.fresh(allow_repair=ed.free)
        backups = []
        published = []
        try:
            for n, (src, dst) in enumerate(files):
                if dst.is_symlink() or (dst.exists() and not dst.is_file()):
                    raise ValueError(f"Not a regular export file: {dst}")
                if dst.exists():
                    backup = Path(folder) / f"previous-{n}"
                    os.link(dst, backup)
                    backups.append((backup, dst))
                src.replace(dst)
                published.append(dst)
        except BaseException:
            for dst in reversed(published):
                backup = next((src for src, name in backups if name == dst), None)
                if backup is None:
                    dst.unlink(missing_ok=True)
                else:
                    backup.replace(dst)
            raise
