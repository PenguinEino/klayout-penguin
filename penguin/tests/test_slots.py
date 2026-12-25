# SPDX-License-Identifier: GPL-3.0-or-later
"""The order in which the runs on the test machine get its slots, see penguin/linux/slot.py."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))
import slot

NOW = 1798207240


def old(started, urgent, name):
    """As in the commits before slot.line()."""
    return f"{0 if urgent else 1}-{int(started)}-{name}"


class Slots(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, slot, "available", slot.available)
        slot.available = lambda: slot.SPARE_KIB + 1

    def served(self, runs, arriving=()):
        """The names in the order in which they get the only slot. One run arrives after each that was served."""
        order, threads, arriving = [], [], list(arriving)
        with tempfile.TemporaryDirectory() as folder:
            def suite(name, line):
                held, _ = slot.take(folder, 1, line)
                order.append(name)
                if arriving:
                    start(*arriving.pop(0))
                held.close()

            def start(name, line):
                threads.append(threading.Thread(target=suite, args=(name, line), daemon=True))
                threads[-1].start()
                end = time.monotonic() + 20
                while not slot.waited(os.path.join(folder, "line-" + line)):
                    self.assertLess(time.monotonic(), end, name)
                    time.sleep(.005)

            busy = slot.lock(os.path.join(folder, "slot-0"))
            for run in runs:
                start(*run)
            busy.close()
            for thread in threads:  # It grows meanwhile.
                thread.join(20)
                self.assertFalse(thread.is_alive(), order)
        return order

    def test_order(self):
        """An urgent run passes a new full run, and none that has waited for more than half an hour."""
        runs = [("full", slot.line(NOW, False, "a")), ("urgent", slot.line(NOW + 60, True, "b")),
                ("full, 29 min", slot.line(NOW - 29 * 60, False, "c")),
                ("full, 32 min", slot.line(NOW - 32 * 60, False, "d")), ("urgent before", slot.line(NOW, True, "e"))]
        self.assertEqual(self.served(runs), ["full, 32 min", "urgent before", "urgent", "full, 29 min", "full"])

    def test_steady_flow(self):
        """Urgent runs that never end coming do not hold back the full run. Each comes 10 minutes later."""
        def flow(line):
            return [(f"urgent {i}", line(NOW + 600 * i, True, f"u{i}")) for i in range(8)]

        for line, place in ((slot.line, 4), (old, 8)):
            with self.subTest(line=line.__module__):
                first, *later = flow(line)
                order = self.served([("full", line(NOW + 1, False, "full")), first], later)
                self.assertEqual(len(order), 9)
                self.assertEqual(order.index("full"), place)

    def test_with_old_runs(self):
        """Old urgent runs go first, all others by their time. Everybody gets a slot."""
        runs = [("new full", slot.line(NOW, False, "a")), ("old full", old(NOW - 60, False, "b")),
                ("new urgent", slot.line(NOW + 60, True, "c")), ("old urgent", old(NOW + 90, True, "d")),
                ("old full, 40 min", old(NOW - 2400, False, "e"))]
        self.assertEqual(self.served(runs), ["old urgent", "old full, 40 min", "new urgent", "old full", "new full"])

    def test_name_of_the_folder(self):
        """job.py finds the folder of a run in the name of its line, to remove the lines of ended runs."""
        for folder in ("230005-wvfyqr16", "225953-lc9-czk_"):
            for urgent in (True, False):
                self.assertEqual(("line-" + slot.line(NOW + .7, urgent, folder)).split("-", 3)[3], folder)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Slots)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Slots failed")
