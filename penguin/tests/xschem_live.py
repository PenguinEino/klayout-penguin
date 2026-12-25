# SPDX-License-Identifier: GPL-3.0-or-later
"""Real Xschem/Tk on a private display for generated and reopened layouts."""
from contextlib import contextmanager
import os
from pathlib import Path
import select
import shlex
import subprocess
import time
from unittest.mock import patch

import pya
from penguin import ui
from xschem_x11 import framebuffer, programs

dock = ui.panel
app = pya.QApplication

# A private control channel to the Tk event loop, independent of both probe
# mailboxes. Execute individual Xschem gestures and inspect actual widget state.
DRIVER = r"""
if {[info exists ::env(PENGUIN_BRIDGE)]} {
    set request [open [file join $::env(HOME) request] r+]
    set reply [open [file join $::env(HOME) reply] r+]
    fileevent $request readable {
        if {[gets $request cmd] >= 0} {
            set code [catch {uplevel #0 $cmd} answer]
            puts $reply "$code [binary encode hex [encoding convertto utf-8 $answer]]"
            flush $reply
        }
    }
}
"""


def wait_for(condition, what):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError((what, dock.status.text, dock.net.currentText))


def settle():
    # Give delayed echoes at least two cycles of both production timers.
    until = time.monotonic() + .4
    wait_for(lambda: time.monotonic() >= until, "settle")


@contextmanager
def live_session(root, attach, *, quitting=False):
    tools = programs()
    pdk = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem"
    # Bridge.launch still supplies the real --command and bridge.tcl.
    wrapper = root / "xschem"
    binary = shlex.join([tools["xschem"], "--rcfile", str(pdk / "xschemrc"), "--tcl", DRIVER])
    wrapper.write_text('#!/bin/sh\nexec ' + binary + ' "$@"\n')
    wrapper.chmod(0o700)
    for pipe in ("request", "reply"):
        os.mkfifo(root / pipe)
    with framebuffer(root, tools) as env, patch.dict(os.environ, env, PATH=str(root) + ":" + env["PATH"]):
        ed = attach()
        dock.buttons["Xschem"].click()
        link = ed.bridge
        child = link._child
        try:
            with ((root / "request").open("r+b", buffering=0) as request,
                  (root / "reply").open("r+b", buffering=0) as reply):
                def tk(cmd):
                    request.write((cmd + "\n").encode())
                    if not select.select([reply], [], [], 6)[0]:
                        raise RuntimeError(("No Tk reply", cmd, child.poll()))
                    code, answer = reply.readline().decode().split(" ", 1)
                    value = bytes.fromhex(answer).decode()
                    assert code == "0", (cmd, value)
                    return value

                wait_for(lambda: tk("winfo exists .menubar.penguin") == "1", "Tk menu")
                assert tk("tk windowingsystem") == "x11"
                yield ed, tk
                dock.window.close_current_view()
                wait_for(lambda: not link._dir.exists(), "detach on closing the layout")
                if quitting:
                    assert child.poll() is not None
                    return
                settle()
                assert child.poll() is None and tk("winfo exists .menubar") == "1"
                assert tk("lsearch -glob [lmap i [after info] {after info $i}] *::penguin::tick*") == "-1"
                tk("after idle {exit 0}")
                assert child.wait(timeout=5) == 0
        finally:
            link.close()
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
