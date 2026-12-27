# SPDX-License-Identifier: GPL-3.0-or-later
"""Fault injection between stream and sidecar publication, followed by reattach."""
import errno
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import pya
from penguin import schematic, streams, system, ui, verify, wording


def refuse(fn, kind=ValueError):
    try:
        fn()
    except kind:
        return
    raise AssertionError("Unsafe export or corrupted binding accepted")


panel = ui.panel
panel.demo()
ed = panel.ed
origin = verify.revision(ed.top)


def denied(editor, target, blocked):
    """A failed metadata read must stop the export before either file changes."""
    meta = streams.sidecar(target)
    old = target.read_bytes(), meta.read_bytes()
    lstat, replace = Path.lstat, Path.replace

    def unreadable(self):
        if self == blocked:
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return lstat(self)

    def checked(self, dest):
        assert dest not in (target, meta), dest
        return replace(self, dest)

    with (patch.object(Path, "lstat", unreadable), patch.object(Path, "replace", checked),
          patch.object(system, "keep", side_effect=AssertionError("Premature backup"))):
        refuse(lambda: streams.export(editor, target), PermissionError)
    assert (target.read_bytes(), meta.read_bytes()) == old


def failed_rollback(fmt, copy):
    """The old binding and then the already published layout are both held open."""
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / ("sample." + fmt)
        meta = streams.sidecar(target)
        target.write_bytes(b"original design")
        meta.write_bytes(b"original binding")
        replace, keep = Path.replace, system.keep

        def locked(self, dest):
            if (dest == meta and self.name == meta.name) or (dest == target and self.name == "previous-0"):
                raise PermissionError(errno.EACCES, "File in use", str(dest))
            return replace(self, dest)

        def backup(source, dest):
            if copy:
                with patch.object(system, "WINDOWS", True), patch.object(os, "link", side_effect=OSError):
                    keep(source, dest)
            else:
                keep(source, dest)
            assert source.samefile(dest) != copy

        with (patch.object(Path, "replace", locked), patch.object(system, "keep", backup),
              patch.object(wording, "language", "en")):
            panel.call(panel.save, target)  # Includes wording.reason, as in the Export button.
        kept, = Path(folder).glob(".penguin-export-*/previous-0")
        assert kept.read_bytes() == b"original design" and meta.read_bytes() == b"original binding"
        assert "Export failed" in panel.status.text and str(kept) in panel.status.text, panel.status.text
        assert str(target) in panel.status.toolTip and str(meta) in panel.status.toolTip, panel.status.toolTip
        layout = pya.Layout()
        layout.read(str(target))
        assert layout.top_cell().name == ed.top.name
        kept.replace(target)
        assert target.read_bytes() == b"original design"


with tempfile.TemporaryDirectory() as folder:
    for fmt in ("gds", "oas"):
        for copy in (False, True):
            failed_rollback(fmt, copy)
        target = Path(folder) / ("sample." + fmt)
        meta = streams.sidecar(target)
        target.write_bytes(b"original design")
        meta.write_bytes(b"original binding")
        original = Path.replace

        def broken_publish(self, dest):
            if dest == meta and self.name == meta.name:
                raise OSError("Injected sidecar failure")
            return original(self, dest)

        with patch.object(Path, "replace", broken_publish):
            refuse(lambda: streams.export(ed, target), OSError)
        assert target.read_bytes() == b"original design" and meta.read_bytes() == b"original binding"
        # Python 3.14 Path.exists() reports False even for EACCES. If a
        # second lookup loses sight of the design, rollback must not delete it.
        exists = Path.exists
        lookups = []

        def intermittent(self):
            if self == target:
                lookups.append(self)
                if len(lookups) == 2:
                    return False
            return exists(self)

        with patch.object(Path, "exists", intermittent), patch.object(Path, "replace", broken_publish):
            refuse(lambda: streams.export(ed, target), OSError)
        assert target.read_bytes() == b"original design" and meta.read_bytes() == b"original binding"
        for blocked in (target, meta):
            denied(ed, target, blocked)
        meta.unlink()
        meta.symlink_to(target)
        refuse(lambda: streams.export(ed, target))
        assert meta.is_symlink() and target.read_bytes() == b"original design"
        meta.unlink()
        meta.write_bytes(b"original binding")
        assert sorted(Path(folder).glob(".penguin-export-*")) == []
        streams.export(ed, target)
        data = json.loads(meta.read_text())
        layout = pya.Layout()
        layout.read(str(target))
        assert schematic.load(meta, layout.top_cell()) == ed.project
        layout.technology_name = "unknown-pdk"
        refuse(lambda: schematic.load(meta, layout.top_cell()))
        layout.technology_name = "TR-1um"
        assert schematic.load(meta, layout.top_cell()) == ed.project
        del data["binding_sha256"]
        meta.write_text(json.dumps(data))
        refuse(lambda: schematic.load(meta, layout.top_cell()))
        # No failed attempt to reattach may detach the original edit guard.
        refuse(lambda: panel.add_editor(ed.view, ed.top))
        assert panel.require() is ed and ed.protect and verify.revision(ed.top) == origin
        target.unlink()
        target.symlink_to(meta)
        saved = meta.read_bytes()
        refuse(lambda: streams.export(ed, target))
        assert target.is_symlink() and meta.read_bytes() == saved

    # A layout without a schematic must never overwrite a bound design.
    plain = Path(folder) / "plain.gds"
    ed.top.write(str(plain))
    panel.window.load_layout(str(plain), 1)
    panel.attach()
    panel.mode.currentText = "While drawing"
    free = panel.require()
    assert free.free and not free.project
    target = Path(folder) / "bound.gds"
    meta = streams.sidecar(target)
    target.write_bytes(b"bound design")
    meta.write_bytes(b"binding")
    refuse(lambda: streams.export(free, target))
    denied(free, target, meta)
    meta.unlink()
    meta.symlink_to(Path(folder) / "missing")
    refuse(lambda: streams.export(free, target))
    assert meta.is_symlink() and target.read_bytes() == b"bound design"
    meta.unlink()
    streams.export(free, target)
    assert target.read_bytes() != b"bound design" and not meta.exists()
print("GDS/OASIS publication rollback, missing binding, symlink and guard retention PASS")
