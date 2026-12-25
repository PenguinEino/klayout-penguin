# SPDX-License-Identifier: GPL-3.0-or-later
"""Editable DB history through an empty vector and repeated reuse of sparse slots."""
from pathlib import Path
import random
import tempfile
import unittest

import pya


class ShapeChurn(unittest.TestCase):
    def setUp(self):
        self.manager = pya.Manager()
        self.layout = pya.Layout(True, self.manager)
        self.cell = self.layout.create_cell("C")
        self.layers = []
        self.keep = []
        self.options = pya.SaveLayoutOptions()
        self.options.gds2_write_timestamps = False
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "history.gds"

    def layer(self):
        shapes = self.cell.shapes(self.layout.layer(len(self.layers) + 1, 0))
        self.layers.append(shapes)
        return shapes

    def snapshot(self):
        for shape in self.keep:
            self.assertTrue(shape.is_valid())
            self.assertEqual(shape.box.left, 999)
        self.layout.write(str(self.path), self.options)
        rows = []
        for layer in self.layers:
            values = [(s.box.left, s.property(1)) for s in layer.each()]
            self.assertEqual(layer.size(), len(values))
            rows.append(values)
        return rows, self.path.read_bytes()

    def replay(self, states):
        # A history step must never depend on a freed layer whose address the
        # allocator happens to reuse. Occupy such addresses after each step.
        blockers = []
        for cycle in range(3):
            for action, indices in ((self.manager.undo, range(len(states) - 2, -1, -1)),
                                    (self.manager.redo, range(1, len(states)))):
                for index in indices:
                    action()
                    for _ in range(8):
                        blocker = pya.Shapes()
                        blocker.insert(self.box(0))
                        blocker.insert(self.box(0), 1)
                        blockers.append(blocker)
                    self.assertEqual(self.snapshot(), states[index], (cycle, action, index))

    @staticmethod
    def box(x):
        return pya.Box(x, 0, x + 1, 2)

    def test_restore_last_slot_then_reuse_first(self):
        layer = self.layer()
        a, b, c = [layer.insert(self.box(x)) for x in range(3)]
        self.manager.transaction("Leave only slot 2")
        layer.erase(a)
        layer.erase(b)
        self.manager.commit()
        states = [self.snapshot()]
        self.manager.transaction("Empty the layer")
        layer.erase(c)
        self.manager.commit()
        states.append(self.snapshot())
        for x in (10, 11, 12):
            self.manager.transaction("Reuse a hole")
            layer.insert(self.box(x))
            self.manager.commit()
            states.append(self.snapshot())

        # Undo removes slots 2, 1, 0, then restores 2 into an empty range
        # whose former beginning is 1. Both iteration bounds must move.
        self.replay(states)
        for _ in range(4):
            self.manager.undo()
        self.assertEqual(self.snapshot(), states[0])
        self.manager.transaction("Branch into slot 0")
        first = layer.insert(self.box(20))
        self.manager.commit()
        branched = self.snapshot()
        self.assertEqual(branched[0], [[(20, None), (2, None)]])
        self.manager.transaction("Reuse slot 1")
        layer.insert(self.box(21))
        self.manager.commit()
        filled = self.snapshot()
        self.assertEqual(filled[0], [[(20, None), (21, None), (2, None)]])
        self.assertTrue(first.is_valid())
        self.replay([states[0], branched, filled])

    def test_insert_after_clear(self):
        # Undoing Shapes.clear brings back the original layer object and
        # drops the one created by the following inserts. Redo must rebuild
        # that layer from scratch at the recorded slots.
        layer = self.layer()
        other = self.layer()
        for x in range(4):
            layer.insert(self.box(x))
            other.insert(self.box(x), self.layout.properties_id({1: x}))
        self.keep.append(other.insert(self.box(999)))
        layer.erase(list(layer.each())[1])
        states = [self.snapshot()]
        self.manager.transaction("Clear and refill")
        layer.clear()
        layer.insert(self.box(30))
        layer.insert(self.box(31), self.layout.properties_id({1: 7}))
        layer.insert(self.box(32))
        self.manager.commit()
        states.append(self.snapshot())
        self.assertEqual(sorted(states[1][0][0]), [(30, None), (31, 7), (32, None)])
        self.manager.transaction("Clear only")
        layer.clear()
        self.manager.commit()
        states.append(self.snapshot())
        self.manager.transaction("Insert into the new layer")
        layer.insert(self.box(40))
        layer.insert(self.box(41))
        layer.erase(next(layer.each()))
        self.manager.commit()
        states.append(self.snapshot())
        self.assertEqual(states[3][0], [[(41, None)], states[0][0][1]])
        self.replay(states)

    def test_mixed_history(self):
        rng = random.Random(129)

        def box():
            return self.box(rng.randrange(8))

        for _ in range(3):
            layer = self.layer()
            for _ in range(13):
                layer.insert(box())
            self.keep.append(layer.insert(self.box(999)))
            for _ in range(5):
                layer.insert(box(), self.layout.properties_id({1: 1}))
            for shape in list(layer.each())[1:9:2]:
                layer.erase(shape)

        states = [self.snapshot()]
        for step in range(80):
            self.manager.transaction(str(step))
            for _ in range(20):
                layer = rng.choice(self.layers)
                shapes = [s for s in layer.each() if s.box.left != 999]
                op = rng.randrange(7)
                if not shapes or op == 0:
                    layer.insert(box())
                elif op == 1:
                    layer.insert(box(), self.layout.properties_id({1: rng.randrange(3)}))
                elif op <= 3:
                    layer.erase(rng.choice(shapes))
                elif op == 4:
                    rng.choice(shapes).box = box()
                elif op == 5:
                    rng.choice(shapes).set_property(1, rng.randrange(3))
                else:
                    rng.choice(shapes).delete_property(1)
            self.manager.commit()
            states.append(self.snapshot())
        self.replay(states)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ShapeChurn))
    assert result.wasSuccessful()
