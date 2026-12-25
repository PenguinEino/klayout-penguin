# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive Paste and Duplicate hover, launched via paste_latency.sh."""
import csv
from pathlib import Path
import os
import sys

import pya
from penguin import editor, verify

nav = Path(__file__).resolve().parent
sys.path[:0] = [str(nav), str(nav.parent / "tests")]
import stock_latency as b
from test_move_veto import Witness
from test_stock_hierarchy import StockHierarchy


def select(batch, y):
    b.view.switch_mode("select")
    b.view.clear_object_selection()
    b.settle()
    b.click(-12, y)
    first, = b.view.object_selection
    assert editor.tag(first.shape, editor.NET) == "A"
    if batch:
        # The two A pads in the standard fixture face two separate Y pads.
        # No test geometry or properties are added for the multi-shape case.
        second = first.dup()
        second.shape, = (s for s in b.top.shapes(first.layer).each()
                         if s.bbox().center() == b.P((b.tx - 12) * 1000, 7000)
                         and editor.tag(s, editor.NET) == "A")
        b.view.object_selection = [first, second]
        b.settle()
        assert b.view.selection_size() == 2


def hover(command, batch, stream):
    child = b.case == "child"
    select(batch, 100 if child else 0)
    if command == "cm_paste_interactive":
        b.window.call_menu("cm_copy")
        b.settle()
    b.window.call_menu(command)
    b.settle()
    y = 100 if child else 0
    for i in range(b.rounds):
        for candidate, x in (("short", 10), ("legal", 2 if batch else 0)):
            x += (i % 5) * .5
            times = b.measure([b.mouse(x, y, b.event.MouseMove)], paste=True)
            text = b.panel.status.text
            assert b.hooks._paste_ed is b.ed and b.hooks.message == text, text
            assert "Paste" in text and "unavailable" not in text, text
            assert not b.view.is_transacting() and not b.ed.guard.vetoed
            if candidate == "short":
                shorts = [fault for fault in b.hooks.faults if fault.rule == "SHORT"]
                assert shorts, text  # Red marks appear only after a click since #315.
                if child:
                    assert {f.message.split(" · ")[0] for f in shorts} == {
                        f"Parent {b.top.name}/{name}" for name in ("x1", "x2")}, text
                    assert all(fixture.hit.enlarged(1).touches(f.box) for f in shorts), text
                    assert not fixture.parent.guard.vetoed
                else:
                    assert all(f.nets == ("A", "Y") for f in shorts), text
                    if batch:
                        assert len(shorts) == 2, text
                        cx = (b.tx + 12) * 1000
                        for cy in (0, 7000):
                            pad = b.B(cx-3000, cy-2000, cx+3000, cy+2000)
                            assert sum(pad.touches(f.box) for f in shorts) == 1, text
            else:
                assert not b.hooks.faults and not b.hooks.markers and "pending commit" in text, text
            stream.writerow([command, 2 if batch else 1, candidate, i, x+b.tx, y,
                             *times, len(b.hooks.markers), text])
            b.settle()
    b.view.cancel()
    b.settle()
    assert b.hooks._paste_ed is None and not b.hooks.markers


def run():
    before = verify.revision(b.top)
    observer = Witness()
    observer.watch(b.top.layout())
    b.view.on_geometry_changed += observer.changed
    b.dispatch = b.Dispatch()
    b.canvas.installEventFilter(b.dispatch)
    try:
        with b.output.open("x") as log:
            stream = csv.writer(log, lineterminator="\n")
            stream.writerow(["command", "shapes", "candidate", "iteration", "x_um", "y_um",
                             "input_ns", "sent_ns", "paint_enter_ns", "dispatch_return_ns",
                             "paints", "cpu_ns", "markers", "status"])
            for batch in ([False] if b.case == "child" else [False, True]):
                for command in ("cm_paste_interactive", "cm_duplicate_interactive"):
                    hover(command, batch, stream)
                    assert observer.counts() == (0, 0, 0), observer.counts()
                    assert verify.revision(b.top) == before
                    log.flush()
    finally:
        b.canvas.removeEventFilter(b.dispatch)
        b.view.on_geometry_changed -= observer.changed
        observer.detach()


if b.case == "child":
    StockHierarchy.setUpClass()
    fixture = StockHierarchy("test_move")
    try:
        b.window.synchronous = True
        fixture.fixture(peer=True)
        b.top, b.view, b.canvas, b.ed = fixture.root, fixture.view, fixture.canvas, fixture.ed
        b.tx = 100
        b.dpr = b.view.viewport_width() / b.canvas.width
        assert b.dpr == float(os.environ["QT_SCALE_FACTOR"]) and b.window.synchronous
        print(f"child={fixture.cell.name} root={b.top.name} dpr={b.dpr} gds_sha256={fixture.before}")
        run()
    finally:
        fixture.doCleanups()
        StockHierarchy.doClassCleanups()
else:
    assert b.case in ("inverter", "bank")
    b.fixture()
    run()
