# SPDX-License-Identifier: GPL-3.0-or-later
"""Real Tk integration on a private X11 framebuffer. No desktop windows."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from penguin import schematic

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import examples
from xschem_x11 import framebuffer, programs


SCRIPT = r"""
source $::env(PENGUIN_TCL)
proc run_menu {} {
    if {[tk windowingsystem] ne "x11" || ![winfo exists .menubar.penguin]} {error "Missing X11 menu"}
    if {[xschem get sch_path] ne ".x2." || [lindex [xschem selected_set] 0] ne "M7"} {
        error "Incoming terminal did not select the correct occurrence"
    }
    if {[string first " A " [xschem list_hilights all_nets]] < 0} {error "Gate net not highlighted"}
    set menu .menubar.penguin
    $menu post 40 40
    if {[$menu entrycget 0 -label] ne "M7 · D"} {error "Missing instance terminal"}
    $menu invoke 0
    $menu unpost
    if {[string first " Y " [xschem list_hilights all_nets]] < 0} {error "Drain net not highlighted"}
    after 240 {set ::done 1}
    vwait ::done
    set display [list [tk windowingsystem] [xschem get sch_path] [xschem get zoom]]
    ::penguin::send success $display
}
if {[catch {run_menu} reason]} {::penguin::send failure $reason}
"""

DIRTY = r"""
source $::env(PENGUIN_TCL)
proc edit_wire {} {
    ::penguin::send to-xschem Tx2/M7.G
    ::penguin::send to-klayout Tx2/M7.D
    xschem wire 200 200 300 200
    ::penguin::update
    set state [open [file join $::env(PENGUIN_BRIDGE) modified] r]
    set dirty [read $state]
    close $state
    xschem undo
    if {$dirty ne "1"} {error "Unsaved edits not reported to Penguin"}
}
if {[catch {edit_wire} reason]} {::penguin::send failure $reason}
"""

BUS = r"""
source $::env(PENGUIN_TCL)
proc run_bus {} {
    if {[lindex [xschem list_hilights all_nets] 1] ne {A[1]}} {error "Expected first bus bit"}
    if {[file exists [file join $::env(PENGUIN_BRIDGE) to-klayout]]} {error "Unexpected probe echo"}
    set menu .menubar.penguin
    $menu post 40 40
    if {[$menu index end] != 1 || [$menu entrycget 1 -label] ne {p2 · A[0]}} {
        error "Missing second port bit"
    }
    $menu invoke 1
    $menu unpost
    after 240 {set ::done 1}
    vwait ::done
    if {[lindex [xschem list_hilights all_nets] 1] ne {A[0]}} {error "Expected second bus bit"}
}
if {[catch {run_bus} reason]} {::penguin::send failure $reason}
"""


def check(root):
    tools = programs()
    paths = examples.make(root)
    source = paths["hierarchy"]
    project = schematic.read(source)
    bridge = schematic.Bridge(project)
    bus = schematic.Bridge(schematic.read(paths["array"]))
    try:
        bridge.highlight_terminal("x2/M7.G")
        rc = Path(os.environ["PDK_ROOT"]) / os.environ["PDK"] / "libs.tech/xschem/xschemrc"
        with framebuffer(root, tools) as env:
            def run(link, script):
                env.update(PENGUIN_BRIDGE=str(link._dir), PENGUIN_TCL=str(schematic._DIR / "bridge.tcl"))
                subprocess.run([tools["xschem"], "--rcfile", str(rc), "-q", "--command", script,
                                link.project["source"]], cwd=root, env=env, check=True, timeout=20)
                if (link._dir / "failure").exists():
                    raise AssertionError((link._dir / "failure").read_text())
            run(bridge, SCRIPT)
            assert bridge.poll_terminal() == "x2/M7.D"
            run(bridge, DIRTY)
            assert bridge.modified and bridge.poll_terminal() is None
            assert not (bridge._dir / "to-xschem").exists()
            bus.highlight_terminal("port.A[1]")
            run(bus, BUS)
            assert bus.poll_terminal() == "p2[1].p"
            print("Tk bus bit selection and dirty probe suppression PASS", flush=True)
        assert not schematic.stale(project)
        print("Tk cross-probe · hierarchical gate selection and live drain menu PASS",
              (bridge._dir / "success").read_text(), flush=True)
    finally:
        bridge.close()
        bus.close()


with tempfile.TemporaryDirectory(prefix="penguin-xschem-tk-") as folder:
    check(Path(folder))
