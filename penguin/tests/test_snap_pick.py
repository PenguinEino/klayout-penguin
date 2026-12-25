# SPDX-License-Identifier: GPL-3.0-or-later
"""The one rule that chooses a snap: how far a place pulls, which one wins, and when it lets go. See docs/spec.md.

Plain numbers, one database unit per pixel unless a test says otherwise.
"""
import unittest

from penguin.snap_pick import APART, BESIDE, ENTER, LEAVE, OWN, POINTED, RULE, SWITCH, Place, choose, ranked, sites


def best(places, here, px=1, held=None, **options):
    found = ranked(places, here, px, held, **options)
    return found[0].at if found else None


class Pick(unittest.TestCase):
    def test_values(self):
        """The values of the specification. Change both together."""
        self.assertEqual((ENTER, LEAVE, SWITCH, APART), (8, 12, 4, 6))

    def test_pull_and_hold(self):
        line = [Place(100, BESIDE)]
        for here, held, at in ((92, None, 100), (91, None, None), (108, None, 100), (109, None, None),
                               (88, 100, 100), (87, 100, None), (112, 100, 100), (113, 100, None), (91, 70, None)):
            with self.subTest(here=here, held=held):
                self.assertEqual(best(line, here, held=held), at)
        self.assertEqual(best(line, 91, slack=1), 100)

    def test_pixels(self):
        """The same feeling at every zoom."""
        for px in (.5, 1, 7.3, 200):
            line = [Place(0, BESIDE)]
            self.assertEqual(best(line, 7.9 * px, px), 0)
            self.assertIsNone(best(line, 8.1 * px, px))
            self.assertEqual(best(line, 11.9 * px, px, 0), 0)
            self.assertIsNone(best(line, 12.1 * px, px, 0))

    def test_border_pulls_from_half_of_its_rule(self):
        border = [Place(1000, RULE, room=10)]
        self.assertEqual(best(border, 995), 1000)
        self.assertIsNone(best(border, 994))
        self.assertEqual(best(border, 993, held=1000), 1000)  # 7.5 when it holds
        self.assertIsNone(best(border, 992, held=1000))
        self.assertEqual(best([Place(1000, RULE, room=1400)], 992), 1000)

    def test_nearest_wins_at_any_level(self):
        """Every place can be reached with the pointer on it."""
        places = [Place(0, RULE), Place(7, BESIDE), Place(14, POINTED), Place(21, OWN)]
        for place in places:
            self.assertEqual(best(places, place.at), place.at)
        self.assertEqual([p.at for p in ranked(places, 8, 1)], [7, 14, 0])
        self.assertEqual(best([Place(0, BESIDE), Place(8, RULE)], 4), 8)  # A tie

    def test_close_together(self):
        """Closer than six pixels only the more important one counts, wherever the pointer is."""
        for near, there in ((5, False), (6, True)):
            places = [Place(0, RULE), Place(near, BESIDE)]
            self.assertEqual(best(places, near), near if there else 0)
        # The border is too far away to pull, and still the line beside it is gone.
        self.assertIsNone(best([Place(0, RULE), Place(5, BESIDE)], 9))
        self.assertEqual(best([Place(0, RULE), Place(5, BESIDE)], 1, px=.5), 0)
        self.assertEqual(best([Place(0, RULE), Place(5, BESIDE)], 5, px=.5), 5)  # Zoomed in, both are there
        # A place that is gone itself hides nothing.
        self.assertEqual(best([Place(0, RULE), Place(5, POINTED), Place(10, BESIDE)], 10), 10)
        # Two of the same kind stay.
        self.assertEqual(best([Place(0, BESIDE), Place(3, BESIDE)], 2), 3)

    def test_no_flicker(self):
        """Another place takes over only when it is clearly closer, and then keeps the pointer as well."""
        places = [Place(0, BESIDE), Place(10, BESIDE)]
        at, seen = None, []
        for here in [0, 5, 6, 5, 6, 7, 8, 7, 6, 5, 4, 5, 4, 3, 2]:
            at = best(places, here, held=at)
            seen.append(at)
        self.assertEqual(seen, [0, 0, 0, 0, 0, 10, 10, 10, 10, 10, 10, 10, 10, 0, 0])

    def test_same_place(self):
        near, far = Place(5, BESIDE, "near", near=3), Place(5, BESIDE, "far", near=90)
        for places in ([near, far], [far, near]):
            self.assertEqual([p.what for p in ranked(places, 5, 1)], ["near"])
        self.assertEqual(ranked([near, Place(5, RULE, "rule")], 5, 1)[0].what, "rule")

    def test_axes(self):
        """Each axis on its own. One without a place stays with the pointer."""
        x, y = choose(([Place(3, BESIDE)], [Place(50, BESIDE)]), (0, 0), 1)
        self.assertEqual((x.at, y), (3, None))
        self.assertEqual(sites([x, y]), {0: 3})
        x, y = choose(([Place(3, BESIDE)], [Place(-10, BESIDE)]), (0, 0), 1, {1: -10})
        self.assertEqual((x.at, y.at), (3, -10))

    def test_further_one_goes(self):
        """Together they would be in the gray area. The one further from the pointer goes, and the next one comes."""
        xs, ys = [Place(6, BESIDE), Place(-7, BESIDE)], [Place(4, RULE)]
        asked = []

        def free(x, y):
            asked.append((x and x.at, y and y.at))
            return not (x and x.at == 6 and y)

        x, y = choose((xs, ys), (0, 0), 1, free=free)
        self.assertEqual((x.at, y.at), (-7, 4))
        self.assertEqual(asked, [(6, 4), (-7, 4)])
        # What the lost place had hidden comes back.
        x, y = choose(([Place(2, RULE), Place(5, BESIDE)], []), (3, 0), 1, free=lambda x, y: x.at != 2)
        self.assertEqual(x.at, 5)
        self.assertEqual(choose((xs, ys), (0, 0), 1, free=lambda x, y: False), [None, None])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Pick)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Snap pick failed")
