# SPDX-License-Identifier: GPL-3.0-or-later
"""The other programs that Penguin starts: KLayout for the decks and the workers, and Xschem.

A package (penguin/package) brings its own KLayout and names it in PENGUIN_KLAYOUT, see
src/klayout_main/klayout_main/penguinPackage.h. In the Nix shell both come from the PATH.
"""
from contextlib import closing
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from . import system
from .wording import say

# A program started from the desktop gets a shorter PATH than a terminal, above all on macOS.
_PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "~/.nix-profile/bin", "~/.local/bin")
# These are for the KLayout and the Python of the package. Another Python or KLayout, started from
# Xschem, would fail with them or write into our settings.
_OWN = ("PYTHONHOME", "PYTHONPATH", "PYTHONPYCACHEPREFIX", "PYTHONNOUSERSITE",
        "KLAYOUT_PYTHONHOME", "KLAYOUT_PYTHONPATH", "KLAYOUT_HOME", "PENGUIN_KLAYOUT")


def packaged():
    return bool(os.environ.get("PENGUIN_KLAYOUT"))


def klayout():
    """The KLayout that runs the official decks and the workers, or None."""
    return os.environ.get("PENGUIN_KLAYOUT") or shutil.which("klayout")


def find_xschem():
    path = os.pathsep.join([os.environ.get("PATH", os.defpath), *map(os.path.expanduser, _PLACES)])
    return os.environ.get("PENGUIN_XSCHEM") or shutil.which("xschem", path=path)


def xschem(folder, *args):
    """The command that runs Xschem in this folder. Raises ValueError when there is none."""
    if not packaged():
        return ["xschem", *args]  # The Nix shell has a launcher that adds the settings of the PDK.
    program = find_xschem()
    if not program:
        raise ValueError(say("回路図（.sch）を読むには Xschem が要ります。この PC には見つかりません。"
                             "Xschem（https://xschem.sourceforge.io）を入れて、もう一度実行してください。"
                             "レイアウトだけなら、ファイル > 開く で今すぐ使えます",
                             "Reading a schematic (.sch) needs Xschem, which was not found on this computer. "
                             "Install Xschem (https://xschem.sourceforge.io) and try again. "
                             "Layouts open without it, with File > Open"))
    settings = Path(os.environ["PDK_ROOT"], os.environ["PDK"], "libs.tech", "xschem", "xschemrc")
    own = [] if Path(folder, "xschemrc").is_file() else ["--rcfile", str(settings)]
    return [program, *own, *args]


def xschem_environment(**extra):
    env = dict(os.environ, **extra)
    if packaged():
        for name in _OWN:
            env.pop(name, None)
    return env


def stop_child(child):
    """Never signal a POSIX group after its leader has been reaped and its PID could be reused."""
    if system.WINDOWS or child.returncode is None:
        system.kill(child)


def finish(steps):
    """Run the commands requested by an export or version probe synchronously."""
    result = None
    with closing(steps):
        while True:
            try:
                command, options = steps.send(result)
            except StopIteration as done:
                return done.value
            result = system.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", **options)


def pending(steps):
    """The same commands from the dock. Yield each child and deadline, resume only after poll() sees its exit.

    Files, unlike pipes, cannot fill up while the dock is away. Closing the
    iterator cancels an unfinished child and unwinds all export directories.
    """
    result = None
    with closing(steps):
        while True:
            try:
                command, options = steps.send(result)
            except StopIteration:
                return
            timeout = options.pop("timeout")
            with (tempfile.TemporaryFile("w+", encoding="utf-8") as out,
                  tempfile.TemporaryFile("w+", encoding="utf-8") as err):
                child = system.start(command, stdout=out, stderr=err, **options)
                try:
                    yield child, time.monotonic() + timeout
                    out.seek(0)
                    err.seek(0)
                    result = subprocess.CompletedProcess(command, child.returncode, out.read(), err.read())
                finally:
                    stop_child(child)
                    child.wait()
