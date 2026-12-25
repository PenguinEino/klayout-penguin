# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import datetime, timezone
import unittest

from macos_gate import decide, spent

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)


def run(id, minutes, suites, sha="a", conclusion="success", day="23", event="workflow_dispatch"):
    return dict(id=id, status="completed", conclusion=conclusion, event=event, head_sha=sha, html_url=f"run/{id}",
                display_title="macOS · " + suites, created_at=f"2026-12-{day}T01:00:00Z",
                run_started_at=f"2026-12-{day}T01:00:00Z", updated_at=f"2026-12-{day}T01:{minutes:02}:00Z")


def ask(suites="test_a", build=False, force=False, key="k", main="k", on_main=False, cached=True, runs=(), free=False):
    return decide(suites, build, force, "a", key, main, on_main, cached, list(runs), NOW, 99, free)[0]


class Gate(unittest.TestCase):
    def test_cached(self):
        self.assertIsNone(ask())
        self.assertIsNone(ask("all"))

    def test_repeat(self):
        for previous in ("all", "test_a", "test_b test_a"):
            self.assertIn("Already passed", ask(runs=[run(1, 3, previous)]))
        self.assertIsNone(ask(runs=[run(1, 3, "test_a")], force=True))
        self.assertIsNone(ask(runs=[run(1, 3, "test_b")]))
        self.assertIsNone(ask(runs=[run(1, 3, "test_a", sha="b")]))
        self.assertIsNone(ask(runs=[run(1, 3, "test_a", conclusion="failure")]))
        self.assertIsNone(ask("all", runs=[run(1, 3, "test_a")]))

    def test_running(self):
        def live(id, suites, sha="a"):
            return run(id, 3, suites, sha, conclusion=None) | dict(status="in_progress", run_started_at="2026-12-23T11:50:00Z")
        self.assertIn("Already running", ask(runs=[live(1, "all")]))
        self.assertIsNone(ask(runs=[live(1, "test_a")], force=True))
        self.assertIsNone(ask(runs=[live(1, "test_b")]))
        self.assertIsNone(ask(runs=[live(1, "test_a", sha="b")]))
        # Of two simultaneous starts, only the later one is refused.
        self.assertIsNone(ask(runs=[live(100, "test_a")]))

    def test_build(self):
        self.assertIn("build=true", ask(cached=False, key="changed"))
        self.assertIsNone(ask(cached=False, key="changed", build=True))
        # Shared sources are built once on main, even with permission here.
        self.assertIn("--ref main", ask(cached=False, build=True))
        self.assertIsNone(ask(cached=False, build=True, on_main=True))
        self.assertIn("build=true", ask(cached=False, on_main=True))

    def test_budget(self):
        busy = [run(i, 40, "test_b", sha="b") for i in range(5)]    # 12.40 USD
        self.assertAlmostEqual(spent(busy, NOW), 12.4)
        self.assertIn("limit", ask("all", runs=busy))
        self.assertIsNone(ask(runs=busy))
        self.assertIn("limit", ask(runs=busy + [run(6, 40, "test_b", sha="b")], force=True))
        # A public repository has no limit, but repeats nothing either.
        self.assertIsNone(ask("all", runs=busy, free=True))
        self.assertIn("Already passed", ask(runs=[run(1, 3, "all")], free=True))
        # Refused requests, this run and earlier months are free.
        free = [run(7, 1, "all", conclusion="failure"), run(99, 40, "all")]
        self.assertEqual(spent(free, NOW, 99), 0)
        self.assertEqual(spent(busy, datetime(2027, 1, 2, tzinfo=timezone.utc)), 0)


if __name__ == "__main__":
    unittest.main()
