# SPDX-License-Identifier: GPL-3.0-or-later
"""Share the tests of one suite between several KLayouts, see penguin/test.

Nothing has to be written for it. Each KLayout finds the same tests of unittest, and takes the next
one that nobody has taken yet, the longest first. A long test that goes through a list of scenes can
give them away too, and so can a suite without unittest (there without @shards.split):

    @shards.split
    def test_scenes(self):
        for scene in shards.part(SCENES):

Every KLayout then runs this test, each with other scenes. All its other lines run in all of them.
A suite whose tests need each other has the marker "# penguin: in order", and is not shared.

Every KLayout writes down what there was to do and what it did. penguin/suites.py compares them.
"""
import json
import os
from pathlib import Path
import random
import re
import sys
import time
import unittest

_file = _claims = None  # The record of this KLayout, and the folder that it shares with the others.
_known, _shuffle = {}, ""  # The seconds in earlier runs. Any text, to find tests that need each other.
_seen, _current, _runs = {}, None, 0


def _write(**line):
    if _file:
        with open(_file, "a") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")


def _claim(run, index):
    if not _claims:
        return True
    try:
        os.close(os.open(Path(_claims) / f"{run}-{index}", os.O_CREAT | os.O_EXCL))
        return True
    except FileExistsError:
        return False


def _ordered(items, name):
    """The numbers of the items. A suite that is not shared keeps its order."""
    if _shuffle:
        random.Random(_shuffle).shuffle(items)
    elif _claims:
        items.sort(key=lambda i: -_known.get(name(i), 1e9))
    return items


def split(test):
    """This test shares its scenes with part()."""
    test.penguin_split = True
    return test


def part(scenes):
    """The scenes that this process has to do."""
    global _runs
    if _claims and _current and not _current[1]:
        raise RuntimeError(f"{_current[0]} shares its scenes, so it needs @shards.split")
    scenes, caller = list(scenes), sys._getframe(1).f_code.co_name
    name = f"{_current[0]} {caller}" if _current else caller
    _seen[name] = _seen.get(name, 0) + 1
    _runs += 1
    return _part(f"{name} {_seen[name]}", _runs, scenes)


def _text(item):
    """The same in every process: no addresses, no temporary folders, and sets in order."""
    if isinstance(item, (set, frozenset)):
        return "{" + ", ".join(sorted(map(_text, item))) + "}"
    if isinstance(item, (list, tuple)):
        return "(" + ", ".join(map(_text, item)) + ")"
    if isinstance(item, dict):
        return "{" + ", ".join(f"{_text(k)}: {_text(v)}" for k, v in item.items()) + "}"
    if isinstance(item, Path):
        return item.name
    text = repr(item)
    if " at 0x" in text:  # The boxes and transformations of KLayout have their values only in str().
        text = getattr(item, "__name__", str(item))
    return re.sub(r" at 0x[0-9a-f]+", "", text)


def _part(name, run, scenes):
    texts = [_text(scene)[:300] for scene in scenes]
    _write(scenes=name, all=texts)
    for i in _ordered(list(range(len(scenes))), lambda i: f"{name}: {texts[i]}"):
        if _claim(run, i):
            print(f"SCENE {i + 1} of {len(scenes)} in {name}: {texts[i]}", flush=True)
            began = time.monotonic()
            yield scenes[i]
            # A loop that was left early does not come back here.
            _write(scene=i, of=name, seconds=round(time.monotonic() - began, 2))


def _shared(test):
    return hasattr(getattr(test, test._testMethodName, None), "penguin_split")


def _tests(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _tests(test)
        else:
            yield test


class _Queue(unittest.TestSuite):
    """Takes a test only when the one before has ended."""
    _cleanup = False

    def __iter__(self):
        tests, classes = self._tests, {}
        for i, test in enumerate(tests):
            classes.setdefault(type(test), []).append(i)
        groups = list(classes.values())
        if _claims:
            groups.sort(key=lambda own: -sum(_known.get(tests[i].id(), 1e9) for i in own))
        for own in groups:  # The tests of a class together, because setUpClass can be slow.
            order = _ordered(own, lambda i: tests[i].id())
            if _claims:
                order.sort(key=lambda i: not _shared(tests[i]))
            for i in order:
                if _shared(tests[i]) or _claim(self.run_number, i):
                    yield tests[i]


def install():
    global _file, _claims, _known, _shuffle
    # Not for a KLayout that a suite starts itself. That one goes through everything.
    _file, _claims = os.environ.pop("PENGUIN_UNITS", None), os.environ.pop("PENGUIN_CLAIMS", None)
    _shuffle = os.environ.pop("PENGUIN_SHUFFLE", "")
    if _claims:
        try:
            times = json.loads(Path(os.environ["PENGUIN_TIMES"]).read_text())
            _known = times.get(Path(_claims).stem, {}).get("units", {})
        except (OSError, ValueError, KeyError):
            pass
    whole_run, one_run = unittest.TextTestRunner.run, unittest.TestCase.run

    def run_suite(self, suite):
        global _runs
        _runs += 1
        tests = list(_tests([suite]))
        _write(tests=[test.id() for test in tests], split=[test.id() for test in tests if _shared(test)])
        queue = _Queue(tests)
        queue.run_number = _runs
        result = whole_run(self, queue)
        _write(end=result.testsRun)
        return result

    def run_test(self, result=None):
        global _current
        outer, _current = _current, (self.id(), _shared(self))
        began = time.monotonic()
        try:
            return one_run(self, result)
        finally:
            _current = outer
            _write(test=self.id(), seconds=round(time.monotonic() - began, 2))

    unittest.TextTestRunner.run, unittest.TestCase.run = run_suite, run_test


if __name__ == "__main__":  # penguin/test loads this file with -rm. The suite imports it as a module.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import shards
    shards.install()
