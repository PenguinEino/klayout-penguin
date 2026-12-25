#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate the offscreen event stream and exercise the live parser in memory."""
import contextlib
import csv
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import live_inputs
import summarize


def stream(rows, header="", delimiter=","):
    handle = io.StringIO()
    handle.write(header)
    writer = csv.DictWriter(handle, fieldnames=list(rows[0]), delimiter=delimiter)
    writer.writeheader()
    writer.writerows(rows)
    handle.seek(0)
    return handle


class InputTest(unittest.TestCase):
    def setUp(self):
        with fixture.open() as f:
            self.assertIn("mode=offscreen", next(f))
            self.rows = list(csv.DictReader(f))
        with Path(str(fixture) + ".events.tsv").open() as f:
            self.events = list(csv.DictReader(f, delimiter="\t"))
        self.selected = [e for e in self.events if e["stage"] == "canvas" and e["decision"] in live_inputs.ACTIONS]
        self.assertEqual(len(self.rows), 181)
        self.assertEqual(len(self.selected), 181)
        # Keep scheduler load out of the parser's frame and threshold tests.
        for row in self.rows:
            row["painted_ns"] = str(int(row["input_ns"]) + 10**6)

    def review(self):
        # Supply fixture metadata to the parser in memory only. Never persist
        # synthetic QPA input as a human-operated session.
        path = Mock()
        path.name = "test.csv"
        header = ("# mode=live cell=test qt=test dpr=test canvas=test shapes=0 levels_below_top=0 "
                  "box_um=test channels=6 navigation=center-on-cursor non_background_px=1 capture=completed\n")
        path.open.return_value = stream(self.rows, header)
        path.with_name.return_value.open.return_value = stream(self.events, delimiter="\t")
        with contextlib.redirect_stdout(io.StringIO()):
            return live_inputs.review(path, "test")

    def index(self, name):
        return next(i for i, row in enumerate(self.rows) if row["channel"] == name)

    def join(self, i):
        # Two inputs with one paint acknowledgement count at most once.
        j = i + 1
        self.rows[i]["painted_ns"] = self.rows[j]["painted_ns"]
        self.rows[i]["painted_mag"] = self.rows[j]["painted_mag"]
        for row in self.rows[j:]:
            row["frame"] = str(int(row["frame"]) - 1)

    def test_source(self):
        with self.assertRaises(ValueError):
            live_inputs.read_run(fixture, "test")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(summarize.summarize(fixture))
            legacy = Mock(suffix=".csv")
            legacy.open.return_value = stream(self.rows, "# mode=live navigation=center-on-cursor\n")
            self.assertFalse(summarize.summarize(legacy))
        self.assertTrue(self.review())
        self.selected[0]["spontaneous"] = "0"
        with self.assertRaises(ValueError):
            self.review()

    def test_duplicate_frame(self):
        self.join(self.index("right-drag"))
        self.assertFalse(self.review())

    def test_cancelled_pan(self):
        self.rows[self.index("middle-drag")]["center_shift_px"] = "0"
        self.assertFalse(self.review())

    def test_cancelled_zoom(self):
        i = self.index("mouse-wheel")
        self.join(i)
        self.assertFalse(self.review())
        pair = list(zip(self.rows[i:i+2], self.selected[i:i+2]))
        self.assertEqual(list(live_inputs.eligible(pair, True)), [])

    def test_mixed(self):
        i = self.index("middle-drag") - 1
        self.join(i)
        self.assertFalse(self.review())
        pair = list(zip(self.rows[i:i+2], self.selected[i:i+2]))
        self.assertEqual(list(live_inputs.eligible(pair, True)), [])

    def test_short_or_unheld(self):
        i = self.index("right-scroll")
        for reason in ({"buttons": "0"}, {"phase": "momentum"}, {"device": "1"}):
            old = self.selected[i].copy()
            self.selected[i].update(reason)
            self.assertFalse(self.review())
            self.selected[i].update(old)
        for event in self.selected:
            if event["decision"] == "right-scroll" and event["phase"] != "momentum":
                event["pixel_x"] = "0"
        self.assertFalse(self.review())

    def test_coarse(self):
        event = self.selected[self.index("mouse-wheel")]
        for field, value in (("source", "1"), ("pixel_y", "1"), ("pixel_y", "0"), ("device", "4")):
            old, event[field] = event[field], value
            with self.assertRaises(ValueError):
                self.review()
            event[field] = old

    def test_missing_release(self):
        self.events = [e for e in self.events if not (e["button"] == "4" and e["event"] == "release")]
        self.assertFalse(self.review())

    def test_wrong_zoom(self):
        self.rows[self.index("mouse-wheel")]["painted_mag"] = "1.2"
        with self.assertRaises(ValueError):
            self.review()

    def test_delayed_wheel(self):
        for row in self.rows[-2:]:
            row["painted_ns"] = str(int(row["input_ns"]) + 34 * 10**6)
        self.assertFalse(self.review())


if __name__ == "__main__":
    fixture = Path(sys.argv.pop())
    unittest.main()
