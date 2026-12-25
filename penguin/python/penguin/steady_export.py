# SPDX-License-Identifier: GPL-3.0-or-later
"""Make sure that a netlist belongs to the file contents that are recorded with it."""
import hashlib
from pathlib import Path

from .wording import say

_files = {}  # What the last export of each sheet read. Only Xschem knows it, and only afterwards.


def _digests(paths):
    result = {}
    for path in paths:
        path = str(Path(path).resolve())
        try:
            result[path] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except OSError:
            result[path] = None
    return result


def run(source, export):
    """(result, {file: hash}) of export() -> (result, files), with the same contents before and after it.

    A sheet that is new to this process is exported twice, because its files are not known beforehand.
    """
    source = str(Path(source).resolve())
    for _ in range(4):
        before = _digests(_files.get(source, (source,)))
        result, files = export()
        after = _digests({source, *files})
        _files[source] = tuple(after)
        if after == before:
            return result, after
    raise ValueError(say("書き出しの途中で回路図が変わりました。もう一度実行してください",
                         "The schematic changed during export. Run it again"))
