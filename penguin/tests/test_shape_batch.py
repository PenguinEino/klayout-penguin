# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordinary editable DB transactions, independent of Penguin and the PDK."""
from pathlib import Path
import tempfile
import unittest

import pya


class ShapeBatch(unittest.TestCase):
    def setUp(self):
        self.manager = pya.Manager()
        self.layout = pya.Layout(True, self.manager)
        self.cell = self.layout.create_cell("BATCH")
        self.layers = [self.cell.shapes(self.layout.layer(i, 0)) for i in (1, 2, 3)]
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        for layer in self.layers:
            for x, name in [(10, "dup"), (80, "high"), (30, "keep"),
                            (10, "dup"), (10, "other"), (20, "low")]:
                self.add(layer, x, name)

    def add(self, layer, x, name):
        layer.insert(pya.Box(x, 0, x + 5, 5), self.layout.properties_id({17: name}))

    def snapshot(self):
        rows = [[(str(s.box), s.property(17)) for s in layer.each()] for layer in self.layers]
        path = Path(self.directory.name) / "batch.gds"
        options = pya.SaveLayoutOptions()
        options.gds2_write_timestamps = False
        self.layout.write(str(path), options)
        oasis = path.with_suffix(".oas")
        options = pya.SaveLayoutOptions()
        options.set_format_from_filename(str(oasis))  # The default is GDS2 with the time of day.
        self.layout.write(str(oasis), options)
        return rows, path.read_bytes() + oasis.read_bytes()

    def exercise(self, indices, insert=False):
        before = self.snapshot()
        survivor = next(s for s in self.layers[0].each() if s.property(17) == "keep")
        self.manager.transaction("Batch")
        for layer in self.layers[:2]:
            shapes = list(layer.each())
            for i in indices:
                layer.erase(shapes[i])
            if insert:
                self.add(layer, 10, "dup")
                self.add(layer, 90, "new")
        self.manager.commit()
        after = self.snapshot()
        expected = [row for i, row in enumerate(before[0][0]) if i not in indices]
        if insert:
            expected += [before[0][0][0], ("(90,0;95,5)", "new")]
        self.assertEqual(after[0], [expected, expected, before[0][2]])
        self.round_trip(before, after, survivor)

    def round_trip(self, before, after, survivor):
        self.assertNotEqual(before[1], after[1])
        for cycle in range(3):
            for action, state in ((self.manager.undo, before), (self.manager.redo, after)):
                action()
                rows, data = self.snapshot()
                self.assertTrue(survivor.is_valid())
                self.assertEqual(survivor.property(17), "keep")
                self.assertEqual((rows == state[0], data == state[1]), (True, True),
                                 (cycle, action, rows, state[0]))

    def test_suffix(self):
        self.exercise([4, 5])

    def test_scattered(self):
        self.exercise([1, 3, 5])

    def test_reverse_selection(self):
        self.exercise([5, 3, 1])

    def test_previous_hole(self):
        for layer in self.layers[:2]:
            layer.erase(next(layer.each()))
        self.exercise([0, 3])

    def test_replace_with_previous_hole(self):
        layer = self.layers[0]
        shapes = list(layer.each())
        layer.erase(shapes[0])
        before = self.snapshot()
        self.manager.transaction("Replace in place")
        shapes[3].box = pya.Box(200, 0, 205, 5)
        shapes[4].set_property(17, "changed")
        self.manager.commit()
        after = self.snapshot()
        self.assertEqual(after[0][0][2:4], [("(200,0;205,5)", "dup"), ("(10,0;15,5)", "changed")])
        self.round_trip(before, after, shapes[2])

    def test_plain_boxes_and_reuse_across_transactions(self):
        layer = self.layers[0]
        for x in (50, 30, 80, 30, 10):
            layer.insert(pya.Box(x, 0, x + 5, 5))
        original = self.snapshot()
        plain = [s for s in layer.each() if s.property(17) is None]
        self.manager.transaction("Erase plain boxes")
        for i in (4, 1):
            layer.erase(plain[i])
        self.manager.commit()
        erased = self.snapshot()
        self.assertEqual([box for box, name in erased[0][0] if name is None],
                         ["(50,0;55,5)", "(80,0;85,5)", "(30,0;35,5)"])
        self.manager.transaction("Reuse holes and grow")
        for x in (30, 20, 90):
            layer.insert(pya.Box(x, 0, x + 5, 5))
        self.manager.commit()
        inserted = self.snapshot()
        self.assertNotEqual(inserted[1], erased[1])
        for _ in range(3):
            for action, state in ((self.manager.undo, erased), (self.manager.undo, original),
                                  (self.manager.redo, erased), (self.manager.redo, inserted)):
                action()
                self.assertEqual(self.snapshot(), state)
                self.assertTrue(plain[2].is_valid())
                self.assertEqual(plain[2].box.left, 80)

    def test_insert_duplicate(self):
        self.exercise([], insert=True)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ShapeBatch))
    assert result.wasSuccessful()
