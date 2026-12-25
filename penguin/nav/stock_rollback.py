# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional call chronology for stock_latency.py. Profiling perturbs timer scheduling.

Use the offscreen environment and commands in results/stock-rollback/README.md.
All gestures and correctness checks run in the unmodified stock harness.
"""
from collections import Counter
import csv
import os
from pathlib import Path
import runpy
import sys
import time

from penguin import editor, ui
from penguin.physical import Physical

assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
assert os.environ["STOCK_CASE"] == "bank" and not int(os.environ.get("STOCK_CORRECTIONS", 0))
harness = Path(ui.__file__).resolve().parents[2] / "nav/stock_latency.py"
clock = time.monotonic_ns
watched = {}
for owner, names in (
        (editor, "snapshot"), (editor.Guard, "before_edit validate rolled_back"),
        (editor.Editor, "invalidate remember_display refresh _matches_display"),
        (Physical, "matches after_rollback report violations_since"),
        (ui.Panel, "tick refresh")):
    for name in names.split():
        if hasattr(owner, name):  # Older builds do not have after_rollback.
            method = getattr(owner, name)
            watched[method.__code__] = method.__qualname__

trials = {}
active = phase = None


def trace(frame, event, result):
    global active, phase
    if event not in ("call", "return"):
        return
    code = frame.f_code
    if code.co_filename == str(harness):
        if code.co_name == "run":
            if event == "call":
                args = frame.f_locals
                if args["mode"] == "move" and args["i"] == 0:
                    active = trials.setdefault(args["candidate"], [])
            else:
                active = phase = None
        elif active is not None and code.co_name == "measure":
            if event == "call":
                phase = "preview" if len(frame.f_locals["events"]) == 1 else "commit"
            elif result:
                for stamp, name in zip(result[:4], ("input", "sent", "paint_enter", "dispatch_return")):
                    active.append((stamp, phase, name, ""))
                phase = "after " + phase
        return
    if active is None or not phase or code not in watched:
        return
    detail = ""
    if code is Physical.matches.__code__ and event == "return":
        args = frame.f_locals
        old, new = args["self"].anchors, args["anchors"]
        detail = (f"same_order={old == new} same_multiset={Counter(old) == Counter(new)} "
                  f"identities={args['identities']} match={result}")
    elif code is Physical.report.__code__ and event == "call":
        args = frame.f_locals
        detail = f"cached={('report', args['drc']) in args['self']._cache}"
    elif event == "return" and isinstance(result, bool):
        detail = str(result)
    active.append((clock(), phase, event + " " + watched[code], detail))


previous = sys.getprofile()
try:
    sys.setprofile(trace)
    runpy.run_path(str(harness))
finally:
    sys.setprofile(previous)

assert list(trials) == ["short", "legal"]
with Path(os.environ["ROLLBACK_TRACE"]).open("x") as stream:
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["candidate", "phase", "since_commit_ns", "event", "detail"])
    for candidate, rows in trials.items():
        start, = (t for t, action, label, _ in rows if action == "commit" and label == "input")
        for t, action, label, detail in sorted(rows):
            writer.writerow([candidate, action, t - start, label, detail])
