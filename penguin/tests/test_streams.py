# SPDX-License-Identifier: GPL-3.0-or-later
"""Fault injection between stream and sidecar publication, followed by reattach."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import pya
from penguin import schematic, streams, ui, verify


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
with tempfile.TemporaryDirectory() as folder:
    for fmt in ("gds", "oas"):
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
print("GDS/OASIS publication rollback, missing binding, symlink and guard retention PASS")
