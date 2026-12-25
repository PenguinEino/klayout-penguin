#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate and summarize navigation input-to-paint samples, per action."""
import csv
import math
import pathlib
import sys


def summarize(path):
    with path.open() as f:
        header = next(f, "")
        rows = list(csv.DictReader(f))
    partial = path.suffix == ".partial" or ("capture=" in header and "capture=completed" not in header)
    if partial:
        print(f"FAIL incomplete measurement ({path.name}), diagnostics only")
        # The last write can be truncated by an unexpected quit.
        rows = [row for row in rows if None not in row.values()]
    modes = [token for token in header.split() if token.startswith("mode=")]
    if not partial and modes == ["mode=live"] and "capture=" in header:
        sys.dont_write_bytecode = True
        from live_inputs import review
        print(header.rstrip())
        try:
            cell = header.split("cell=", 1)[1].split()[0]
            passed = review(path, cell)
        except (OSError, csv.Error, ValueError, KeyError, IndexError, TypeError) as exc:
            print(f"  FAIL invalid input or trace ({exc})")
            return False
        print("  LIVE COVERAGE", "PASS" if passed else "FAIL")
        return passed
    synthetic = modes == ["mode=synthetic"]
    passed = not partial and synthetic
    print(header.rstrip())
    if not synthetic and not partial:
        print("  FAIL no verifiable live trace, diagnostics only")
    centered = "navigation=center-on-cursor " in header
    if synthetic and centered and not partial:
        # A recentered view alone could pass the center check without zooming.
        # Qt may apply several events before painting their shared frame.
        mag = float(header.split("initial_mag=")[1].split()[0])
        for index, row in enumerate(rows):
            mag *= float(row["scale"])
            if index + 1 < len(rows) and rows[index + 1]["frame"] == row["frame"]:
                continue
            if not math.isclose(float(row["painted_mag"]), mag, rel_tol=1e-7):
                print(f"  frame {row['frame']} expected scale {mag}, observed {row['painted_mag']} FAIL")
                passed = False
                break
    actions = ("pan", "scroll", "pinch") if centered else ("pan", "pinch")
    for action in actions:
        events = [row for row in rows if row["action"] == action]
        rendered = [row for row in events if int(row["frame"]) > 0]
        frames = len({row["frame"] for row in rendered})
        delays = sorted((int(row["painted_ns"]) - int(row["input_ns"])) / 1e6 for row in rendered)
        error = max((float(row["anchor_error_px"]) for row in rendered), default=math.inf)
        latency = delays[math.ceil(len(delays) * 0.95) - 1] if delays else math.inf
        native = sum(row.get("spontaneous") == "1" for row in events)
        ok = (not partial and synthetic and len(events) == len(rendered)
              and frames >= 30 and latency <= 33 and error <= 2 and min(delays) >= 0
              and len(events) == 120)
        passed &= ok
        metric = f" max_drift={error:.3f}px"
        if centered:
            metric = "" if action == "pan" else f" max_center_error={error:.3f}px"
        if action == "pan" and "capture=" in header:
            for channel in ("right-drag", "right-scroll"):
                selected = [row for row in events if row["channel"] == channel]
                visible = {row["frame"] for row in selected if int(row["frame"]) > 0 and row["spontaneous"] == "1"}
                print(f"    {channel} input={len(selected)} native_frames={len(visible)}")
        print(f"  {action}  input={len(events)} painted={len(rendered)} frames={frames} spontaneous={native} "
              f"p95={latency:.3f}ms{metric} {'PASS' if ok else 'FAIL'}")
    return passed


if __name__ == "__main__":
    results = [summarize(pathlib.Path(name)) for name in sys.argv[1:]]
    sys.exit(0 if results and all(results) else 1)
