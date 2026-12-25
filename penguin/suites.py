# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the tests of one suite in several KLayouts. This is the side of penguin/test.

suites.py plan <times> <jobs> <suite...>      Print what to start: a suite, or suite:1/3, suite:2/3, suite:3/3.
suites.py judge <folder> <suite> <parts> <log>  Compare what the parts did, and make one log of theirs.
suites.py remember <times> <folder>           Keep the seconds of the suites that passed.

penguin/tests/shards.py is the side in KLayout: the parts take the tests one by one.
"""
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

TESTS = Path(__file__).resolve().parent / "tests"
PART = 40     # Seconds of tests for each KLayout. The start of one takes 1 to 3 s.
MOST = 12     # KLayouts for one suite.


def read(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def parts(name, known):
    """How many KLayouts this suite is worth, and the seconds each of them will take."""
    text = (TESTS / f"{name}.py").read_text()
    whole = re.search("^# penguin: (in order|timed)$", text, re.M)
    if name not in known:  # The next run knows more.
        return 1 if whole else min(4, len(re.findall(r"^    def test_", text, re.M)) or 1), 1e9
    fixed, units = known[name]["fixed"], known[name]["units"]
    total = sum(units.values())
    if whole or not units:
        return 1, fixed + total
    # More than this would wait for the longest test, or repeat the preparation too often.
    each = max(PART, fixed, *units.values())
    n = max(1, min(MOST, len(units), math.ceil(total / each)))
    return n, fixed + max(total / n, *units.values())


def plan(times, jobs, *names):
    known, shared = read(times), int(jobs) > 1 and os.environ.get("PENGUIN_WHOLE") != "1"
    found = []
    for name in names:
        n, seconds = parts(name, known)
        timed = re.search("^# penguin: timed$", (TESTS / f"{name}.py").read_text(), re.M)
        if not shared:
            n = 1
        found += [(not timed, -seconds, f"{name}:{i}/{n}" if n > 1 else name) for i in range(1, n + 1)]
    if int(jobs) > 1:
        # Suites that judge a speed wait for each other, so they begin at once. Then new ones, then the longest.
        found.sort(key=lambda item: item[:2])
    print(*(item[2] for item in found), sep="\n")


def names(lines):
    """Every test and scene in the record of one part, with its number of runs."""
    split = {name for line in lines for name in line.get("split", ())}
    texts = {line["scenes"]: line["all"] for line in lines if "scenes" in line}
    done, seconds, everywhere = Counter(), Counter(), Counter()
    for line in lines:
        if "scene" in line:
            name = f"{line['of']}: {texts[line['of']][line['scene']]}"
        elif "test" in line:
            name = line["test"]
            if name in split:
                everywhere[name] += 1
                continue
        else:
            continue
        done[name] += 1
        seconds[name] += line["seconds"]
    return done, seconds, everywhere


def expected(lines):
    done, everywhere = Counter(), Counter()
    for line in lines:
        if "tests" in line:
            everywhere.update(line["split"])
            done.update(name for name in line["tests"] if name not in line["split"])
        elif "scenes" in line:
            done.update(f"{line['scenes']}: {text}" for text in line["all"])
    return done, everywhere


def compare(records):
    """What is wrong with the records of the parts, and all that there was to do."""
    plans = [[line for line in lines if "tests" in line or "scenes" in line] for lines in records]
    problems, done = [], Counter()
    # The order in which tests with scenes run can differ.
    if any(sorted(map(str, p)) != sorted(map(str, plans[0])) for p in plans):
        problems.append("The parts did not find the same tests and scenes")
    wanted, everywhere = expected(plans[0])
    for i, lines in enumerate(records, 1):
        own, _, both = names(lines)
        done += own
        if sum("tests" in line for line in lines) != sum("end" in line for line in lines):
            problems.append(f"Part {i} did not end its tests")
        if both != everywhere:
            problems.append(f"Part {i} did not run every test with @shards.split")
    for name in everywhere:
        if not any(line["scenes"].startswith(name + " ") for line in plans[0] if "scenes" in line):
            problems.append(f"{name} has @shards.split and no scenes")
    if len(records) > 1 and not done:
        problems.append("No test ran")
    if any("tests" in line for line in plans[0]) and not wanted:
        problems.append("No test found")
    for name in sorted((wanted - done) + (done - wanted)):
        problems.append(f"Ran {done[name]} times instead of {wanted[name]}: {name}")
    return problems, wanted


def judge(folder, name, count, log):
    folder, count = Path(folder), int(count)
    problems, records, texts, bad = [], [], [], []
    for i in range(1, count + 1):
        code = (folder / f"{name}.{i}.code").read_text().strip()
        text = (folder / f"{name}.{i}.log").read_text(errors="replace")
        units = folder / f"{name}.{i}.jsonl"
        try:
            records.append([json.loads(line) for line in units.read_text().splitlines()] if units.exists() else [])
        except ValueError as error:
            records.append([])
            problems.append(f"The record of part {i} is damaged: {error}")
        if code != "0":
            late = ": its time ran out" if code in ("124", "137") else ""
            problems.append(f"Part {i} of {count} ended with {code}{late}")
            bad.append(f"--- Part {i} of {count}\n" + "\n".join(text.splitlines()[-20:]))
        texts.append(f"=== Part {i} of {count}\n{text}" if count > 1 else text)
    found, wanted = compare(records)
    problems += found
    if wanted:
        # The same whether the suite ran in parts or not.
        (folder / f"{name}.units").write_text("\n".join(sorted(wanted.elements())) + "\n")
    last = f"{wanted.total()} tests and scenes in {count} KLayouts\n" + "".join(f"PROBLEM {p}\n" for p in problems)
    Path(log).write_text("".join(t if t.endswith("\n") else t + "\n" for t in texts if t) + last)
    if problems:
        print(*bad, *problems, sep="\n", file=sys.stderr)
    return bool(problems)


def remember(times, folder):
    known, times = read(times), Path(times)
    for line in (Path(folder).parent / "summary.txt").read_text().splitlines():
        name = line.removeprefix("PASS ")
        spent = [int(f.read_text()) for f in Path(folder).glob(f"{name}.*.seconds")]
        if name == line or not spent:
            continue
        units, busy = Counter(), []
        for file in Path(folder).glob(f"{name}.*.jsonl"):
            _, seconds, _ = names([json.loads(text) for text in file.read_text().splitlines()])
            units.update(seconds)
            busy.append(seconds.total())
        fixed = max(0, (sum(spent) - sum(busy)) / len(spent))
        known[name] = dict(fixed=round(fixed, 1), units={n: round(s, 1) for n, s in units.items()})
    times.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=times.parent, delete=False) as file:
        json.dump(known, file, ensure_ascii=False)
    os.replace(file.name, times)


if __name__ == "__main__":
    sys.exit(dict(plan=plan, judge=judge, remember=remember)[sys.argv[1]](*sys.argv[2:]))
