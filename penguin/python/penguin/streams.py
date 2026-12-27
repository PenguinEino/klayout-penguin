# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage and verify both project files before replacing an export."""
import errno
from pathlib import Path
import os
import re
import shutil
import stat
import tempfile
from types import SimpleNamespace

from . import explain_layout, rebuild, schematic, system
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


def _existing(path):
    """Only a missing file can be replaced without first saving a copy."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise ValueError(f"Not a regular export file: {path}")
    return True


def export(ed, path):
    ed.fresh(allow_repair=ed.free)
    path = Path(path).expanduser().absolute()
    if path.suffix.lower() not in (".gds", ".oas"):
        raise ValueError(say("ファイル名の最後に .gds か .oas を付けてください",
                             "End the file name with .gds or .oas"))
    if not ed.project and _existing(sidecar(path)):
        raise ValueError("Choose a new filename. This layout has an existing schematic binding.")
    if ed.parent:
        raise ValueError("Export the top cell to preserve hierarchy and bindings")
    if path.parent.is_dir() and not os.access(path.parent, os.W_OK):  # Name the folder, not the one made in it.
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path.parent))
    # No automatic cleanup: if rollback itself fails this folder may hold
    # the only copy of a user's original layout.
    folder = Path(tempfile.mkdtemp(prefix=".penguin-export-", dir=path.parent))
    preserve = False
    try:
        staging = folder / path.name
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
        # Check and back up both destinations before changing either one.
        prepared = [(src, dst, folder / f"previous-{n}" if _existing(dst) else None)
                    for n, (src, dst) in enumerate(files)]
        for _, dst, backup in prepared:
            if backup is not None:
                system.keep(dst, backup)
        published = []
        try:
            for src, dst, backup in prepared:
                system.replace(src, dst)
                published.append((dst, backup))
        except BaseException as cause:
            preserve = True
            failures = []
            for target, backup in reversed(published):
                try:
                    if backup is None:
                        system.unlink(target)
                    else:
                        system.replace(backup, target)
                except OSError as exc:
                    if backup is None:
                        note = say(f"新しい {target} を削除できません", f"Could not remove the new file {target}")
                    else:
                        note = say(f"{target} を元に戻せません。元のファイルの控えは {backup} です",
                                   f"Could not restore {target}. The original is at {backup}")
                    failures.append(f"{note} ({exc})")
            if failures:
                raise OSError(say(f"{dst} の書き出しに失敗しました。レイアウトと回路図の対応を確認してください",
                                  f"Export failed for {dst}. Check the layout and its schematic binding")
                              + " · " + " · ".join(failures)) from cause
            preserve = False
            raise
    finally:
        if not preserve:
            shutil.rmtree(folder)
